"""S-47: the report builder (REQ-101; DF-19 ``report_templates``).

A member of staff builds a report on one of the library's datasets (``reports.REPORTS``, those
downloaded through a list's route): the record it is about when it is about one, the list's
own filters (its choice, the period, test data), conditions on the values, grouping with the
number of records and totals, or the columns to keep. ``check`` turns what was sent into the
choices the builder runs, refusing anything the dataset does not have.

The preview runs the list's own download route inside this server, under the person's rights
(``export_jobs._run_route``), with the builder's choices applied to its rows
(``report_build``): what the screen shows, the file holds. A download is a background job that
keeps the choices (``export_jobs.request(build=...)``). Both are in the audit log, the preview
as ``cc.report_previewed``.

A template keeps the checked choices under a name. Run again, it gives the same result for the
same data (the fingerprint says so); it is checked again each time, under the rights of the
person running it. A template shared with the team is run by each colleague under their own
rights, and only by those whose role downloads its dataset; only its owner changes or deletes
it.
"""

from __future__ import annotations

import asyncio
import dataclasses
import datetime as dt
import re
import uuid
import weakref
from typing import Any
from urllib.parse import urlencode

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import write_audit
from app.core.db import session_scope
from app.core.errors import AppError
from app.models.reports import ReportSchedule, ReportTemplate
from app.services.control import export, export_jobs, history, report_build
from app.services.control.access import Staff
from app.services.control.investor_file import _iso
from app.services.control.reports import BY_CODE, PREFIX, REPORTS, Report, _opens, _shown

PREVIEW_ROWS = 200  # rows of the result shown on screen (the file holds them all)
PREVIEW_MAX = export.EXPORT_MAX  # rows of the list a preview reads
CONDITIONS_MAX = 10
GROUP_MAX = 3
TOTALS_MAX = 6
TEMPLATES_MAX = 100  # one person's templates
NAME_MAX = 120
VALUE_MAX = 200
SPAN_MAX = 3660  # days in one period
PREVIEWS_AT_ONCE = 2  # previews one server worker reads at the same time (the rest wait)
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def _forbidden() -> AppError:
    return AppError(
        "CC_FORBIDDEN", "Your role does not download from the Control Center.", status_code=403
    )


def _bad(message: str) -> AppError:
    return AppError("CC_BAD_BUILD", message, status_code=422)


# reports whose rows mix what they measure (counts, money in several currencies, hours,
# percentages): a total or a group of their values would add unlike things
MIXED = frozenset({"R-25", "R-26", "R-27"})


def _buildable(r: Report) -> bool:
    return bool(r.path) and not r.waits and not r.statement and r.code not in MIXED


def datasets(staff: Staff) -> list[dict[str, Any]]:
    """The datasets this role builds on: the library's lists it downloads."""
    return [_shown(r) for r in REPORTS if _buildable(r) and _opens(staff, r)]


def _dataset(staff: Staff, code: Any) -> Report:
    r = BY_CODE.get(code) if isinstance(code, str) else None
    if r is None or not _buildable(r):
        raise AppError("NOT_FOUND", "There is no such dataset.", status_code=404)
    if not _opens(staff, r):
        raise AppError("CC_FORBIDDEN", "Your role does not download this dataset.", status_code=403)
    return r


def _choice_param(r: Report):
    return next((p for p in r.params if p.kind == "choice"), None)


def columns_of(r: Report, choice: dict[str, str]) -> tuple[str, ...]:
    p = _choice_param(r)
    if p is not None and choice.get(p.name) in r.columns_by:
        return r.columns_by[choice[p.name]]
    return r.columns


def _names(raw: Any, header: tuple[str, ...], what: str, most: int) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list) or not all(isinstance(c, str) for c in raw):
        raise _bad(f"The {what} must be a list of column names.")
    names = list(dict.fromkeys(c.strip() for c in raw if c.strip()))
    if len(names) > most:
        raise _bad(f"Choose at most {most} {what}.")
    unknown = [c for c in names if c not in header]
    if unknown:
        raise AppError(
            "CC_BAD_COLUMNS",
            "This dataset has no column named: " + ", ".join(unknown),
            status_code=422,
        )
    return names


