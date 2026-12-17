"""S-48: scheduled reports (REQ-102; DF-19 ``report_schedules``).

A saved report-builder template is run daily, weekly or monthly, at an hour (UTC). Each run
covers the period that has just ended: yesterday, last week (Monday to Sunday) or last month,
for a dataset with a period; a dataset without one is taken as it stands at the run.

Each recipient (a member of staff) is sent a file of their own: a background download job
(``export_jobs``) asked for in the recipient's name, under the recipient's rights at the run,
so it is masked for their role and their download right is checked when it is prepared. A
recipient whose role no longer runs the template is left out of that run, and the run says
why. When the file is ready, or could not be prepared, the recipient is told in the platform
and by email: the name of the report and a link to Downloads, never the data.

The schedules run from the scheduled call that already prepares the downloads
(``POST /cc/exports/run``): no other cron is needed. A schedule belongs to the person who made
it; only they change, pause or delete it.
"""

from __future__ import annotations

import datetime as dt
import logging
import uuid
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import write_audit
from app.core.config import get_settings
from app.core.db import session_scope
from app.core.errors import AppError
from app.models import StaffMember, UserRole
from app.models.base import AppRole
from app.models.identity import User
from app.models.reports import SCHEDULE_FREQUENCIES, ExportJob, ReportSchedule, ReportTemplate
from app.services import notification_service
from app.services.control import builder, export_jobs, history
from app.services.control.access import PERSONAL, Staff, staff_for_job
from app.services.control.investor_file import _iso

log = logging.getLogger(__name__)

RECIPIENTS_MAX = 20
SCHEDULES_MAX = 50  # one person's schedules
RUNS_MAX = 20  # schedules one scheduled call runs
NOT_STAFF = "Not a member of staff any more."
NOT_RUN = "Their role does not run this template."
NOT_ASKED = "The file could not be asked for."
OWNER_GONE = "Paused: its owner no longer runs this template."
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def _bad(message: str) -> AppError:
    return AppError("CC_BAD_SCHEDULE", message, status_code=422)


def _forbidden() -> AppError:
    return AppError(
        "CC_FORBIDDEN", "Your role does not download from the Control Center.", status_code=403
    )


# ----------------------------------------------------------------------------- the calendar


def next_run(
    frequency: str, hour: int, weekday: int | None, month_day: int | None, after: dt.datetime
) -> dt.datetime:
    """The first time the schedule runs strictly after ``after`` (UTC)."""
    after = after.astimezone(dt.UTC)
    day = after.date()
    for _ in range(400):
        at = dt.datetime.combine(day, dt.time(hour), tzinfo=dt.UTC)
        fits = (
            frequency == "daily"
            or (frequency == "weekly" and day.weekday() == weekday)
            or (frequency == "monthly" and day.day == month_day)
        )
        if fits and at > after:
            return at
        day += dt.timedelta(days=1)
    raise AssertionError("no run within 400 days")  # pragma: no cover - every rule fits sooner


def period_before(frequency: str, run_at: dt.datetime) -> tuple[dt.date, dt.date]:
    """The period that ended before the run: yesterday, last week, or last month."""
    today = run_at.astimezone(dt.UTC).date()
    if frequency == "daily":
        day = today - dt.timedelta(days=1)
        return day, day
    if frequency == "weekly":
        monday = today - dt.timedelta(days=today.weekday() + 7)
        return monday, monday + dt.timedelta(days=6)
    first = today.replace(day=1)
    last = first - dt.timedelta(days=1)
    return last.replace(day=1), last


def _with_period(spec: dict[str, Any], frequency: str, run_at: dt.datetime) -> dict[str, Any]:
    """The period that ended before the run; for a list as at a month end, the month that ended
    last at the run (so a late job or a re-run makes the same file)."""
    r = builder.BY_CODE[spec["dataset"]]
    out = dict(spec)
    if any(p.kind == "month" for p in r.params):
        out["as_of"] = history.last_month_end(run_at.date()).isoformat()[:7]
    if any(p.kind == "period" for p in r.params):
        start, end = period_before(frequency, run_at)
        out.update(start=start.isoformat(), end=end.isoformat())
    return out


