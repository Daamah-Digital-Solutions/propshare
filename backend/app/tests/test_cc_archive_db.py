"""P5-9 (S-53; REQ-111, AC-06): approved reports. A prepared file is approved with what it
supports and kept for good (its hash checked on every download), what it covered pinned (a month
or period left to its default); the data corrections recorded or taking effect after it that touch
its figures are listed with it; and "run again and compare" says whether the same report still
gives the same figures (numbers and record ids: a renamed member is not a change): a month kept by
its snapshot does (AC-06), a list that moved says so. Approving needs the download right and to
act in the report's area; the list shows only what the person may download."""

from __future__ import annotations

import datetime as dt

import pytest

from app.core.config import get_settings
from app.services.control import archive
from app.tests.cc_helpers import staff
from app.tests.test_cc_history_db import _seed as _seed_history
from app.tests.test_cc_reports_db import _folder, _job  # noqa: F401 - the fixture is used

CC = "/api/v1/cc"


def test_a_download_is_named_by_its_report():
    p = "/api/v1/cc"
    assert archive._code(f"{p}/investors/export.csv", "", None) == "R-01"
    assert archive._code(f"{p}/after-sales/export.csv", "kind=installments&party=a", None) == (
        "R-03"
    )
    assert archive._code(f"{p}/after-sales/export.csv", "kind=gifts", None) == "R-21"
    assert archive._code(f"{p}/after-sales/export.csv", "party=a", None) == "R-03"
    # another kind of one investor's after-sales is the after-sales report, not R-03
    assert archive._code(f"{p}/after-sales/export.csv", "kind=transfers&party=a", None) == "R-21"
    assert archive._code(f"{p}/history/export.csv", "kind=wallets&as_of=2026-11", None) == "R-29"
    assert archive._code(f"{p}/brokers/abc/statement.csv", "", None) == "R-11"
    assert archive._code(f"{p}/nothing.csv", "", None) is None
    assert archive._code(f"{p}/money/revenue/export.csv", "", {"dataset": "R-18"}) == "R-18"
    assert archive._rule_areas("after_sales|finance;view:parties") == {"after_sales", "finance"}


def test_what_a_file_covered_is_pinned():
    made = dt.date(2026, 12, 13)
    # a month left empty: the month that had ended when the file was made
    assert archive._pinned("kind=wallets", "R-29", made) == "kind=wallets&as_of=2026-11"
    assert archive._pinned("kind=wallets&as_of=", "R-29", made) == "kind=wallets&as_of=2026-11"
    assert archive._pinned("as_of=2026-09", "R-29", made) == "as_of=2026-09"
    # a period left open ends on that day (a report counting back from its end reads the same)
    assert (
        archive._pinned("include_test=false", "R-13", made) == "include_test=false&end=2026-12-13"
    )
    assert archive._pinned("start=2026-01-01&end=2026-02-01", "R-13", made) == (
        "start=2026-01-01&end=2026-02-01"
    )
    assert archive._pinned("q=a", "R-01", made) == "q=a"  # no period, nothing to pin
    # the figures fingerprint: numbers and record ids; names and emails do not count
    from app.services.control import report_build

    h = ["Account id", "Member", "Balance"]
    uid = "0b7a2c1e-0000-4000-8000-000000000001"
    a = report_build.figures(h, [[uid, "Laila", "200.00"]])
    assert a == report_build.figures(h, [[uid.upper(), "Laila Said", "200.0"]])
    assert a != report_build.figures(h, [[uid, "Laila", "201.00"]])