def _day(raw: Any, what: str) -> dt.date | None:
    if raw in (None, ""):
        return None
    if not isinstance(raw, str):
        raise _bad(f"The {what} day is not a date.")
    try:
        return dt.date.fromisoformat(raw)
    except ValueError as exc:
        raise _bad(f"The {what} day is not a date.") from exc


def check(staff: Staff, raw: Any) -> dict[str, Any]:
    """The builder's choices, checked against the dataset and the role: the only shape a
    preview, a download or a template is run from."""
    if not staff.exports:
        raise _forbidden()
    if not isinstance(raw, dict):
        raise _bad("Choose a dataset.")
    r = _dataset(staff, raw.get("dataset"))
    spec: dict[str, Any] = {"dataset": r.code}

    record = raw.get("record")
    if r.scope:
        try:
            spec["record"] = str(uuid.UUID(str(record).strip()))
        except ValueError as exc:
            raise _bad("Enter the id of the record this report is about.") from exc
    elif record not in (None, ""):
        raise _bad("This dataset is not about one record.")

    choice_in = raw.get("choice") or {}
    if not isinstance(choice_in, dict):
        raise _bad("The list's choice is not valid.")
    choice: dict[str, str] = {}
    for p in r.params:
        if p.kind == "choice":
            v = choice_in.get(p.name) or p.default or p.choices[0]
            if v not in p.choices:
                raise _bad(f"{v} is not one of this dataset's choices.")
            choice[p.name] = v
    if set(choice_in) - set(choice):
        raise _bad("This dataset has no such choice.")
    spec["choice"] = choice

    period = next((p for p in r.params if p.kind == "period"), None)
    start, end = _day(raw.get("start"), "first"), _day(raw.get("end"), "last")
    if period is None and (start or end):
        raise _bad("This dataset has no period.")
    if period is not None and period.required and not (start and end):
        raise _bad("Choose the first and the last day.")
    if start and end and start > end:
        raise _bad("The first day is after the last day.")
    if start and end and (end - start).days > SPAN_MAX:
        raise _bad("Choose a period of at most ten years.")
    spec["start"] = start.isoformat() if start else None
    spec["end"] = end.isoformat() if end else None

    with_test = raw.get("include_test", False)
    if not isinstance(with_test, bool):
        raise _bad("Show test data is yes or no.")
    if with_test and not any(p.kind == "test" for p in r.params):
        raise _bad("This dataset has no test data to show.")
    spec["include_test"] = with_test

    # a list as at a month end (R-29): the month, YYYY-MM; none = the month that ended last
    as_of = raw.get("as_of")
    if as_of not in (None, ""):
        if not any(p.kind == "month" for p in r.params):
            raise _bad("This dataset has no month.")
        if not isinstance(as_of, str):
            raise _bad("Choose a month as YYYY-MM.")
        spec["as_of"] = history.month_end(as_of).isoformat()[:7]

    header = columns_of(r, choice)
    conditions_in = raw.get("conditions") or []
    if not isinstance(conditions_in, list) or len(conditions_in) > CONDITIONS_MAX:
        raise _bad(f"Add at most {CONDITIONS_MAX} conditions.")
    conditions: list[dict[str, str]] = []
    for c in conditions_in:
        if not isinstance(c, dict):
            raise _bad("A condition is not valid.")
        column, op, value = c.get("column"), c.get("op"), c.get("value") or ""
        if not isinstance(column, str) or column not in header:
            raise AppError(
                "CC_BAD_COLUMNS",
                f"This dataset has no column named: {column}",
                status_code=422,
            )
        if not isinstance(op, str) or op not in report_build.OPS:
            raise _bad("A condition's test is not one the builder knows.")
        if not isinstance(value, str) or len(value) > VALUE_MAX:
            raise _bad(f"A condition's value is at most {VALUE_MAX} characters.")
        if _CONTROL.search(value):
            raise _bad("A condition's value holds a character that cannot be kept.")
        value = "" if op in report_build.NO_VALUE else value.strip()
        if op not in report_build.NO_VALUE and not value:
            raise _bad(f"Enter the value the condition on {column} tests.")
        conditions.append({"column": column, "op": op, "value": value})
    spec["conditions"] = conditions

    group_by = _names(raw.get("group_by"), header, "columns to group by", GROUP_MAX)
    totals = _names(raw.get("totals"), header, "columns to total", TOTALS_MAX)
    if set(group_by) & set(totals):
        raise _bad("A column is either grouped by or totalled, not both.")
    spec["group_by"], spec["totals"] = group_by, totals
    # grouped, the columns are the groups and the totals
    spec["columns"] = (
        [] if group_by or totals else _names(raw.get("columns"), header, "columns", len(header))
    )
    return spec


