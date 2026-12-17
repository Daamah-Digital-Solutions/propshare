"""P5-5 (S-48; REQ-102): scheduled reports. A template run daily, weekly or monthly over the
period that has just ended; a file for each recipient under their own rights; the recipient
told in the platform and by email with a link and no data; the schedule its owner's."""

from __future__ import annotations

import datetime as dt
import uuid

import pytest

from app.core.config import get_settings
from app.services.control import schedules
from app.tests.cc_helpers import staff
from app.tests.test_cc_money_db import _seed as _seed_money

CC = "/api/v1/cc"
BY_KIND = {"dataset": "R-18", "group_by": ["Kind"], "totals": ["Amount (USD)"]}
UTC = dt.UTC


CRON = {"X-Cron-Secret": "cron-test-secret"}


@pytest.fixture
def _folder(monkeypatch, tmp_path):
    monkeypatch.setattr(get_settings(), "cc_export_dir", str(tmp_path))
    monkeypatch.setattr(get_settings(), "cron_secret", "cron-test-secret")
    return tmp_path


def test_the_calendar():
    at = dt.datetime(2026, 12, 10, 9, 30, tzinfo=UTC)  # a Thursday
    assert schedules.next_run("daily", 6, None, None, at) == dt.datetime(
        2026, 12, 11, 6, tzinfo=UTC
    )
    assert schedules.next_run("daily", 10, None, None, at) == dt.datetime(
        2026, 12, 10, 10, tzinfo=UTC
    )
    # weekly on Monday; monthly on the 1st (into the next year)
    assert schedules.next_run("weekly", 7, 0, None, at) == dt.datetime(2026, 12, 14, 7, tzinfo=UTC)
    assert schedules.next_run("monthly", 0, None, 1, at) == dt.datetime(2027, 1, 1, 0, tzinfo=UTC)
    # exactly at the hour: the next one, never the same
    exact = dt.datetime(2026, 12, 10, 6, tzinfo=UTC)
    assert schedules.next_run("daily", 6, None, None, exact) == exact + dt.timedelta(days=1)

    run = dt.datetime(2026, 12, 10, 6, tzinfo=UTC)
    assert schedules.period_before("daily", run) == (dt.date(2026, 12, 9), dt.date(2026, 12, 9))
    assert schedules.period_before("weekly", run) == (dt.date(2026, 11, 30), dt.date(2026, 12, 6))
    assert schedules.period_before("monthly", run) == (dt.date(2026, 11, 1), dt.date(2026, 11, 30))
    jan = dt.datetime(2027, 1, 1, tzinfo=UTC)
    assert schedules.period_before("monthly", jan) == (dt.date(2026, 12, 1), dt.date(2026, 12, 31))


async def _template(client, headers, spec, name, shared=True) -> str:
    r = await client.post(
        f"{CC}/builder/templates",
        headers=headers,
        json={"name": name, "spec": spec, "shared": shared},
    )
    assert r.status_code == 200, r.text
    return r.json()["id"]