# ----------------------------------------------------------------------------- who receives


async def _staff_ids(session: AsyncSession) -> list[tuple[uuid.UUID, str, str | None]]:
    """Every open account with a Control Center role: the platform admins and the grants."""
    found = await session.execute(
        select(User.id, User.email, User.full_name)
        .where(
            User.closed_at.is_(None),
            or_(
                User.id.in_(select(UserRole.user_id).where(UserRole.role == AppRole.admin)),
                User.id.in_(select(StaffMember.user_id)),
            ),
        )
        .order_by(User.email)
    )
    return [(uid, email, name) for uid, email, name in found.all()]


async def recipients(session: AsyncSession, staff: Staff) -> list[dict[str, Any]]:
    """The members of staff a report can be sent to (each receives it under their own rights,
    so a name here is no promise of the data)."""
    return [
        {
            "user_id": str(uid),
            "email": staff.show(email, PERSONAL, "email"),
            "name": staff.show(name, PERSONAL),
        }
        for uid, email, name in await _staff_ids(session)
    ]


# ----------------------------------------------------------------------------- the schedules


def _row(s: ReportSchedule, t: ReportTemplate, staff: Staff) -> dict[str, Any]:
    return {
        "id": str(s.id),
        "template": {"id": str(t.id), "name": t.name, "dataset": t.dataset},
        "frequency": s.frequency,
        "weekday": s.weekday,
        "month_day": s.month_day,
        "hour": s.hour,
        "file_format": s.file_format,
        "recipients": [str(r) for r in s.recipients],
        "active": s.active,
        "next_run_at": _iso(s.next_run_at),
        "last_run_at": _iso(s.last_run_at),
        "last_result": s.last_result,
        "mine": s.owner_id == staff.user_id,
    }


async def mine(session: AsyncSession, staff: Staff) -> dict[str, Any]:
    """The person's schedules, the templates they can schedule, and who can receive them."""
    if not staff.exports:
        raise _forbidden()
    found = await session.execute(
        select(ReportSchedule, ReportTemplate)
        .join(ReportTemplate, ReportTemplate.id == ReportSchedule.template_id)
        .where(ReportSchedule.owner_id == staff.user_id)
        .order_by(ReportSchedule.created_at, ReportSchedule.id)
    )
    page = await builder.templates(session, staff)
    return {
        "schedules": [_row(s, t, staff) for s, t in found.all()],
        "templates": [
            {**t, "formats": _template_formats(t)} for t in page["templates"] if t["usable"]
        ],
        "recipients": await recipients(session, staff),
        "weekdays": list(WEEKDAYS),
    }


def _template_formats(t: dict[str, Any]) -> list[str]:
    r = builder.BY_CODE.get(t["dataset"])
    if r is None:
        return ["csv", "xlsx"]
    spec = {"group_by": t["spec"].get("group_by") or [], "totals": t["spec"].get("totals") or []}
    return list(builder._formats(r, spec))


def _int(raw: Any, what: str, low: int, high: int) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int) or not low <= raw <= high:
        raise _bad(f"Choose the {what} between {low} and {high}.")
    return raw