def address(spec: dict[str, Any]) -> str:
    """The dataset's download address with the list's own filters."""
    r = BY_CODE[spec["dataset"]]
    path = r.path.replace("{id}", spec.get("record") or "")
    q: dict[str, str] = dict(spec.get("choice") or {})
    if spec.get("start"):
        q["start"] = spec["start"]
    if spec.get("end"):
        q["end"] = spec["end"]
    if spec.get("include_test"):
        q["include_test"] = "true"
    if spec.get("as_of"):
        q["as_of"] = spec["as_of"]
    qs = urlencode(q)
    if not qs:
        return PREFIX + path
    return PREFIX + path + ("&" if "?" in path else "?") + qs


def _formats(r: Report, spec: dict[str, Any]) -> tuple[str, ...]:
    """CSV and Excel always; PDF where the dataset has one, and for any summary (grouped or
    totalled), which is short enough to print."""
    summary = bool(spec["group_by"] or spec["totals"])
    return ("csv", "xlsx", "pdf") if summary or "pdf" in r.formats else ("csv", "xlsx")


_GATES: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = (
    weakref.WeakKeyDictionary()
)


def _gate() -> asyncio.Semaphore:
    """At most ``PREVIEWS_AT_ONCE`` previews read their list at once in this server worker:
    each may read up to ``PREVIEW_MAX`` rows while the API keeps answering."""
    loop = asyncio.get_running_loop()
    gate = _GATES.get(loop)
    if gate is None:
        gate = _GATES[loop] = asyncio.Semaphore(PREVIEWS_AT_ONCE)
    return gate


async def _run(staff: Staff, spec: dict[str, Any], name: str, ip: str | None) -> export.Captured:
    full = address(spec)
    path, _, query = full.partition("?")
    job = export_jobs._Spec(f"preview-{uuid.uuid4().hex[:12]}", path, query, "csv", "")
    # a fresh copy: what the list records about the download stays with this run
    runner = dataclasses.replace(staff, downloaded_from=[])
    try:
        async with _gate():
            with export.background(
                job.id, build={**spec, "name": name}, preview=True, limit=PREVIEW_MAX
            ) as cap:
                status, _, _ = await export_jobs._run_route(job, runner, ip)
    except AppError as exc:
        if exc.audit is None:  # a refusal of the list's own is in the log already
            await _failed(staff, spec, name, exc, ip)
        raise
    if status != 200:
        raise AppError(
            "CC_BUILD_FAILED", "The dataset could not be read. Try again.", status_code=502
        )
    return cap


async def _failed(
    staff: Staff, spec: dict[str, Any], name: str, exc: AppError, ip: str | None
) -> None:
    """A preview that could not be shown (too long, a column that cannot be totalled) is in
    the audit log too, with why."""
    async with session_scope() as session:
        await write_audit(
            session,
            action="cc.report_preview_failed",
            entity_type="report_build",
            entity_id=spec["dataset"],
            actor_id=staff.user_id,
            after={"build": {**spec, "name": name}, "error": exc.code},
            ip=ip,
        )


async def preview(
    staff: Staff, raw: Any, *, name: str = "", ip: str | None = None
) -> dict[str, Any]:
    """The built report on screen: its first rows, how many there are, and its fingerprint."""
    spec = check(staff, raw)
    cap = await _run(staff, spec, name, ip)
    return {
        "spec": spec,
        "title": cap.title,
        "filters": cap.filters_text,
        "header": cap.header,
        "rows": [[report_build.plain(v) for v in r] for r in cap.rows[:PREVIEW_ROWS]],
        "total": len(cap.rows),
        "shown": min(len(cap.rows), PREVIEW_ROWS),
        "source_rows": cap.source_rows,
        "fingerprint": cap.fingerprint,
        "formats": list(_formats(BY_CODE[spec["dataset"]], spec)),
    }