@pytest.mark.asyncio
async def test_a_schedule_sends_each_recipient_their_own_file_and_a_link(client, db, _folder):
    owner, owner_id = await staff(client, db, "owner@x.com", admin=True)
    fin, fin_id = await staff(client, db, "fin@cc.com", roles=("finance",))
    _, lister_id = await staff(client, db, "lister@cc.com", roles=("listings",))
    await _seed_money(client, db)
    tid = await _template(client, owner, BY_KIND, "Fees by kind")

    page = (await client.get(f"{CC}/schedules", headers=owner)).json()
    assert page["schedules"] == [] and [t["id"] for t in page["templates"]] == [tid]
    assert {r["user_id"] for r in page["recipients"]} >= {
        str(owner_id),
        str(fin_id),
        str(lister_id),
    }

    body = {
        "template_id": tid,
        "frequency": "daily",
        "hour": 6,
        "file_format": "xlsx",
        "recipients": [str(owner_id), str(fin_id), str(lister_id)],
    }
    r = await client.post(f"{CC}/schedules", headers=owner, json=body)
    assert r.status_code == 200, r.text
    sid = r.json()["id"]
    assert r.json()["next_run_at"] > dt.datetime.now(UTC).isoformat()[:10]

    # not due yet: nothing runs
    r = await client.post(f"{CC}/exports/run", headers=CRON)
    assert r.status_code == 200, r.text
    assert r.json()["schedules"] == 0
    # due: the run covers yesterday (UTC) and asks a file for each recipient who runs it
    db(
        "UPDATE report_schedules SET next_run_at = now() - interval '1 minute' WHERE id = :i",
        i=sid,
    )
    r = await client.post(f"{CC}/exports/run", headers=CRON)
    assert r.status_code == 200, r.text
    assert r.json()["schedules"] == 1
    jobs = db(
        "SELECT requested_by, status, rows, build, file_format FROM export_jobs "
        "WHERE schedule_id = :i ORDER BY requested_by",
        i=sid,
    )
    assert {j[0] for j in jobs} == {owner_id, fin_id}
    run_day = db("SELECT last_run_at FROM report_schedules WHERE id = :i", i=sid)[0][0]
    yesterday = (run_day.astimezone(UTC).date() - dt.timedelta(days=1)).isoformat()
    for _, status, _rows, build, file_format in jobs:
        assert status == "done" and file_format == "xlsx"
        assert (build["start"], build["end"], build["name"]) == (
            yesterday,
            yesterday,
            "Fees by kind",
        )

    # the role that does not download revenue is left out, and the run says why
    s = db("SELECT last_result, next_run_at, active FROM report_schedules WHERE id = :i", i=sid)
    result, next_at, active = s[0]
    assert result["files"] == 2 and list(result["left_out"]) == [str(lister_id)]
    assert next_at > run_day and active

    # each recipient is told: in the platform and by email, a link and no data
    told = db(
        "SELECT user_id, title, message FROM notifications WHERE type = 'cc_scheduled_report'"
    )
    assert {t[0] for t in told} == {owner_id, fin_id}
    assert all(t[1] == "Your scheduled report is ready" for t in told)
    mails = db("SELECT to_email, body FROM email_outbox WHERE category = 'cc_reports'")
    assert {m[0] for m in mails} == {"owner@x.com", "fin@cc.com"}
    for _, text in mails:
        assert "/control-center/downloads" in text and "Fees by kind" in text
        assert "Transfer fee" not in text and "8.00" not in text

    # the file is the recipient's: found under their Downloads
    rows = (await client.get(f"{CC}/exports", headers=fin)).json()["rows"]
    assert len(rows) == 1 and rows[0]["built"]["name"] == "Fees by kind"
    f = await client.get(f"{CC}/exports/{rows[0]['id']}/file", headers=fin)
    assert f.status_code == 200

    audit = [a for (a,) in db("SELECT action FROM audit_log WHERE action LIKE 'cc.report_sch%'")]
    assert audit.count("cc.report_schedule_saved") == 1
    assert audit.count("cc.report_schedule_ran") == 1

    # a file that could not be prepared is told too, with no reason in the email
    db(
        "UPDATE export_jobs SET status = 'failed', error = 'x' WHERE schedule_id = :i "
        "AND requested_by = :u",
        i=sid,
        u=fin_id,
    )
    job_id = db(
        "SELECT id FROM export_jobs WHERE schedule_id = :i AND requested_by = :u",
        i=sid,
        u=fin_id,
    )[0][0]
    await schedules.tell(job_id)
    told = db(
        "SELECT title FROM notifications WHERE type = 'cc_scheduled_report' AND user_id = :u "
        "ORDER BY created_at",
        u=fin_id,
    )
    assert told[-1][0] == "Your scheduled report could not be prepared"


