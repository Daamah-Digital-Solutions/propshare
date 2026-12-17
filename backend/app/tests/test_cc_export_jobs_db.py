"""P5-1 (DF-19, S-49, AC-20): a list too long to download at once is prepared in the background,
with the asker's filters and rights, kept for its days, and downloadable by the asker only."""

from __future__ import annotations

import io

import pytest

from app.core.config import get_settings
from app.services.control import export
from app.tests.cc_helpers import staff
from app.tests.test_cc_markets_db import _register

WALLETS = "/api/v1/cc/wallets/export.csv"


@pytest.fixture
def _small(monkeypatch, tmp_path):
    """A download limit of 2 rows, and the prepared files in a test folder."""
    monkeypatch.setattr(export, "EXPORT_MAX", 2)
    monkeypatch.setattr(get_settings(), "cc_export_dir", str(tmp_path))
    return tmp_path


async def _seed(client, db) -> None:
    for i, name in enumerate(("Laila Hassan", "Omar Said", "Nour Adel")):
        await _register(client, db, f"inv{i}@inv.com", name)
    tess = await _register(client, db, "tess@inv.com", "Tess Test")
    db("UPDATE users SET is_test = true WHERE id = :u", u=tess)


def _key(db, job_id) -> str:
    return db("SELECT file_key FROM export_jobs WHERE id = :j", j=job_id)[0][0]


def _audit(db, action) -> list:
    return db(
        "SELECT entity_id, after FROM audit_log WHERE action = :a ORDER BY created_at", a=action
    )


@pytest.mark.asyncio
async def test_long_list_is_prepared_in_the_background(client, db, _small):
    await _seed(client, db)
    fin, fin_id = await staff(client, db, "fin@cc.com", roles=("finance",))

    # too long to download at once: the answer says so, with the count
    r = await client.get(WALLETS, headers=fin)
    assert r.status_code == 422, r.text
    err = r.json()["error"]
    assert err["code"] == "CC_EXPORT_TOO_LARGE"
    assert err["details"] == {
        "rows": 4,
        "limit": 2,
    }  # 3 investors + the staff member, test left out

    # asked for in the background with its filters: prepared at once, after the answer
    r = await client.post(
        "/api/v1/cc/exports", headers=fin, json={"address": f"{WALLETS}?include_test=true"}
    )
    assert r.status_code == 200, r.text
    job = r.json()
    assert job["list"] == "wallets" and job["format"] == "csv"
    r = await client.get("/api/v1/cc/exports", headers=fin)
    rows = r.json()["rows"]
    assert r.json()["keep_days"] == 30
    assert [(j["id"], j["status"], j["rows"]) for j in rows] == [(job["id"], "done", 5)]
    assert rows[0]["file_name"].startswith("wallets-") and rows[0]["expires_at"]

    r = await client.get(f"/api/v1/cc/exports/{job['id']}/file", headers=fin)
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/csv")
    text = r.content.decode("utf-8-sig")
    assert "test data included" in text and "Rows,5" in text and "tess@inv.com" in text

    # the file the person would have had, in the log under the job, and each step logged
    (requested,) = _audit(db, "cc.export_requested")
    assert requested[0] == job["id"] and requested[1]["query"] == "include_test=true"
    (made,) = [a for a in _audit(db, "cc.export") if a[1].get("background_job") == job["id"]]
    assert made[1]["list"] == "wallets" and made[1]["rows"] == 5
    (downloaded,) = _audit(db, "cc.export_downloaded")
    assert downloaded[1]["rows"] == 5 and len(downloaded[1]["sha256"]) == 64
    assert db(
        "SELECT actor_id FROM audit_log WHERE action = 'cc.export' AND after ? 'background_job'"
    ) == [(fin_id,)]

    # only the asker downloads it
    other, _ = await staff(client, db, "fin2@cc.com", roles=("finance",))
    r = await client.get(f"/api/v1/cc/exports/{job['id']}/file", headers=other)
    assert r.status_code == 404
    assert (await client.get("/api/v1/cc/exports", headers=other)).json()["rows"] == []

    # a file changed on the server is refused, not handed over
    (_small / _key(db, job["id"])).write_bytes(b"changed")
    r = await client.get(f"/api/v1/cc/exports/{job['id']}/file", headers=fin)
    assert r.status_code == 500 and r.json()["error"]["code"] == "CC_EXPORT_DAMAGED"