async def download(
    session: AsyncSession,
    staff: Staff,
    raw: Any,
    *,
    file_format: str,
    name: str = "",
    ip: str | None = None,
) -> dict[str, Any]:
    """The built report as a file, prepared in the background with these very choices."""
    spec = check(staff, raw)
    if file_format not in _formats(BY_CODE[spec["dataset"]], spec):
        raise AppError("CC_BAD_EXPORT", "This report has no such file.", status_code=422)
    return await export_jobs.request(
        session,
        staff,
        address=address(spec),
        file_format=file_format,
        build={**spec, "name": name[:NAME_MAX]},
        ip=ip,
    )


# ----------------------------------------------------------------------------- templates


def _usable(t: ReportTemplate, staff: Staff) -> bool:
    r = BY_CODE.get(t.dataset)
    return r is not None and _buildable(r) and _opens(staff, r)


def _seen_by(t: ReportTemplate, staff: Staff) -> bool:
    """The owner's always; a colleague's when shared, on a dataset this role downloads, and
    when this role sees every kind of data the owner saw (its condition values are shown)."""
    if t.owner_id == staff.user_id:
        return True
    return t.shared and _usable(t, staff) and set(t.sees or ()) <= set(staff.sees)


def _template_row(t: ReportTemplate, staff: Staff) -> dict[str, Any]:
    r = BY_CODE.get(t.dataset)
    usable = _usable(t, staff)
    return {
        "id": str(t.id),
        "name": t.name,
        "dataset": t.dataset,
        "dataset_title": r.title if r is not None else t.dataset,
        "spec": t.spec,
        "shared": t.shared,
        "mine": t.owner_id == staff.user_id,
        "usable": usable,
        "created_at": _iso(t.created_at),
        "updated_at": _iso(t.updated_at),
    }


async def templates(session: AsyncSession, staff: Staff) -> dict[str, Any]:
    """The person's own templates (each says whether their role still runs it), and the
    templates colleagues shared on datasets this role downloads."""
    if not staff.exports:
        raise _forbidden()
    found = await session.scalars(
        select(ReportTemplate)
        .where(or_(ReportTemplate.owner_id == staff.user_id, ReportTemplate.shared.is_(True)))
        .order_by(func.lower(ReportTemplate.name), ReportTemplate.id)
    )
    return {"templates": [_template_row(t, staff) for t in found if _seen_by(t, staff)]}


async def _visible(session: AsyncSession, staff: Staff, template_id: str) -> ReportTemplate:
    if not staff.exports:
        raise _forbidden()
    try:
        tid = uuid.UUID(template_id)
    except ValueError as exc:
        raise AppError("NOT_FOUND", "Template not found.", status_code=404) from exc
    t = await session.get(ReportTemplate, tid)
    if t is None or not _seen_by(t, staff):
        raise AppError("NOT_FOUND", "Template not found.", status_code=404)
    return t


async def _owned(session: AsyncSession, staff: Staff, template_id: str) -> ReportTemplate:
    t = await _visible(session, staff, template_id)
    if t.owner_id != staff.user_id:
        raise AppError(
            "CC_FORBIDDEN", "Only the person who saved a template changes it.", status_code=403
        )
    return t


def _name(raw: Any) -> str:
    name = " ".join(str(raw or "").split())
    if not name:
        raise _bad("Give the template a name.")
    if len(name) > NAME_MAX:
        raise _bad(f"A template's name is at most {NAME_MAX} characters.")
    if _CONTROL.search(name):
        raise _bad("A template's name holds a character that cannot be kept.")
    return name