@pytest.mark.asyncio
async def test_a_schedule_is_its_owners_and_its_choices_are_checked(client, db, _folder):
    owner, owner_id = await staff(client, db, "owner@x.com", admin=True)
    other, _ = await staff(client, db, "other@x.com", admin=True)
    fin, fin_id = await staff(client, db, "fin@cc.com", roles=("finance",))
    _, investor_id = await staff(client, db, "investor@x.com")  # no Control Center role
    await _seed_money(client, db)
    tid = await _template(client, owner, BY_KIND, "Fees by kind")
    private = await _template(client, owner, BY_KIND, "Mine only", shared=False)
    listing = await _template(client, owner, {"dataset": "R-01", "columns": ["Email"]}, "People")
    good = {
        "template_id": tid,
        "frequency": "weekly",
        "weekday": 0,
        "hour": 7,
        "file_format": "pdf",
        "recipients": [str(owner_id)],
    }
    for change in (
        {"frequency": "hourly"},
        {"weekday": None},
        {"weekday": 7},
        {"hour": 24},
        {"frequency": "monthly", "month_day": 29},
        {"frequency": "monthly"},
        {"recipients": []},
        {"recipients": [str(investor_id)]},
        {"recipients": ["nobody"]},
        {"recipients": [str(uuid.uuid4()) for _ in range(21)]},
        {"template_id": listing, "file_format": "pdf"},  # a list without PDF
        {"file_format": "doc"},
    ):
        r = await client.post(f"{CC}/schedules", headers=owner, json={**good, **change})
        assert r.status_code == 422, (change, r.text)
    r = await client.post(f"{CC}/schedules", headers=owner, json=good)
    assert r.status_code == 200, r.text
    sid = r.json()["id"]
    assert r.json()["next_run_at"].startswith("20") and r.json()["weekday"] == 0

    # another's private template cannot be scheduled; another's schedule is not theirs
    r = await client.post(f"{CC}/schedules", headers=other, json={**good, "template_id": private})
    assert r.status_code == 404
    assert (await client.get(f"{CC}/schedules", headers=other)).json()["schedules"] == []
    r = await client.put(f"{CC}/schedules/{sid}", headers=other, json=good)
    assert r.status_code == 404
    r = await client.delete(f"{CC}/schedules/{sid}", headers=other)
    assert r.status_code == 404
    # finance cannot schedule the investors list it does not download
    r = await client.post(
        f"{CC}/schedules",
        headers=fin,
        json={**good, "template_id": listing, "file_format": "csv", "recipients": [str(fin_id)]},
    )
    assert r.status_code == 404

    # paused: it does not run when due
    r = await client.put(f"{CC}/schedules/{sid}", headers=owner, json={**good, "active": False})
    assert r.status_code == 200 and r.json()["active"] is False
    db("UPDATE report_schedules SET next_run_at = now() - interval '1 day' WHERE id = :i", i=sid)
    assert (await client.post(f"{CC}/exports/run", headers=CRON)).json()["schedules"] == 0

    # deleting the template takes its schedules with it; deleting a schedule is logged
    r = await client.delete(f"{CC}/schedules/{sid}", headers=owner)
    assert r.status_code == 200
    assert (await client.get(f"{CC}/schedules", headers=owner)).json()["schedules"] == []
    r = await client.post(f"{CC}/schedules", headers=owner, json=good)
    await client.delete(f"{CC}/builder/templates/{tid}", headers=owner)
    assert db("SELECT count(*) FROM report_schedules")[0][0] == 0
    actions = [a for (a,) in db("SELECT action FROM audit_log WHERE action LIKE 'cc.report_sch%'")]
    assert "cc.report_schedule_deleted" in actions

    # a role without any download opens no schedules
    nobody, _ = await staff(client, db, "lister@cc.com", roles=("executive",))
    db("UPDATE staff_role_areas SET can_export = false WHERE role_key = 'executive'")
    assert (await client.get(f"{CC}/schedules", headers=nobody)).status_code == 403


def test_a_late_run_covers_the_latest_turn():
    s = schedules.ReportSchedule(
        frequency="daily",
        hour=6,
        weekday=None,
        month_day=None,
        next_run_at=dt.datetime(2026, 12, 7, 6, tzinfo=UTC),
    )
    # the cron was down from the 7th to the 10th at 10:00: one run, for the 10th's turn
    now = dt.datetime(2026, 12, 10, 10, tzinfo=UTC)
    turn = schedules.latest_turn(s, now)
    assert turn == dt.datetime(2026, 12, 10, 6, tzinfo=UTC)
    assert schedules.period_before("daily", turn) == (dt.date(2026, 12, 9), dt.date(2026, 12, 9))
    # on time: its own turn
    assert schedules.latest_turn(s, dt.datetime(2026, 12, 7, 6, 3, tzinfo=UTC)) == s.next_run_at


