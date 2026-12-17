"""P5-7 (S-51, R-24; REQ-108): data quality. Each check finds what it says and nothing else
(test data left out); a person sees only the checks of the areas they view, with personal and
bank values masked for a role that does not see them; a correction is recorded only by a role
that acts in the check's area, and shows as in effect once the check no longer finds the
record; the counts are kept once a day so the page shows the trend; R-24 leaves a count that
was not kept empty, never 0."""

from __future__ import annotations

import datetime as dt

import pytest

from app.core.config import get_settings
from app.services.control import field_words, quality, reports
from app.services.control.access import AREAS
from app.tests.cc_helpers import staff

CC = "/api/v1/cc"
PW = "Str0ng!Passw0rd"


async def _investor(client, db, email: str, *, phone=None, country=None, test=False):
    r = await client.post(
        "/api/v1/auth/register", json={"email": email, "password": PW, "full_name": "Inv Estor"}
    )
    assert r.status_code == 201, r.text
    uid = db("SELECT id FROM users WHERE email=:e", e=email)[0][0]
    db(
        "UPDATE users SET phone=:p, country_of_residence=:c, is_test=:t WHERE id=:u",
        p=phone,
        c=country,
        t=test,
        u=uid,
    )
    return uid


def _reader_role(db) -> None:
    """A role that views the investors' area but sees no personal, bank or document value."""
    db(
        "INSERT INTO staff_roles (key, name, name_ar, sort, sees_personal, sees_bank,"
        " sees_documents, locked) VALUES ('reader', 'Reader', 'قارئ', 90, false, false,"
        " false, false)"
    )
    db(
        "INSERT INTO staff_role_areas (role_key, area, access, can_export)"
        " VALUES ('reader', 'parties', 'view', false)"
    )


def test_the_checks_are_well_formed():
    keys = [c.key for c in quality.CHECKS]
    assert keys == [f"Q-{i:02d}" for i in range(1, len(keys) + 1)]
    for c in quality.CHECKS:
        assert c.kind in quality.KINDS and c.area in AREAS, c.key
        assert c.label and c.meaning.endswith("."), c.key
        assert "." in c.field, c.key
        assert c.fix in ("investor", "property", "certificates", "reconciliation"), c.key
    # each check says which reports its field feeds; most fields are read by a report
    assert sum(1 for c in quality.CHECKS if quality.reports_of(c)) >= 10
    assert "R-01" in quality.reports_of(quality.BY_KEY["Q-01"])
    # R-24 is in the library, available, and its columns are the file's
    r24 = next(r for r in reports.REPORTS if r.code == "R-24")
    assert not r24.waits and r24.screen == "quality"
    assert list(r24.columns) == quality.HEADER
    assert set(field_words.COLUMNS["R-24"]) == set(quality.HEADER)
    assert {c.area for c in quality.CHECKS} == set(r24.areas)


@pytest.mark.asyncio
async def test_every_check_runs(client, db):
    admin, _ = await staff(client, db, "admin@cc.com", admin=True)
    page = await client.get(f"{CC}/quality", headers=admin)
    assert page.status_code == 200, page.text
    assert [c["key"] for c in page.json()["checks"]] == [c.key for c in quality.CHECKS]
    for c in quality.CHECKS:
        r = await client.get(f"{CC}/quality/{c.key}", headers=admin)
        assert r.status_code == 200, (c.key, r.text)
    assert (await client.get(f"{CC}/quality/Q-99", headers=admin)).status_code == 404