@pytest.mark.asyncio
async def test_approve_keep_check_and_follow_corrections(client, db, _folder, monkeypatch):  # noqa: F811
    admin, _ = await staff(client, db, "admin@cc.com", admin=True)
    s = await _seed_history(client, db)
    monkeypatch.setattr(get_settings(), "cron_secret", "cron-test-secret")
    cron = await client.post(f"{CC}/exports/run", headers={"X-Cron-Secret": "cron-test-secret"})
    assert cron.status_code == 200, cron.text
    month = s["last"].isoformat()[:7]

    # a month kept by its snapshot, prepared as a file and approved
    job, f = await _job(
        client,
        admin,
        address=f"{CC}/history/export.csv?kind=holdings&as_of={month}",
        file_format="csv",
    )
    assert job["status"] == "done" and job["approved"] is None
    empty = await client.post(
        f"{CC}/exports/{job['id']}/approve", json={"note": " "}, headers=admin
    )
    assert empty.status_code == 422
    ok = await client.post(
        f"{CC}/exports/{job['id']}/approve",
        json={"note": "Board pack, November"},
        headers=admin,
    )
    assert ok.status_code == 200, ok.text
    run = ok.json()
    assert run["code"] == "R-29" and run["rows"] == 2 and run["note"] == "Board pack, November"
    assert run["approved_by"] == "admin@cc.com" and run["check_same"] is None
    twice = await client.post(
        f"{CC}/exports/{job['id']}/approve", json={"note": "again"}, headers=admin
    )
    assert twice.status_code == 409
    rows = (await client.get(f"{CC}/exports", headers=admin)).json()["rows"]
    assert next(r for r in rows if r["id"] == job["id"])["approved"] == run["id"]
    assert db("SELECT count(*) FROM audit_log WHERE action='cc.report_approved'")[0][0] == 1

    # the copy is the very file, kept apart from the downloads (their tidy-up never deletes it)
    copy = await client.get(f"{CC}/archive/{run['id']}/file", headers=admin)
    assert copy.status_code == 200 and copy.content == f.content
    db("UPDATE export_jobs SET expires_at = now() - interval '1 day'")
    await client.post(f"{CC}/exports/run", headers={"X-Cron-Secret": "cron-test-secret"})
    assert (await client.get(f"{CC}/archive/{run['id']}/file", headers=admin)).status_code == 200

    # run again: the kept month gives the same figures, whatever was booked since (AC-06)
    db(
        "INSERT INTO ownership_ledger (user_id, property_id, units, unit_price, reason)"
        " VALUES (:u, :p, 3, 100, 'purchase')",
        u=s["laila"],
        p=s["marina"],
    )
    same = await client.post(f"{CC}/archive/{run['id']}/check", headers=admin)
    assert same.status_code == 200, same.text
    assert same.json()["same"] is True and same.json()["rows_now"] == 2

    # another approved list, asked without a month: the month is pinned when approved, so the
    # check reads that month later on too (not the month that ended last by then)
    job2, _ = await _job(
        client, admin, address=f"{CC}/history/export.csv?kind=wallets", file_format="csv"
    )
    run2 = (
        await client.post(
            f"{CC}/exports/{job2['id']}/approve", json={"note": "Wallets"}, headers=admin
        )
    ).json()
    pinned = db("SELECT query FROM report_runs WHERE id = :i", i=run2["id"])[0][0]
    assert pinned == f"kind=wallets&as_of={month}"
    first_check = (await client.post(f"{CC}/archive/{run2['id']}/check", headers=admin)).json()
    assert first_check["same"] is True and first_check["exact"] is True
    # a member renamed: the same figures, though not the same text
    db("UPDATE users SET full_name = 'Renamed Member' WHERE id = :u", u=s["laila"])
    renamed = (await client.post(f"{CC}/archive/{run2['id']}/check", headers=admin)).json()
    assert renamed["same"] is True and renamed["exact"] is False
    db("UPDATE snapshot_wallet_balances SET balance = balance + 1")
    changed = (await client.post(f"{CC}/archive/{run2['id']}/check", headers=admin)).json()
    assert changed["same"] is False
    # a run again is not a download: its own audit action
    assert db("SELECT count(*) FROM audit_log WHERE action='cc.report_rerun'")[0][0] == 4

    # a data correction recorded after the approval that touches R-29 is listed with it
    db(
        "INSERT INTO data_corrections (check_key, record_id, field, reason, reports, corrected_at)"
        " VALUES ('Q-10', 'x', 'ownership_ledger.source_type', 'Linked the movement',"
        " ARRAY['R-29'], now() + interval '1 second'),"
        " ('Q-10', 'y', 'ownership_ledger.source_type', 'Before', ARRAY['R-29'],"
        " now() - interval '1 day'),"
        " ('Q-01', 'z', 'users.country_of_residence', 'Other report', ARRAY['R-01'], now())"
    )
    # recorded before the approval, but taking effect after it: it changed the figures too
    db(
        "INSERT INTO data_corrections (check_key, record_id, field, reason, reports, corrected_at,"
        " fixed_at) VALUES ('Q-10', 'w', 'ownership_ledger.source_type', 'Took effect later',"
        " ARRAY['R-29'], now() - interval '1 day', now() + interval '1 second')"
    )
    page = (await client.get(f"{CC}/archive", headers=admin)).json()["rows"]
    first = next(r for r in page if r["id"] == run["id"])
    assert sorted(c["reason"] for c in first["corrections"]) == [
        "Linked the movement",
        "Took effect later",
    ]
    assert first["check_same"] is True and first["checked_at"]