async def save(
    session: AsyncSession,
    staff: Staff,
    body: dict[str, Any],
    *,
    schedule_id: str | None = None,
    ip: str | None = None,
) -> dict[str, Any]:
    """Make a schedule, or change one of the person's own."""
    if not staff.exports:
        raise _forbidden()
    template_id = body.get("template_id")
    if not isinstance(template_id, str):
        raise _bad("Choose a saved template.")
    t = await builder._visible(session, staff, template_id)
    spec = builder.check(staff, t.spec)  # the template still runs for this person

    frequency = body.get("frequency")
    if frequency not in SCHEDULE_FREQUENCIES:
        raise _bad("Choose daily, weekly or monthly.")
    hour = _int(body.get("hour"), "hour", 0, 23)
    weekday = _int(body.get("weekday"), "day of the week", 0, 6) if frequency == "weekly" else None
    month_day = (
        _int(body.get("month_day"), "day of the month", 1, 28) if frequency == "monthly" else None
    )
    file_format = body.get("file_format")
    if file_format not in builder._formats(builder.BY_CODE[spec["dataset"]], spec):
        raise _bad("This report has no such file.")
    active = body.get("active", True)
    if not isinstance(active, bool):
        raise _bad("Active is yes or no.")

    raw = body.get("recipients")
    if not isinstance(raw, list) or not raw:
        raise _bad("Choose who receives the report.")
    try:
        chosen = list(dict.fromkeys(uuid.UUID(str(r)) for r in raw))
    except ValueError as exc:
        raise _bad("A recipient is not a member of staff.") from exc
    if len(chosen) > RECIPIENTS_MAX:
        raise _bad(f"Choose at most {RECIPIENTS_MAX} recipients.")
    # a recipient who is no longer on the staff is dropped, so such a schedule can still be
    # changed; at least one must remain
    known = {uid for uid, _, _ in await _staff_ids(session)}
    chosen = [r for r in chosen if r in known]
    if not chosen:
        raise _bad("Choose at least one member of staff to receive the report.")

    if schedule_id is None:
        count = await session.scalar(
            select(ReportSchedule.id)
            .where(ReportSchedule.owner_id == staff.user_id)
            .offset(SCHEDULES_MAX - 1)
            .limit(1)
        )
        if count is not None:
            raise _bad(f"You have {SCHEDULES_MAX} schedules. Delete one you no longer use.")
        s = ReportSchedule(id=uuid.uuid4(), owner_id=staff.user_id)
        before = None
        session.add(s)
    else:
        s = await _owned(session, staff, schedule_id)
        before = _audit_view(s)
    s.template_id, s.frequency, s.hour = t.id, frequency, hour
    s.weekday, s.month_day, s.file_format = weekday, month_day, file_format
    s.recipients, s.active = chosen, active
    s.next_run_at = next_run(frequency, hour, weekday, month_day, dt.datetime.now(dt.UTC))
    s.updated_at = dt.datetime.now(dt.UTC)
    await session.flush()
    await write_audit(
        session,
        action="cc.report_schedule_saved",
        entity_type="report_schedule",
        entity_id=str(s.id),
        actor_id=staff.user_id,
        before=before,
        after=_audit_view(s),
        ip=ip,
    )
    return _row(s, t, staff)


def _audit_view(s: ReportSchedule) -> dict[str, Any]:
    return {
        "template_id": str(s.template_id),
        "frequency": s.frequency,
        "weekday": s.weekday,
        "month_day": s.month_day,
        "hour": s.hour,
        "file_format": s.file_format,
        "recipients": [str(r) for r in s.recipients],
        "active": s.active,
    }


async def _owned(session: AsyncSession, staff: Staff, schedule_id: str) -> ReportSchedule:
    try:
        sid = uuid.UUID(schedule_id)
    except ValueError as exc:
        raise AppError("NOT_FOUND", "Schedule not found.", status_code=404) from exc
    s = await session.get(ReportSchedule, sid)
    if s is None or s.owner_id != staff.user_id:
        raise AppError("NOT_FOUND", "Schedule not found.", status_code=404)
    return s