@pytest.mark.asyncio
async def test_finding_correcting_and_following_the_effect(client, db):
    no_country = await _investor(client, db, "a@q.com", phone="+20 100 111 2222")
    twin = await _investor(client, db, "b@q.com", phone="+20-100-111-2222", country="EG")
    await _investor(client, db, "c@q.com", phone="+44 7000 000000", country="GB")
    await _investor(client, db, "t@q.com", phone="+20 100 111 2222", test=True)  # left out
    db(
        "INSERT INTO transactions (user_id, type, amount, status) VALUES"
        " (:u, 'deposit', 10, 'completed')",
        u=twin,
    )
    fin, _ = await staff(client, db, "fin@cc.com", roles=("finance",))
    lister, _ = await staff(client, db, "lister@cc.com", roles=("listings",))
    _reader_role(db)
    reader, _ = await staff(client, db, "reader@cc.com", roles=("reader",))

    # each person sees the checks of the areas they view
    seen = {c["key"] for c in (await client.get(f"{CC}/quality", headers=lister)).json()["checks"]}
    assert seen == {"Q-03", "Q-04"}
    checks = {
        c["key"]: c for c in (await client.get(f"{CC}/quality", headers=fin)).json()["checks"]
    }
    assert {"Q-01", "Q-06", "Q-09", "Q-12"} <= set(checks) and "Q-03" not in checks
    staff_ids = {r[0] for r in db("SELECT user_id FROM staff_members")}
    q01 = (await client.get(f"{CC}/quality/Q-01", headers=fin)).json()
    found = {r["record_id"] for r in q01["rows"]} - {str(s) for s in staff_ids}
    assert str(no_country) in found and str(twin) not in found
    # the two accounts with the same digits, not the test account, not the other number
    q06 = (await client.get(f"{CC}/quality/Q-06", headers=fin)).json()
    assert {r["record_id"] for r in q06["rows"]} == {str(no_country), str(twin)}
    assert {r["detail"] for r in q06["rows"]} == {"+20 100 111 2222", "+20-100-111-2222"}
    # a role that does not see personal data gets the number and the address masked
    masked = (await client.get(f"{CC}/quality/Q-06", headers=reader)).json()
    assert all(r["detail"].startswith("•••") for r in masked["rows"])
    assert all("•••@" in r["person"]["email"] for r in masked["rows"])
    assert masked["can_record"] is False
    q09 = (await client.get(f"{CC}/quality/Q-09", headers=fin)).json()
    assert any(r["person"] and r["person"]["id"] == str(twin) for r in q09["rows"])

    # only a role that acts in the check's area records a correction
    body = {
        "record_id": str(no_country),
        "before": "",
        "after": "Egypt",
        "reason": "Asked the investor by phone",
    }
    denied = await client.post(f"{CC}/quality/Q-01/corrections", json=body, headers=reader)
    assert denied.status_code == 403
    # finance views the investors' area but acts in finance only
    assert (
        await client.post(f"{CC}/quality/Q-01/corrections", json=body, headers=fin)
    ).status_code == 403
    comp, _ = await staff(client, db, "comp@cc.com", admin=True)
    empty = await client.post(
        f"{CC}/quality/Q-01/corrections", json={**body, "reason": " "}, headers=comp
    )
    assert empty.status_code == 422
    made = await client.post(f"{CC}/quality/Q-01/corrections", json=body, headers=comp)
    assert made.status_code == 200, made.text
    c = made.json()
    assert c["fixed_at"] is None and c["field"] == "users.country_of_residence"
    assert "R-01" in c["reports"]
    assert (
        db(
            "SELECT count(*) FROM audit_log WHERE action='cc.data_correction_recorded'"
            " AND entity_id=:i",
            i=c["id"],
        )[0][0]
        == 1
    )

    # the record is corrected where it is kept: the check stops finding it, and the
    # correction is in effect from the next look
    db("UPDATE users SET country_of_residence='EG' WHERE id=:u", u=no_country)
    page = (await client.get(f"{CC}/quality", headers=comp)).json()
    q1 = next(x for x in page["checks"] if x["key"] == "Q-01")
    assert q1["corrections"] == 1 and q1["fixed"] == 1
    log = (await client.get(f"{CC}/quality/corrections", headers=comp)).json()["rows"]
    assert log[0]["fixed_at"] and log[0]["by"] == "comp@cc.com"
    # a correction recorded after the record was already corrected is in effect at once
    db("UPDATE users SET phone=NULL WHERE id=:u", u=no_country)
    late = await client.post(
        f"{CC}/quality/Q-06/corrections",
        json={"record_id": str(no_country), "reason": "Old number removed", "before": "+20"},
        headers=comp,
    )
    assert late.status_code == 200, late.text
    assert late.json()["fixed_at"] is not None
    # one waiting correction per record (no phone now: still flagged by Q-02)
    first = await client.post(
        f"{CC}/quality/Q-02/corrections",
        json={"record_id": str(no_country), "reason": "Asked for a number"},
        headers=comp,
    )
    assert first.status_code == 200 and first.json()["fixed_at"] is None
    twice = await client.post(
        f"{CC}/quality/Q-02/corrections",
        json={"record_id": str(no_country), "reason": "Again"},
        headers=comp,
    )
    assert twice.status_code == 409
    # a record that does not exist is refused
    made_up = await client.post(
        f"{CC}/quality/Q-01/corrections",
        json={"record_id": "00000000-0000-0000-0000-000000000000", "reason": "x"},
        headers=comp,
    )
    assert made_up.status_code == 404
    bad = await client.post(
        f"{CC}/quality/Q-05/corrections",
        json={"record_id": "nonsense", "reason": "x"},
        headers=comp,
    )
    assert bad.status_code == 404