@pytest.mark.asyncio
async def test_excel_and_what_is_refused(client, db, _small):
    from openpyxl import load_workbook

    await _seed(client, db)
    fin, _ = await staff(client, db, "fin@cc.com", roles=("finance",))
    r = await client.post(
        "/api/v1/cc/exports", headers=fin, json={"address": WALLETS, "file_format": "xlsx"}
    )
    job = r.json()
    r = await client.get(f"/api/v1/cc/exports/{job['id']}/file", headers=fin)
    assert r.status_code == 200, r.text
    assert r.headers["content-disposition"].endswith('.xlsx"')
    ws = load_workbook(io.BytesIO(r.content)).active
    values = [[c for c in row if c is not None] for row in ws.iter_rows(values_only=True)]
    assert values[0][0] == export.PLATFORM and values[4] == ["Rows", 4]
    assert values[5] == ["Currency", "USD"]
    assert len(values) == 8 + 4  # the header block, the column names, the rows

    # only Control Center downloads, never another address
    for address in (
        "https://evil.example/api/v1/cc/wallets/export.csv",
        "/api/v1/cc/money",
        "/api/v1/auth/me",
        "/api/v1/cc/nothing/export.csv",
    ):
        r = await client.post("/api/v1/cc/exports", headers=fin, json={"address": address})
        assert r.status_code == 422, address
    r = await client.post(
        "/api/v1/cc/exports", headers=fin, json={"address": WALLETS, "file_format": "docx"}
    )
    assert r.status_code == 422

    # a role that downloads, but not this list: the job fails with the reason, no file
    cs, _ = await staff(client, db, "cs@cc.com", roles=("customer_service",))
    r = await client.post(
        "/api/v1/cc/exports", headers=cs, json={"address": "/api/v1/cc/audit/export.csv"}
    )
    if r.status_code == 403:  # the role downloads nothing at all
        assert r.json()["error"]["code"] == "CC_FORBIDDEN"
    else:
        (row,) = (await client.get("/api/v1/cc/exports", headers=cs)).json()["rows"]
        assert row["status"] == "failed" and row["error"] and row["file_name"] is None

    # a failure says why, in the list's own words (not lost on the way back from the process)
    r = await client.post(
        "/api/v1/cc/exports",
        headers=fin,
        json={"address": "/api/v1/cc/payments/export.csv?state=bogus"},
    )
    bad = r.json()["id"]
    rows = (await client.get("/api/v1/cc/exports", headers=fin)).json()["rows"]
    (failed,) = [j for j in rows if j["id"] == bad]
    assert failed["status"] == "failed" and failed["error"] == "Unknown payment state."

    # five waiting at once at most
    db(
        "INSERT INTO export_jobs (requested_by, list_key, path, status)"
        " SELECT requested_by, 'wallets', path, 'queued' FROM export_jobs, generate_series(1, 5)"
        " WHERE id = :j",
        j=job["id"],
    )
    r = await client.post("/api/v1/cc/exports", headers=fin, json={"address": WALLETS})
    assert r.status_code == 429


@pytest.mark.asyncio
async def test_files_past_their_days_are_deleted(client, db, _small, monkeypatch):
    await _seed(client, db)
    fin, _ = await staff(client, db, "fin@cc.com", roles=("finance",))
    job = (await client.post("/api/v1/cc/exports", headers=fin, json={"address": WALLETS})).json()
    kept = _small / _key(db, job["id"])
    assert kept.is_file()
    db("UPDATE export_jobs SET expires_at = now() - interval '1 minute' WHERE id = :j", j=job["id"])
    # a job cut off while running is not left running for ever
    db(
        "INSERT INTO export_jobs (requested_by, list_key, path, status, started_at)"
        " SELECT requested_by, 'wallets', path, 'running', now() - interval '2 hours'"
        " FROM export_jobs WHERE id = :j",
        j=job["id"],
    )

    r = await client.post("/api/v1/cc/exports/run", headers=fin)
    assert r.status_code == 403  # the scheduled call is the admin's or the cron's
    monkeypatch.setattr(get_settings(), "cron_secret", "cron-test-secret")
    r = await client.post("/api/v1/cc/exports/run", headers={"X-Cron-Secret": "cron-test-secret"})
    assert r.status_code == 200 and r.json() == {"ran": 0, "expired": 1, "schedules": 0}
    assert not kept.exists()
    states = (await client.get("/api/v1/cc/exports", headers=fin)).json()["rows"]
    assert sorted(j["status"] for j in states) == ["expired", "failed"]
    r = await client.get(f"/api/v1/cc/exports/{job['id']}/file", headers=fin)
    assert r.status_code == 409