@pytest.mark.asyncio
async def test_a_schedule_never_jams(client, db, _folder, monkeypatch):
    owner, owner_id = await staff(client, db, "owner@x.com", admin=True)
    fin, fin_id = await staff(client, db, "fin@cc.com", roles=("finance",))
    _, gone_id = await staff(client, db, "gone@cc.com", roles=("finance",))
    await _seed_money(client, db)
    tid = await _template(client, owner, BY_KIND, "Fees by kind")
    body = {
        "template_id": tid,
        "frequency": "daily",
        "hour": 6,
        "file_format": "xlsx",
        "recipients": [str(owner_id), str(gone_id)],
    }
    sid = (await client.post(f"{CC}/schedules", headers=owner, json=body)).json()["id"]

    # a recipient who leaves the staff: the schedule can still be paused and changed, and the
    # save drops them; the reason the owner sees says nothing of their account
    db("DELETE FROM staff_members WHERE user_id = :u", u=gone_id)
    r = await client.put(f"{CC}/schedules/{sid}/active", headers=owner, json={"active": False})
    assert r.status_code == 200 and r.json()["active"] is False
    r = await client.put(f"{CC}/schedules/{sid}/active", headers=owner, json={"active": True})
    assert r.status_code == 200 and r.json()["active"] is True
    r = await client.put(f"{CC}/schedules/{sid}/active", headers=fin, json={"active": False})
    assert r.status_code == 404
    db("UPDATE report_schedules SET next_run_at = now() - interval '1 minute' WHERE id = :i", i=sid)
    assert (await client.post(f"{CC}/exports/run", headers=CRON)).json()["schedules"] == 1
    result = db("SELECT last_result FROM report_schedules WHERE id = :i", i=sid)[0][0]
    assert result["files"] == 1 and result["left_out"] == {str(gone_id): schedules.NOT_STAFF}
    r = await client.put(f"{CC}/schedules/{sid}", headers=owner, json=body)
    assert r.status_code == 200 and r.json()["recipients"] == [str(owner_id)]

    # a scheduled file is not held to the five-at-once limit, nor does it hold the person's own
    db(
        "UPDATE export_jobs SET status = 'queued' WHERE requested_by = :u AND schedule_id = :i",
        u=owner_id,
        i=sid,
    )
    for _ in range(6):
        db(
            "UPDATE report_schedules SET next_run_at = now() - interval '1 minute' WHERE id = :i",
            i=sid,
        )
        await schedules.run_due()
    assert (
        db(
            "SELECT count(*) FROM export_jobs WHERE requested_by = :u AND schedule_id = :i",
            u=owner_id,
            i=sid,
        )[0][0]
        == 7
    )
    r = await client.post(
        f"{CC}/exports",
        headers=owner,
        json={"address": "/api/v1/cc/money/revenue", "file_format": "csv"},
    )
    assert r.status_code != 429, r.text

    # one recipient failing for any reason leaves only them out
    real = schedules.export_jobs.request
    seen: list[uuid.UUID] = []

    async def flaky(session, who, **kw):
        seen.append(who.user_id)
        if who.user_id == fin_id:
            raise RuntimeError("boom")
        return await real(session, who, **kw)

    monkeypatch.setattr(schedules.export_jobs, "request", flaky)
    body2 = {**body, "recipients": [str(fin_id), str(owner_id)]}
    r = await client.put(f"{CC}/schedules/{sid}", headers=owner, json=body2)
    assert r.status_code == 200
    db("UPDATE report_schedules SET next_run_at = now() - interval '1 minute' WHERE id = :i", i=sid)
    await schedules.run_due()
    result = db("SELECT last_result FROM report_schedules WHERE id = :i", i=sid)[0][0]
    assert result["files"] == 1 and result["left_out"] == {str(fin_id): schedules.NOT_ASKED}

    # a schedule that breaks outright moves on to its next turn instead of jamming the queue
    async def broken(*a, **kw):
        raise RuntimeError("broken")

    monkeypatch.setattr(schedules, "_owner_runs", broken)
    db("UPDATE report_schedules SET next_run_at = now() - interval '1 minute' WHERE id = :i", i=sid)
    assert (await schedules.run_due())["schedules"] == 0
    nxt, result = db("SELECT next_run_at, last_result FROM report_schedules WHERE id = :i", i=sid)[
        0
    ]
    assert nxt > dt.datetime.now(UTC) and result["failed"] is True
    monkeypatch.undo()

    # the owner can no longer run it (role taken away): it pauses itself and sends nothing
    fsid = (
        await client.post(
            f"{CC}/schedules",
            headers=fin,
            json={**body, "recipients": [str(fin_id), str(owner_id)]},
        )
    ).json()["id"]
    before = db("SELECT count(*) FROM export_jobs WHERE schedule_id = :i", i=fsid)[0][0]
    db("DELETE FROM staff_members WHERE user_id = :u", u=fin_id)
    db(
        "UPDATE report_schedules SET next_run_at = now() - interval '1 minute' WHERE id = :i",
        i=fsid,
    )
    await schedules.run_due()
    active, result = db("SELECT active, last_result FROM report_schedules WHERE id = :i", i=fsid)[0]
    assert active is False and result["paused"] == schedules.OWNER_GONE
    assert db("SELECT count(*) FROM export_jobs WHERE schedule_id = :i", i=fsid)[0][0] == before
    assert (
        db("SELECT count(*) FROM audit_log WHERE action = 'cc.report_schedule_paused'")[0][0] == 1
    )

    # deleting a shared template logs each schedule that goes with it, whoever's it was
    await client.delete(f"{CC}/builder/templates/{tid}", headers=owner)
    gone = db(
        "SELECT entity_id FROM audit_log WHERE action = 'cc.report_schedule_deleted' "
        "AND after->>'reason' = 'its template was deleted'"
    )
    assert {g[0] for g in gone} == {sid, fsid}