async def save(
    session: AsyncSession,
    staff: Staff,
    *,
    name: Any,
    spec: Any,
    shared: bool = False,
    template_id: str | None = None,
    ip: str | None = None,
) -> dict[str, Any]:
    """Save the choices as a new template, or over one of the person's own."""
    checked = check(staff, spec)
    name = _name(name)
    if template_id is None:
        count = await session.scalar(
            select(func.count())
            .select_from(ReportTemplate)
            .where(ReportTemplate.owner_id == staff.user_id)
        )
        if (count or 0) >= TEMPLATES_MAX:
            raise _bad(f"You have {TEMPLATES_MAX} templates. Delete one you no longer use.")
        t = ReportTemplate(id=uuid.uuid4(), owner_id=staff.user_id)
        before = None
        session.add(t)
    else:
        t = await _owned(session, staff, template_id)
        before = {"name": t.name, "shared": t.shared, "spec": t.spec}
    t.name, t.dataset, t.spec, t.shared = name, checked["dataset"], checked, bool(shared)
    # what the owner saw matters only when a condition holds a value they typed (an email,
    # a name): such a template is shown to colleagues whose role sees as much
    valued = any(c["value"] for c in checked["conditions"])
    t.sees = sorted(staff.sees) if valued else []
    t.updated_at = dt.datetime.now(dt.UTC)
    try:
        async with session.begin_nested():
            await session.flush()
    except IntegrityError as exc:
        raise AppError(
            "CC_TEMPLATE_NAME_TAKEN",
            "You already have a template with this name.",
            status_code=409,
        ) from exc
    await write_audit(
        session,
        action="cc.report_template_saved",
        entity_type="report_template",
        entity_id=str(t.id),
        actor_id=staff.user_id,
        before=before,
        after={"name": t.name, "shared": t.shared, "spec": checked},
        ip=ip,
    )
    await session.refresh(t)
    return _template_row(t, staff)


async def delete(
    session: AsyncSession, staff: Staff, template_id: str, *, ip: str | None = None
) -> dict[str, Any]:
    t = await _owned(session, staff, template_id)
    # its schedules go with it (anyone's, if it was shared): each leaves a line in the log
    gone = await session.scalars(select(ReportSchedule).where(ReportSchedule.template_id == t.id))
    for sched in gone:
        await write_audit(
            session,
            action="cc.report_schedule_deleted",
            entity_type="report_schedule",
            entity_id=str(sched.id),
            actor_id=staff.user_id,
            before={"template": t.name, "owner": str(sched.owner_id)},
            after={"reason": "its template was deleted"},
            ip=ip,
        )
    await write_audit(
        session,
        action="cc.report_template_deleted",
        entity_type="report_template",
        entity_id=str(t.id),
        actor_id=staff.user_id,
        before={"name": t.name, "shared": t.shared, "spec": t.spec},
        ip=ip,
    )
    await session.delete(t)
    await session.flush()
    return {"deleted": str(t.id)}


async def run_template(
    session: AsyncSession, staff: Staff, template_id: str, *, ip: str | None = None
) -> dict[str, Any]:
    """The template's preview: its saved choices, checked again under this person's rights."""
    t = await _visible(session, staff, template_id)
    out = await preview(staff, t.spec, name=t.name, ip=ip)
    return {**out, "template": _template_row(t, staff)}


async def download_template(
    session: AsyncSession,
    staff: Staff,
    template_id: str,
    *,
    file_format: str,
    ip: str | None = None,
) -> dict[str, Any]:
    t = await _visible(session, staff, template_id)
    return await download(session, staff, t.spec, file_format=file_format, name=t.name, ip=ip)


async def page(session: AsyncSession, staff: Staff) -> dict[str, Any]:
    """What the builder opens with: the datasets, the tests a condition can make, the limits,
    and the templates."""
    if not staff.exports:
        raise _forbidden()
    return {
        "datasets": datasets(staff),
        "ops": [{"op": k, "label": v} for k, v in report_build.OPS.items()],
        "no_value": list(report_build.NO_VALUE),
        "limits": {
            "conditions": CONDITIONS_MAX,
            "group_by": GROUP_MAX,
            "totals": TOTALS_MAX,
            "preview_rows": PREVIEW_ROWS,
            "preview_max": PREVIEW_MAX,
        },
        **(await templates(session, staff)),
    }


__all__ = [
    "check",
    "delete",
    "download",
    "download_template",
    "page",
    "preview",
    "run_template",
    "save",
    "templates",
]
