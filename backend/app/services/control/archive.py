"""Approved reports (Control Center S-53, DF-17; REQ-111, AC-06).

A file prepared in Downloads can be approved: a copy is kept for good (never deleted with the
downloads past their days), with what it was (the report, its filters, its rows), the file's
SHA-256 (checked on every download), two fingerprints (``report_build``: the whole content, and
the figures alone: numbers and record ids, so a renamed member or property does not count as a
change), who approved it, when, and what it supports.

What the file covered is pinned when it is approved: a period left open ends on the day the file
was made, and a month left to its default is the month that had ended then. Run again a month
later, the report reads the same period, not a new one.

Two things keep it honest afterwards:

* the data corrections that touch the report's figures (S-51's ``data_corrections.reports``
  holds the report codes) recorded, or taking effect, after the approval, listed with it;
* "run again and compare": the same download, with the same filters, records, columns and
  builder choices, run now under the checker's rights in the export process (never on the API's
  own loop), and its fingerprints compared. A list as at a month end read from its snapshot
  (R-29) gives the same figures (AC-06); a list read live (days late, hours open, balances) says
  when they differ. The comparison needs the checker to see the same kinds of data as the
  approver (masked values would differ otherwise).

Approving needs the right to download the file (as for the file itself) and to act in one of
the areas it was downloaded from: approving is a decision, not a read. The list shows a report
only to whoever may download it (the rights and the kinds of data it was made with).
"""

from __future__ import annotations

import asyncio
import dataclasses
import datetime as dt
import re
import uuid
from typing import Any
from urllib.parse import parse_qsl, urlencode

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import write_audit
from app.core.errors import AppError
from app.models import DataCorrection, ReportRun, User
from app.services.control import export_jobs, history, quality
from app.services.control.access import PERSONAL, Staff
from app.services.control.investor_file import _iso
from app.services.control.reports import PREFIX, REPORTS

NOTE_MAX = 1000
LIST_MAX = 200
FOLDER = "approved"  # under the downloads folder; the downloads' tidy-up never enters it
BY_CODE = {r.code: r for r in REPORTS}


def _folder():
    d = export_jobs._dir() / FOLDER
    d.mkdir(parents=True, exist_ok=True)
    return d


def _rule_areas(rule: str | None) -> set[str]:
    """The areas a file was downloaded from (not those it only had to open)."""
    out: set[str] = set()
    for g in (rule or "").split(";"):
        if g and not g.startswith("view:"):
            out.update(g.split("|"))
    return out


def _code(path: str, query: str, build: dict[str, Any] | None) -> str | None:
    """The library report a download is, by its address (a built report: its dataset)."""
    if build and build.get("dataset"):
        return str(build["dataset"])
    asked = dict(parse_qsl(query))
    best: tuple[int, str] | None = None
    for r in REPORTS:
        if not r.path:
            continue
        tpath, _, tquery = r.path.partition("?")
        pattern = re.escape(PREFIX + tpath).replace(re.escape("{id}"), "[^/]+")
        if not re.fullmatch(pattern, path):
            continue
        fixed = dict(parse_qsl(tquery.replace("{id}", "x")))
        # a report fixed to one kind of the list is only that kind (an absent kind: the default)
        if "kind" in fixed and asked.get("kind", fixed["kind"]) != fixed["kind"]:
            continue
        kind = next((p for p in r.params if p.name == "kind"), None)
        if kind is not None and asked.get("kind", kind.default) not in kind.choices:
            continue
        need = set(fixed) - {"kind"}
        if need <= set(asked) and (best is None or len(need) > best[0]):
            best = (len(need), r.code)
    return best[1] if best else None


def _pinned(query: str, code: str | None, made_on: dt.date) -> str:
    """The address with what its defaults read on the day the file was made: a period left open
    ends that day (a report that counts back from its end reads the same days), a month left
    empty is the month that had ended then."""
    report = BY_CODE.get(code or "")
    kinds = {p.kind for p in report.params} if report else set()
    pairs = [
        (k, v)
        for k, v in parse_qsl(query, keep_blank_values=True)
        if v or k not in ("end", "as_of")
    ]
    keys = {k for k, _ in pairs}
    if "period" in kinds and "end" not in keys:
        pairs.append(("end", made_on.isoformat()))
    if "month" in kinds and "as_of" not in keys:
        pairs.append(("as_of", history.last_month_end(made_on).isoformat()[:7]))
    return urlencode(pairs)


def _readable(staff: Staff, run: ReportRun) -> bool:
    return (
        bool(staff.exports)
        and (not run.area or export_jobs._holds(staff, run.area))
        and set(run.sees or ()) <= set(staff.sees)
    )


def _may_read(staff: Staff, run: ReportRun) -> None:
    if not staff.exports or (run.area and not export_jobs._holds(staff, run.area)):
        raise AppError("CC_FORBIDDEN", "Your role does not download this report.", status_code=403)
    if not set(run.sees or ()) <= set(staff.sees):
        raise AppError(
            "CC_FORBIDDEN",
            "This report shows data your role does not see.",
            status_code=403,
        )