async def set_active(
    session: AsyncSession,
    staff: Staff,
    schedule_id: str,
    *,
    active: bool,
    ip: str | None = None,
) -> dict[str, Any]:
    """Pause a schedule, or turn it on again: nothing else is checked, so a schedule whose
    template or recipients have changed can always be stopped."""
    if not staff.exports:
        raise _forbidden()
    s = await _owned(session, staff, schedule_id)
    before = _audit_view(s)
    s.active = active
    if active:
        s.next_run_at = next_run(
            s.frequency, s.hour, s.weekday, s.month_day, dt.datetime.now(dt.UTC)
        )
    s.updated_at = dt.datetime.now(dt.UTC)
    await session.flush()
    await write_audit(
        session,
        action="cc.report_schedule_saved",
        entity_type="report_schedule",
        entity_id=str(s.id),
        actor_id=staff.user_id,
        before=before,
        after=_audit_view(s),
        ip=ip,
    )
    t = await session.get(ReportTemplate, s.template_id)
    assert t is not None
    return _row(s, t, staff)


async def delete(
    session: AsyncSession, staff: Staff, schedule_id: str, *, ip: str | None = None
) -> dict[str, Any]:
    if not staff.exports:
        raise _forbidden()
    s = await _owned(session, staff, schedule_id)
    await write_audit(
        session,
        action="cc.report_schedule_deleted",
        entity_type="report_schedule",
        entity_id=str(s.id),
        actor_id=staff.user_id,
        before=_audit_view(s),
        ip=ip,
    )
    await session.delete(s)
    await session.flush()
    return {"deleted": str(s.id)}


# ----------------------------------------------------------------------------- running


async def _send_one(
    session: AsyncSession,
    s: ReportSchedule,
    t: ReportTemplate,
    recipient: uuid.UUID,
    run_at: dt.datetime,
) -> tuple[str | None, str | None]:
    """Ask for the recipient's file; (job id, None), or (None, why they were left out). The
    reason is said in general words: the owner is not told about a colleague's account."""
    try:
        who = await staff_for_job(session, recipient)
    except AppError:
        return None, NOT_STAFF
    if not builder._seen_by(t, who):
        return None, NOT_RUN
    try:
        spec = builder.check(who, _with_period(t.spec, s.frequency, run_at))
        if s.file_format not in builder._formats(builder.BY_CODE[spec["dataset"]], spec):
            return None, NOT_RUN
    except AppError:
        return None, NOT_RUN
    job = await export_jobs.request(
        session,
        who,
        address=builder.address(spec),
        file_format=s.file_format,
        build={**spec, "name": t.name},
        schedule_id=s.id,
    )
    return job["id"], None


async def _run_schedule(schedule_id: uuid.UUID, now: dt.datetime) -> bool:
    """Run one due schedule, in a transaction of its own; False when none was due."""
    async with session_scope() as session:
        s = await session.scalar(
            select(ReportSchedule)
            .where(
                ReportSchedule.id == schedule_id,
                ReportSchedule.active.is_(True),
                ReportSchedule.next_run_at <= now,
            )
            .with_for_update(skip_locked=True)
        )
        if s is None:
            return False
        t = await session.get(ReportTemplate, s.template_id)
        if t is None:  # pragma: no cover - the schedule goes with its template
            return False
        # late by more than one turn: it runs once, for the latest turn that has come
        run_at = latest_turn(s, now)
        s.last_run_at = now
        s.next_run_at = next_run(s.frequency, s.hour, s.weekday, s.month_day, now)
        # a schedule runs on its owner's word: when the owner can no longer run the template
        # (account closed, role or right taken away), it stops instead of sending on
        if not await _owner_runs(session, s, t):
            s.active = False
            s.last_result = {
                "run_for": _iso(run_at),
                "files": 0,
                "left_out": {},
                "paused": OWNER_GONE,
            }
            await write_audit(
                session,
                action="cc.report_schedule_paused",
                entity_type="report_schedule",
                entity_id=str(s.id),
                actor_id=None,
                after={"template": t.name, "reason": OWNER_GONE},
            )
            return True
        jobs: list[str] = []
        left_out: dict[str, str] = {}
        for r in s.recipients:
            try:
                async with session.begin_nested():
                    job_id, why = await _send_one(session, s, t, r, run_at)
            except Exception:  # one recipient never spoils the others
                log.exception("scheduled report %s: recipient %s", s.id, r)
                job_id, why = None, NOT_ASKED
            if job_id:
                jobs.append(job_id)
            else:
                left_out[str(r)] = why or NOT_ASKED
        s.last_result = {"run_for": _iso(run_at), "files": len(jobs), "left_out": left_out}
        await write_audit(
            session,
            action="cc.report_schedule_ran",
            entity_type="report_schedule",
            entity_id=str(s.id),
            actor_id=None,
            after={"template": t.name, "jobs": jobs, "left_out": left_out},
        )
        return True