@pytest.mark.asyncio
async def test_who_approves_and_who_reads(client, db, _folder, monkeypatch):  # noqa: F811
    await _seed_history(client, db)
    monkeypatch.setattr(get_settings(), "cron_secret", "cron-test-secret")
    await client.post(f"{CC}/exports/run", headers={"X-Cron-Secret": "cron-test-secret"})
    # a role that downloads after-sales lists but only views the area: no approving
    db(
        "INSERT INTO staff_roles (key, name, name_ar, sort, sees_personal, sees_bank,"
        " sees_documents, locked) VALUES ('reader', 'Reader', 'قارئ', 90, true, false,"
        " false, false)"
    )
    db(
        "INSERT INTO staff_role_areas (role_key, area, access, can_export)"
        " VALUES ('reader', 'after_sales', 'view', true)"
    )
    reader, _ = await staff(client, db, "reader@cc.com", roles=("reader",))
    sales, _ = await staff(client, db, "sales@cc.com", roles=("after_sales",))
    fin, _ = await staff(client, db, "fin@cc.com", roles=("finance",))
    job, _ = await _job(
        client, reader, address=f"{CC}/history/export.csv?kind=holdings", file_format="csv"
    )
    refused = await client.post(
        f"{CC}/exports/{job['id']}/approve", json={"note": "x"}, headers=reader
    )
    assert refused.status_code == 403
    # someone else's file is not theirs to approve
    other = await client.post(
        f"{CC}/exports/{job['id']}/approve", json={"note": "x"}, headers=sales
    )
    assert other.status_code == 404
    job, _ = await _job(
        client, sales, address=f"{CC}/history/export.csv?kind=holdings", file_format="csv"
    )
    run = (
        await client.post(f"{CC}/exports/{job['id']}/approve", json={"note": "x"}, headers=sales)
    ).json()
    # listed for whoever downloads after-sales lists; not for finance
    assert run["id"] in {
        r["id"] for r in (await client.get(f"{CC}/archive", headers=reader)).json()["rows"]
    }
    assert run["id"] not in {
        r["id"] for r in (await client.get(f"{CC}/archive", headers=fin)).json()["rows"]
    }
    assert (await client.get(f"{CC}/archive/{run['id']}/file", headers=fin)).status_code == 403
    # a role that sees other kinds of data cannot compare (masked values would differ)
    db("UPDATE staff_roles SET sees_personal = false WHERE key = 'reader'")
    unlike = await client.post(f"{CC}/archive/{run['id']}/check", headers=reader)
    assert unlike.status_code in (403, 409)
    # nor is the report listed for it any more: no title, filters or note of what it cannot open
    listed = (await client.get(f"{CC}/archive", headers=reader)).json()["rows"]
    assert run["id"] not in {r["id"] for r in listed}
    # a file changed on the server is refused, never given
    key = db("SELECT file_key FROM report_runs WHERE id = :i", i=run["id"])[0][0]
    (_folder / key).write_bytes(b"changed")
    assert (await client.get(f"{CC}/archive/{run['id']}/file", headers=sales)).status_code == 500