async def _run(session: AsyncSession, run_id: str) -> ReportRun:
    try:
        rid = uuid.UUID(run_id)
    except ValueError as exc:
        raise AppError("NOT_FOUND", "Report not found.", status_code=404) from exc
    run = await session.get(ReportRun, rid)
    if run is None:
        raise AppError("NOT_FOUND", "Report not found.", status_code=404)
    return run


# ------------------------------------------------------------------------------- approving
async def approve(
    session: AsyncSession, staff: Staff, job_id: str, *, note: str, ip: str | None = None
) -> dict[str, Any]:
    """Approve one of the person's prepared files: a copy is kept for good."""
    job = await export_jobs._own(session, staff, job_id)
    text = (note or "").strip()
    if not text:
        raise AppError("CC_BAD_NOTE", "Say what this report supports.", status_code=422)
    if len(text) > NOTE_MAX:
        raise AppError("CC_BAD_NOTE", "The note is too long.", status_code=422)
    if job.status != "done" or not job.file_key:
        raise AppError("CC_EXPORT_NOT_READY", "This file is not ready.", status_code=409)
    if job.expires_at is not None and job.expires_at < dt.datetime.now(dt.UTC):
        raise AppError("CC_EXPORT_NOT_READY", "This file is no longer kept.", status_code=410)
    if not job.fingerprint or not job.figures:
        raise AppError(
            "CC_EXPORT_NOT_READY",
            "This file was prepared before approvals were kept. Prepare it again to approve it.",
            status_code=409,
        )
    if not staff.exports or (job.area and not export_jobs._holds(staff, job.area)):
        raise AppError("CC_FORBIDDEN", "Your role no longer downloads this list.", status_code=403)
    if not set(job.sees or ()) <= set(staff.sees):
        raise AppError(
            "CC_FORBIDDEN",
            "This file shows data your role no longer sees. Ask for it again.",
            status_code=403,
        )
    if not any(staff.can_act(a) for a in _rule_areas(job.area)):
        raise AppError(
            "CC_FORBIDDEN",
            "Approving a report needs a role that acts in its area.",
            status_code=403,
        )
    if await session.scalar(select(ReportRun.id).where(ReportRun.job_id == job.id)):
        raise AppError("CC_CONFLICT", "This file is approved already.", status_code=409)
    source = export_jobs._dir() / job.file_key
    if not source.is_file():
        raise AppError("CC_EXPORT_NOT_READY", "This file is no longer kept.", status_code=410)
    data = await asyncio.to_thread(export_jobs._read_checked, source, job.file_sha256)
    if data is None:
        raise AppError("CC_EXPORT_DAMAGED", "This file was changed on the server.", status_code=500)
    code = _code(job.path, job.query, job.build)
    made_on = (job.started_at or job.created_at).astimezone(dt.UTC).date()
    rid = uuid.uuid4()
    key = f"{rid}.{job.file_format}"
    copy = _folder() / key
    await asyncio.to_thread(export_jobs._write, str(_folder()), key, data)
    try:
        run = ReportRun(
            id=rid,
            job_id=job.id,
            code=code,
            title=job.title or job.file_name or job.list_key,
            filters_text=job.filters_text or "",
            path=job.path,
            query=_pinned(job.query, code, made_on),
            file_format=job.file_format,
            file_name=job.file_name or key,
            file_key=f"{FOLDER}/{key}",
            file_sha256=job.file_sha256,
            file_bytes=len(data),
            rows=job.rows or 0,
            fingerprint=job.fingerprint,
            figures=job.figures,
            area=job.area,
            sees=list(job.sees or []),
            columns=list(job.columns or []),
            pick_column=job.pick_column,
            pick_values=list(job.pick_values or []),
            build=job.build,
            note=text,
            approved_by=staff.user_id,
        )
        try:
            async with session.begin_nested():  # two approvals at once: one wins, one hears 409
                session.add(run)
                await session.flush()
        except IntegrityError as exc:
            raise AppError(
                "CC_CONFLICT", "This file is approved already.", status_code=409
            ) from exc
        await write_audit(
            session,
            action="cc.report_approved",
            entity_type="report_run",
            entity_id=str(run.id),
            actor_id=staff.user_id,
            after={
                "report": run.code,
                "job": str(job.id),
                "rows": run.rows,
                "sha256": run.file_sha256,
                "fingerprint": run.fingerprint,
            },
            ip=ip,
        )
        await session.refresh(run)
    except BaseException:
        copy.unlink(missing_ok=True)  # no copy without its row
        raise
    return (await _shown(session, staff, [run]))[0]