async def run_due(*, now: dt.datetime | None = None) -> dict[str, int]:
    """Run the schedules that are due (oldest first). Safe to call from several places at
    once: a schedule is taken by one caller only."""
    now = now or dt.datetime.now(dt.UTC)
    async with session_scope() as session:
        due = list(
            await session.scalars(
                select(ReportSchedule.id)
                .where(ReportSchedule.active.is_(True), ReportSchedule.next_run_at <= now)
                .order_by(ReportSchedule.next_run_at)
                .limit(RUNS_MAX)
            )
        )
    ran = 0
    for sid in due:
        try:
            ran += await _run_schedule(sid, now)
        except Exception:
            log.exception("scheduled report %s failed", sid)
            await _move_on(sid, now)  # a broken schedule never holds up the others
    return {"schedules": ran}


async def _move_on(schedule_id: uuid.UUID, now: dt.datetime) -> None:
    try:
        async with session_scope() as session:
            s = await session.get(ReportSchedule, schedule_id)
            if s is None:
                return
            s.last_run_at = now
            s.last_result = {"run_for": _iso(now), "files": 0, "left_out": {}, "failed": True}
            s.next_run_at = next_run(s.frequency, s.hour, s.weekday, s.month_day, now)
    except Exception:  # noqa: BLE001 - logged; tried again at the next call
        log.exception("could not move scheduled report %s on", schedule_id)


async def _owner_runs(session: AsyncSession, s: ReportSchedule, t: ReportTemplate) -> bool:
    try:
        owner = await staff_for_job(session, s.owner_id)
    except AppError:
        return False
    if not owner.exports or not builder._seen_by(t, owner):
        return False
    try:
        builder.check(owner, t.spec)
    except AppError:
        return False
    return True


def latest_turn(s: ReportSchedule, now: dt.datetime) -> dt.datetime:
    """The latest time the schedule was due, at or before ``now``."""
    turn = s.next_run_at
    for _ in range(4000):
        after = next_run(s.frequency, s.hour, s.weekday, s.month_day, turn)
        if after > now:
            return turn
        turn = after
    return turn  # pragma: no cover - ten years late


# ----------------------------------------------------------------------------- telling


async def tell(job_id: uuid.UUID) -> None:
    """Tell the recipient of a scheduled file that it is ready, or why it is not: in the
    platform and by email, with the report's name and a link, never the data."""
    async with session_scope() as session:
        job = await session.get(ExportJob, job_id)
        if job is None or job.schedule_id is None or job.status not in ("done", "failed"):
            return
        name = notification_service.plain_text((job.build or {}).get("name") or "", 120)
        link = get_settings().app_base_url.rstrip("/") + "/control-center/downloads"
        if job.status == "done":
            title = "Your scheduled report is ready"
            message = f"{name}: the file is under Downloads in the Control Center."
        else:
            title = "Your scheduled report could not be prepared"
            message = f"{name}: open Downloads in the Control Center to see why."
        await notification_service.notify(
            session,
            user_id=job.requested_by,
            type="cc_scheduled_report",
            title=title,
            message=message,
            email_category="cc_reports",
            email_subject=title,
            email_body=f"{message}\n\n{link}",
        )


__all__ = [
    "delete",
    "latest_turn",
    "mine",
    "next_run",
    "period_before",
    "recipients",
    "run_due",
    "save",
    "set_active",
    "tell",
]