@pytest.mark.asyncio
async def test_rights_at_run_and_at_download(client, db, _small):
    """The list's own refusal is in the log; a file is handed over only while the person still
    downloads that list and still sees what it shows unmasked; nor after its days."""
    await _seed(client, db)
    db(
        "INSERT INTO staff_roles (key, name, name_ar, sort, sees_personal)"
        " VALUES ('fx', 'Fx', 'مالية', 99, true)"
    )
    db(
        "INSERT INTO staff_role_areas (role_key, area, access, can_export)"
        " VALUES ('fx', 'finance', 'view', true)"
    )
    fx, fx_id = await staff(client, db, "fx@cc.com", roles=("fx",))

    # a list of another area: refused by the list itself, and the refusal is logged
    r = await client.post(
        "/api/v1/cc/exports", headers=fx, json={"address": "/api/v1/cc/audit/export.csv"}
    )
    refused = r.json()["id"]
    (row,) = [
        j
        for j in (await client.get("/api/v1/cc/exports", headers=fx)).json()["rows"]
        if j["id"] == refused
    ]
    assert row["status"] == "failed"
    assert row["error"] == "Your role does not download from this part of the Control Center."
    (logged,) = db("SELECT actor_id, after FROM audit_log WHERE action = 'cc.export_refused'")
    assert logged[0] == fx_id and logged[1]["background_job"] == refused

    # a file made with the names shown: kept with its area and what it showed
    job = (await client.post("/api/v1/cc/exports", headers=fx, json={"address": WALLETS})).json()
    assert db("SELECT area, sees FROM export_jobs WHERE id = :j", j=job["id"]) == [
        ("finance", ["personal"])
    ]
    path = f"/api/v1/cc/exports/{job['id']}/file"
    assert (await client.get(path, headers=fx)).status_code == 200

    # the role no longer sees names: the file is not handed over
    db("UPDATE staff_roles SET sees_personal = false WHERE key = 'fx'")
    r = await client.get(path, headers=fx)
    assert r.status_code == 403 and "Ask for it again" in r.json()["error"]["message"]
    db("UPDATE staff_roles SET sees_personal = true WHERE key = 'fx'")
    # nor once the role no longer downloads the list
    db("UPDATE staff_role_areas SET can_export = false WHERE role_key = 'fx'")
    assert (await client.get(path, headers=fx)).status_code == 403
    db("UPDATE staff_role_areas SET can_export = true WHERE role_key = 'fx'")
    # nor after its days, even before the scheduled clean-up
    db("UPDATE export_jobs SET expires_at = now() - interval '1 minute' WHERE id = :j", j=job["id"])
    assert (await client.get(path, headers=fx)).status_code == 410


@pytest.mark.asyncio
async def test_excel_with_control_characters(client, db, _small):
    """A name typed with a control character does not stop the Excel file."""
    uid = await _register(client, db, "odd@inv.com", "Odd Name")
    db("UPDATE users SET full_name = :n WHERE id = :u", n="Odd\x01Name\x0b", u=uid)
    fin, _ = await staff(client, db, "fin@cc.com", roles=("finance",))
    job = (
        await client.post(
            "/api/v1/cc/exports", headers=fin, json={"address": WALLETS, "file_format": "xlsx"}
        )
    ).json()
    r = await client.get(f"/api/v1/cc/exports/{job['id']}/file", headers=fin)
    assert r.status_code == 200, (await client.get("/api/v1/cc/exports", headers=fin)).json()


@pytest.mark.asyncio
async def test_among_takes_any_number_of_ids(asession):
    """Lists read without a row limit pass long id lists: one array parameter, not one each
    (PostgreSQL refuses a statement with more than 65,535 parameters)."""
    import uuid

    from sqlalchemy import select

    from app.models.identity import User
    from app.services.control.sql import among

    ids = [uuid.uuid4() for _ in range(70_000)]
    assert (await asession.scalars(select(User.id).where(among(User.id, ids)))).all() == []
    assert (await asession.scalars(select(User.id).where(among(User.id, ids[:3])))).all() == []
    # a subquery stays a subquery
    sub = select(User.id).where(User.email == "nobody@x.com")
    assert (await asession.scalars(select(User.id).where(among(User.id, sub)))).all() == []