# ------------------------------------------------------------------------------- reading
async def _shown(session: AsyncSession, staff: Staff, runs: list[ReportRun]) -> list[dict]:
    ids = {r.approved_by for r in runs if r.approved_by}
    people = (
        {u.id: u.email for u in await session.scalars(select(User).where(User.id.in_(ids)))}
        if ids
        else {}
    )
    codes = {r.code for r in runs if r.code}
    later: list[DataCorrection] = []
    if codes:
        later = list(
            await session.scalars(
                select(DataCorrection)
                .where(DataCorrection.reports.overlap(sorted(codes)))
                .order_by(DataCorrection.corrected_at)
            )
        )
    out = []
    for r in runs:
        fixes = [
            c
            for c in later
            if r.code in (c.reports or [])
            # recorded after the approval, or recorded before and taking effect after it
            and (c.corrected_at > r.approved_at or (c.fixed_at and c.fixed_at > r.approved_at))
            and c.check_key in quality.BY_KEY
            and staff.can_view(quality.BY_KEY[c.check_key].area)
        ]
        who = people.get(r.approved_by) if r.approved_by else None
        out.append(
            {
                "id": str(r.id),
                "code": r.code,
                "title": r.title,
                "filters": r.filters_text,
                "format": r.file_format,
                "file_name": r.file_name,
                "rows": r.rows,
                "sha256": r.file_sha256,
                "fingerprint": r.fingerprint,
                "approved_by": staff.show(who, PERSONAL, "email") if who else None,
                "approved_at": _iso(r.approved_at),
                "note": r.note,
                "checked_at": _iso(r.checked_at),
                "check_same": r.check_same,
                "check_exact": r.check_exact,
                "check_rows": r.check_rows,
                "corrections": [
                    {
                        "check_key": c.check_key,
                        "label": quality.BY_KEY[c.check_key].label,
                        "field": c.field,
                        "reason": c.reason,
                        "corrected_at": _iso(c.corrected_at),
                        "fixed_at": _iso(c.fixed_at),
                    }
                    for c in fixes
                ],
            }
        )
    return out


async def runs(session: AsyncSession, staff: Staff) -> dict[str, Any]:
    """The approved reports the person may download (the rights and the kinds of data each was
    made with): no title, filters or note of a report they could not open."""
    if not staff.exports:
        raise AppError(
            "CC_FORBIDDEN", "Your role does not download from the Control Center.", status_code=403
        )
    every = list(await session.scalars(select(ReportRun).order_by(ReportRun.approved_at.desc())))
    mine = [r for r in every if _readable(staff, r)][:LIST_MAX]
    return {"rows": await _shown(session, staff, mine)}


async def file(
    session: AsyncSession, staff: Staff, run_id: str, *, ip: str | None = None
) -> tuple[bytes, str, str]:
    """The approved copy, as it was approved: its hash is checked before it is given."""
    run = await _run(session, run_id)
    _may_read(staff, run)
    target = export_jobs._dir() / run.file_key
    if not target.is_file():
        raise AppError("CC_ARCHIVE_MISSING", "The approved copy is missing.", status_code=500)
    data = await asyncio.to_thread(export_jobs._read_checked, target, run.file_sha256)
    if data is None:
        raise AppError(
            "CC_EXPORT_DAMAGED", "The approved copy was changed on the server.", status_code=500
        )
    await write_audit(
        session,
        action="cc.report_archive_downloaded",
        entity_type="report_run",
        entity_id=str(run.id),
        actor_id=staff.user_id,
        after={"report": run.code, "sha256": run.file_sha256},
        ip=ip,
    )
    kind = {
        "csv": "text/csv; charset=utf-8",
        "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "pdf": "application/pdf",
    }[run.file_format]
    return data, run.file_name, kind


async def check(
    session: AsyncSession, staff: Staff, run_id: str, *, ip: str | None = None
) -> dict[str, Any]:
    """Run the approved report again, as it was asked for, and compare its figures."""
    run = await _run(session, run_id)
    _may_read(staff, run)
    if set(run.sees or ()) != set(staff.sees):
        raise AppError(
            "CC_CHECK_UNLIKE",
            "Your role sees other kinds of data than the approver's, so the figures cannot be "
            "compared.",
            status_code=409,
        )
    spec = export_jobs._Spec(
        str(run.id),
        run.path,
        run.query,
        "csv",
        "",
        tuple(run.columns or ()),
        run.pick_column or "",
        tuple(run.pick_values or ()),
        run.build,
        rerun=True,
    )
    # in the export process, as a download is prepared: a long list never holds up the API
    made = await export_jobs._in_process(spec, dataclasses.replace(staff, downloaded_from=[]))
    if made.error is not None:
        raise AppError("CC_CHECK_FAILED", made.error, status_code=422)
    now = dt.datetime.now(dt.UTC)
    run.checked_at = now
    run.check_same = made.figures == run.figures
    run.check_exact = made.fingerprint == run.fingerprint
    run.check_rows = made.rows
    await write_audit(
        session,
        action="cc.report_checked",
        entity_type="report_run",
        entity_id=str(run.id),
        actor_id=staff.user_id,
        after={
            "report": run.code,
            "same": run.check_same,
            "exact": run.check_exact,
            "rows_now": made.rows,
        },
        ip=ip,
    )
    return {
        "same": run.check_same,
        "exact": run.check_exact,
        "rows_then": run.rows,
        "rows_now": made.rows,
        "checked_at": _iso(now),
    }