@pytest.mark.asyncio
async def test_the_trend_and_the_report(client, db, monkeypatch):
    admin, _ = await staff(client, db, "admin@cc.com", admin=True)
    today = dt.datetime.now(dt.UTC).date()
    db(
        "INSERT INTO data_quality_counts (day, check_key, count) VALUES (:d, 'Q-02', 7)",
        d=today - dt.timedelta(days=9),
    )
    page = (await client.get(f"{CC}/quality", headers=admin)).json()
    q2 = next(c for c in page["checks"] if c["key"] == "Q-02")
    assert q2["week_ago"] == 7 and q2["month_ago"] is None  # not kept then: not 0
    # today's counts are kept once, whatever the number of looks or cron runs
    await client.get(f"{CC}/quality", headers=admin)
    monkeypatch.setattr(get_settings(), "cron_secret", "cron-test-secret")
    cron = await client.post(f"{CC}/exports/run", headers={"X-Cron-Secret": "cron-test-secret"})
    assert cron.status_code == 200, cron.text
    kept = db(
        "SELECT count(*), count(DISTINCT check_key) FROM data_quality_counts WHERE day=:d", d=today
    )  # noqa: E501
    assert kept[0][0] == kept[0][1] == len(quality.CHECKS)

    r = await client.get(f"{CC}/quality/export.csv", headers=admin)
    assert r.status_code == 200, r.text
    text = r.content.decode("utf-8-sig")
    assert ",".join(quality.HEADER) in text
    line = next(x for x in text.splitlines() if x.startswith("Q-02 "))
    cells = line.split(",")
    assert cells[6] == "7" and cells[7] == ""  # a week ago kept, a month ago not
    assert db("SELECT count(*) FROM audit_log WHERE action='cc.export'")[0][0] >= 1
    # a role that downloads from none of the checks' areas cannot take it
    lister, _ = await staff(client, db, "lister@cc.com", roles=("listings",))
    assert (await client.get(f"{CC}/quality/export.csv", headers=lister)).status_code == 200
    r2 = await client.get(f"{CC}/quality/export.csv", headers=lister)
    assert {
        x.split(" ")[0] for x in r2.content.decode("utf-8-sig").splitlines() if x.startswith("Q-")
    } == {"Q-03", "Q-04"}  # noqa: E501
    exec_, _ = await staff(client, db, "exec@cc.com", roles=("executive",))
    assert (await client.get(f"{CC}/quality/export.csv", headers=exec_)).status_code == 403
    assert (await client.get(f"{CC}/quality", headers=exec_)).status_code == 403
