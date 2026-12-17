"""Downloads prepared in the background (DF-19, S-49; REQ-106, AC-20).

A list too long to download at once is asked for as a job. The job keeps the exact download
asked for: the list's own download address and its filters. When it runs, that same download
route runs, inside this process, under the asker's rights as they are then
(``access.staff_for_job``), with the row limit lifted (``export.background``). So the file is
what the person would get on screen, with the same filters, the same masking for their role,
and the same line in the audit log, marked with the job.

The file is kept on the server's disk (``settings.cc_export_dir``), named by the job, for
``settings.cc_export_keep_days`` days; only the person who asked can download it, and each
download is in the audit log (``cc.export_downloaded``). A job runs right after it is asked
for (a background task after the answer), and a scheduled call (``POST /cc/exports/run``,
cron) picks up any job left waiting, e.g. after a restart, and clears files past their days.
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import hashlib
import io
import logging
import multiprocessing
import os
import re
import uuid
import weakref
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fastapi.exceptions import RequestValidationError
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import write_audit
from app.core.config import get_settings
from app.core.db import get_engine, own_engine, session_scope
from app.core.errors import AppError
from app.models.reports import EXPORT_FORMATS, ExportJob
from app.services.control import export, report_pdf
from app.services.control.access import JOB_STAFF, Staff, staff_for_job
from app.services.control.investor_file import _iso

log = logging.getLogger(__name__)

PREFIX = "/api/v1/cc/"
OPEN_MAX = 5  # jobs one person may have waiting or running at once
STALE = dt.timedelta(minutes=30)  # a job running longer than this was cut off
LIST_MAX = 100
QUERY_MAX = 4000  # the filters of one download, as text
COLUMNS_MAX = 80
PICK_MAX = 5_000  # chosen records in one download
_DISPOSITION = re.compile(r'filename="?([^";]+)"?')


def _dir() -> Path:
    d = Path(get_settings().cc_export_dir)
    d.mkdir(parents=True, exist_ok=True)
    return d


def _route(path: str):
    """The Control Center download route for ``path`` and its path parameters, or None."""
    from fastapi.routing import APIRoute
    from starlette.routing import Match

    from app.api.routes.control import router
    from app.api.routes.control_records import router as records_router

    scope = {"type": "http", "method": "GET", "path": path}
    for route in [*router.routes, *records_router.routes]:
        if (
            isinstance(route, APIRoute)
            and route.path.startswith(PREFIX)
            and route.path.endswith(".csv")
            and "GET" in (route.methods or ())
        ):
            match, child = route.matches(scope)
            if match == Match.FULL:
                return route, child.get("path_params", {})
    return None


def _split(address: str) -> tuple[str, str]:
    parts = urlsplit(address)
    if parts.scheme or parts.netloc or not parts.path.startswith(PREFIX):
        raise AppError("CC_BAD_EXPORT", "That is not a Control Center download.", status_code=422)
    if _route(parts.path) is None:
        raise AppError("CC_BAD_EXPORT", "That is not a Control Center download.", status_code=422)
    return parts.path, parts.query


def _list_key(path: str) -> str:
    return path[len(PREFIX) :].removesuffix(".csv").removesuffix("/export")


def _row(j: ExportJob) -> dict[str, Any]:
    return {
        "id": str(j.id),
        "list": j.list_key,
        "address": j.path + (f"?{j.query}" if j.query else ""),
        "format": j.file_format,
        "columns": list(j.columns or []),
        "picked": len(j.pick_values or []),
        # a report built in the report builder: its dataset and the name it was given
        "built": (
            {"dataset": j.build.get("dataset"), "name": j.build.get("name") or None}
            if j.build
            else None
        ),
        "status": j.status,
        "rows": j.rows,
        "file_name": j.file_name,
        "file_bytes": j.file_bytes,
        "error": j.error,
        "created_at": _iso(j.created_at),
        "finished_at": _iso(j.finished_at),
        "expires_at": _iso(j.expires_at),
        "approved": None,  # filled by ``mine`` (S-53)
        "may_approve": False,  # filled by ``mine``
    }


# ----------------------------------------------------------------------------- asking


async def request(
    session: AsyncSession,
    staff: Staff,
    *,
    address: str,
    file_format: str = "csv",
    columns: list[str] | None = None,
    pick_column: str | None = None,
    pick_values: list[str] | None = None,
    build: dict[str, Any] | None = None,
    schedule_id: uuid.UUID | None = None,
    ip: str | None = None,
) -> dict[str, Any]:
    """Ask for a download to be prepared. The rights are checked when it runs (the list's own
    check), so a role without the download right gets a failed job, never a file. ``build``
    is a report builder's choices (checked by ``builder``), applied to the list's rows."""
    if file_format not in EXPORT_FORMATS:
        raise AppError("CC_BAD_EXPORT", "Pick CSV, Excel or PDF.", status_code=422)
    columns = [c.strip() for c in (columns or []) if c.strip()]
    if len(columns) > COLUMNS_MAX or any(len(c) > 120 for c in columns):
        raise AppError("CC_BAD_COLUMNS", "Too many columns were picked.", status_code=422)
    pick_column = (pick_column or "").strip()
    pick_values = list(dict.fromkeys(v.strip() for v in (pick_values or []) if v.strip()))
    if build is not None and (columns or pick_column or pick_values):
        raise AppError(
            "CC_BAD_COLUMNS",
            "A built report chooses its columns in the builder.",
            status_code=422,
        )
    if bool(pick_column) != bool(pick_values):
        raise AppError(
            "CC_BAD_COLUMNS",
            "To download chosen records, name the column and at least one value.",
            status_code=422,
        )
    if (
        len(pick_column) > 120
        or len(pick_values) > PICK_MAX
        or any(len(v) > 200 for v in pick_values)
    ):
        raise AppError("CC_BAD_COLUMNS", f"Pick at most {PICK_MAX:,} records.", status_code=422)
    if not staff.exports:
        raise AppError(
            "CC_FORBIDDEN", "Your role does not download from the Control Center.", status_code=403
        )
    path, query = _split(address)
    if len(query) > QUERY_MAX:
        raise AppError("CC_BAD_EXPORT", "These filters are too long.", status_code=422)
    # files the person asked for themselves; a scheduled report's files are not held to it
    waiting = await session.scalar(
        select(func.count())
        .select_from(ExportJob)
        .where(
            ExportJob.requested_by == staff.user_id,
            ExportJob.status.in_(("queued", "running")),
            ExportJob.schedule_id.is_(None),
        )
    )
    if schedule_id is None and (waiting or 0) >= OPEN_MAX:
        raise AppError(
            "CC_EXPORTS_BUSY",
            f"You already have {OPEN_MAX} files being prepared. Wait for one to finish.",
            status_code=429,
        )
    job = ExportJob(
        id=uuid.uuid4(),
        requested_by=staff.user_id,
        list_key=_list_key(path),
        path=path,
        query=query,
        file_format=file_format,
        columns=columns,
        pick_column=pick_column or None,
        pick_values=pick_values,
        build=build,
        schedule_id=schedule_id,
        status="queued",
    )
    session.add(job)
    await session.flush()
    await write_audit(
        session,
        action="cc.export_requested",
        entity_type="export_job",
        entity_id=str(job.id),
        actor_id=staff.user_id,
        after={
            "list": job.list_key,
            "query": job.query,
            "format": file_format,
            **({"columns": columns} if columns else {}),
            **(
                {"chosen": {"column": pick_column, "values": len(pick_values)}}
                if pick_column
                else {}
            ),
            **({"build": build} if build is not None else {}),
            **({"schedule": str(schedule_id)} if schedule_id is not None else {}),
        },
        ip=ip,
    )
    return _row(job)


def _rule(allowed_by: list[str]) -> str | None:
    """What a file was allowed by, kept with it: groups joined by ";", each either areas it was
    downloaded from ("a|b": any of them) or "view:<area>" (an area it had to open). Opening an
    area it is downloaded from goes without saying."""
    groups: list[str] = []
    for g in allowed_by:
        if g not in groups:
            groups.append(g)
    plain = {g for g in groups if not g.startswith("view:")}
    kept = [g for g in groups if not (g.startswith("view:") and g[5:] in plain)]
    return ";".join(kept) or None


def _holds(staff: Staff, rule: str) -> bool:
    """Every group of the rule still holds for the person."""
    for g in rule.split(";"):
        if g.startswith("view:"):
            if not staff.can_view(g[5:]):
                return False
        elif not any(staff.can_export(a) for a in g.split("|")):
            return False
    return True


async def _own(session: AsyncSession, staff: Staff, job_id: str) -> ExportJob:
    try:
        jid = uuid.UUID(job_id)
    except ValueError as exc:
        raise AppError("NOT_FOUND", "File not found.", status_code=404) from exc
    job = await session.get(ExportJob, jid)
    if job is None or job.requested_by != staff.user_id:
        raise AppError("NOT_FOUND", "File not found.", status_code=404)
    return job


async def again(
    session: AsyncSession,
    staff: Staff,
    job_id: str,
    *,
    file_format: str,
    ip: str | None = None,
) -> dict[str, Any]:
    """The same download asked for again (the same filters, records and columns), in
    ``file_format``: a failed or expired file prepared again, or a CSV also as Excel."""
    old = await _own(session, staff, job_id)
    return await request(
        session,
        staff,
        address=old.path + (f"?{old.query}" if old.query else ""),
        file_format=file_format,
        columns=list(old.columns or []),
        pick_column=old.pick_column,
        pick_values=list(old.pick_values or []),
        build=old.build,
        ip=ip,
    )


async def mine(session: AsyncSession, staff: Staff) -> dict[str, Any]:
    if not staff.exports:
        raise AppError(
            "CC_FORBIDDEN", "Your role does not download from the Control Center.", status_code=403
        )
    jobs = list(
        await session.scalars(
            select(ExportJob)
            .where(ExportJob.requested_by == staff.user_id)
            .order_by(ExportJob.created_at.desc())
            .limit(LIST_MAX)
        )
    )
    rows = [_row(j) for j in jobs]
    if jobs:  # the approved copy of each file, when it was approved (S-53)
        from app.models import ReportRun

        approved = dict(
            (
                await session.execute(
                    select(ReportRun.job_id, ReportRun.id).where(
                        ReportRun.job_id.in_([j.id for j in jobs])
                    )
                )
            ).all()
        )
        from app.services.control.archive import _rule_areas

        for j, row in zip(jobs, rows, strict=True):
            row["approved"] = str(approved[j.id]) if j.id in approved else None
            # approving is a decision: the right to act in an area the file came from
            row["may_approve"] = any(staff.can_act(a) for a in _rule_areas(j.area))
    return {"keep_days": get_settings().cc_export_keep_days, "rows": rows}


def _read_checked(target: Path, sha256: str | None) -> bytes | None:
    data = target.read_bytes()
    return data if hashlib.sha256(data).hexdigest() == sha256 else None


async def file(
    session: AsyncSession, staff: Staff, job_id: str, *, ip: str | None = None
) -> tuple[bytes, str, str]:
    """The prepared file, for the person who asked for it only, and only while they still have
    the rights it was made with (the download right for its list, and every kind of data it
    shows unmasked)."""
    job = await _own(session, staff, job_id)
    if not staff.exports or (job.area and not _holds(staff, job.area)):
        raise AppError(
            "CC_FORBIDDEN",
            "Your role no longer downloads this list.",
            status_code=403,
        )
    if not set(job.sees or ()) <= set(staff.sees):
        raise AppError(
            "CC_FORBIDDEN",
            "This file shows data your role no longer sees. Ask for it again.",
            status_code=403,
        )
    if job.status != "done" or not job.file_key:
        raise AppError("CC_EXPORT_NOT_READY", "This file is not ready.", status_code=409)
    if job.expires_at is not None and job.expires_at < dt.datetime.now(dt.UTC):
        raise AppError("CC_EXPORT_NOT_READY", "This file is no longer kept.", status_code=410)
    target = _dir() / job.file_key
    if not target.is_file():
        raise AppError("CC_EXPORT_NOT_READY", "This file is no longer kept.", status_code=410)
    data = await asyncio.to_thread(_read_checked, target, job.file_sha256)
    if data is None:
        raise AppError("CC_EXPORT_DAMAGED", "This file was changed on the server.", status_code=500)
    await write_audit(
        session,
        action="cc.export_downloaded",
        entity_type="export_job",
        entity_id=str(job.id),
        actor_id=staff.user_id,
        after={"list": job.list_key, "rows": job.rows, "sha256": job.file_sha256},
        ip=ip,
    )
    kind = {
        "csv": "text/csv; charset=utf-8",
        "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "pdf": "application/pdf",
    }[job.file_format]
    return data, job.file_name or f"{job.id}.{job.file_format}", kind


# ----------------------------------------------------------------------------- running


def _xl(value: Any) -> Any:
    """A cell Excel accepts: no formula, no control characters (openpyxl refuses them)."""
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

    value = export.cell(value)
    return ILLEGAL_CHARACTERS_RE.sub("", value) if isinstance(value, str) else value


def _xlsx(cap: export.Captured, staff: Staff) -> bytes:
    """The same file as the CSV, as an Excel workbook: the header block, then the rows."""
    from openpyxl import Workbook

    wb = Workbook(write_only=True)
    ws = wb.create_sheet(title="Export")
    at = cap.extracted_at or dt.datetime.now(dt.UTC)
    for line in export.head_block(
        cap.title, cap.filters_text, at, cap.extracted_by or staff.email, len(cap.rows), cap.header
    ):
        ws.append([_xl(v) for v in line])
    ws.append([])
    ws.append([_xl(h) for h in cap.header])
    for row in cap.rows:
        ws.append([_xl(v) for v in row])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


async def _run_route(job: _Spec, staff: Staff, ip: str | None = None) -> tuple[int, bytes, str]:
    """Run the list's download route for ``staff``; (status, body, file name). An
    ``AppError`` the list raises (a refusal, a bad filter) comes out as it is. ``ip``: the
    address of the person, when it runs while they wait (the builder's preview)."""
    found = _route(job.path)
    if found is None:
        raise AppError("CC_BAD_EXPORT", "This list can no longer be downloaded.", status_code=422)
    route, params = found
    from app.main import app

    scope: dict[str, Any] = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "server": ("internal", 0),
        "client": (ip, 0) if ip else None,
        "root_path": "",
        "path": job.path,
        "raw_path": job.path.encode(),
        "query_string": job.query.encode(),
        "headers": [],
        "app": app,
        "path_params": params,
        JOB_STAFF: staff,
    }
    sent: dict[str, Any] = {"status": 500, "headers": [], "body": b""}

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        if message["type"] == "http.response.start":
            sent["status"], sent["headers"] = message["status"], message.get("headers", [])
        elif message["type"] == "http.response.body":
            sent["body"] += message.get("body", b"")

    # what FastAPI's own exit-stack middleware gives every request
    async with contextlib.AsyncExitStack() as stack:
        scope["fastapi_middleware_astack"] = stack
        await route.app(scope, receive, send)
    name = ""
    for k, v in sent["headers"]:
        if k.decode().lower() == "content-disposition":
            m = _DISPOSITION.search(v.decode())
            name = m.group(1) if m else ""
    return sent["status"], sent["body"], name


@dataclass(frozen=True)
class _Spec:
    """What the export process needs of a job (no database object crosses over)."""

    id: str
    path: str
    query: str
    file_format: str
    folder: str  # where the file is written
    columns: tuple[str, ...] = ()
    pick_column: str = ""
    pick_values: tuple[str, ...] = ()
    build: dict[str, Any] | None = None  # the report builder's choices
    rerun: bool = False  # an approved report run again (S-53): its fingerprints, no file


@dataclass(frozen=True)
class _Made:
    """What the export process sends back: where the file is, or why there is none. Plain
    values only (the file stays on disk, the reason is text)."""

    key: str = ""
    name: str = ""
    rows: int = 0
    size: int = 0
    sha256: str = ""
    area: str | None = None
    sees: tuple[str, ...] = ()
    title: str = ""
    filters_text: str = ""
    fingerprint: str = ""
    figures: str = ""
    error: str | None = None
    audit: dict[str, Any] | None = None  # a refusal's audit row, written by the server


def _write(folder: str, key: str, body: bytes) -> None:
    """Write the file under a temporary name, readable by the server's user only, then put it
    in place: a file is never seen half written."""
    final = Path(folder) / key
    part = final.with_name(final.name + ".part")
    with open(part, "wb") as fh:
        fh.write(body)
    os.chmod(part, 0o600)
    os.replace(part, final)


def _prepare(db_url: str, spec: _Spec, staff: Staff) -> _Made:
    """In the export process: run the list's download, build the file and write it. Its own
    process, event loop and database engine, so a long list (AC-20: 100,000 rows) never holds
    up the answers the API gives meanwhile."""

    async def go() -> _Made:
        async with own_engine(db_url):
            with export.background(
                spec.id,
                spec.columns,
                spec.pick_column,
                spec.pick_values,
                build=spec.build,
                rerun=spec.rerun,
            ) as cap:
                status, body, name = await _run_route(spec, staff)
        if status != 200:
            return _Made(error=f"The download answered {status}.")
        if spec.rerun:
            return _Made(rows=len(cap.rows), fingerprint=cap.fingerprint, figures=cap.figures)
        if spec.file_format == "xlsx":
            body = _xlsx(cap, staff)
        elif spec.file_format == "pdf":
            at = cap.extracted_at or dt.datetime.now(dt.UTC)
            body = report_pdf.render(
                cap.title,
                cap.filters_text,
                at,
                cap.extracted_by or staff.email,
                cap.header,
                cap.rows,
            )
        if spec.file_format != "csv":
            name = (name.rsplit(".", 1)[0] if name else spec.id) + f".{spec.file_format}"
        # a name of its own for each attempt: a job run again after a restart never shares a
        # file with a run that was still finishing
        key = f"{spec.id}-{uuid.uuid4().hex[:8]}.{spec.file_format}"
        _write(spec.folder, key, body)
        return _Made(
            key=key,
            name=name or key,
            rows=len(cap.rows),
            size=len(body),
            sha256=hashlib.sha256(body).hexdigest(),
            area=_rule(staff.downloaded_from),
            sees=tuple(sorted(staff.sees)),
            title=cap.title,
            filters_text=cap.filters_text,
            fingerprint=cap.fingerprint,
            figures=cap.figures,
        )

    try:
        return asyncio.run(go())
    except AppError as exc:
        return _Made(error=exc.message[:500], audit=exc.audit)
    except RequestValidationError:
        return _Made(error="The filters of this download are not valid.")
    except Exception:
        log.exception("export job %s failed", spec.id)
        return _Made(error="The file could not be prepared.")


_POOL: ProcessPoolExecutor | None = None


def _pool() -> ProcessPoolExecutor:
    """The export process of this server worker: a fresh one for each file (so the memory a
    long list took is given back), one file at a time."""
    global _POOL
    if _POOL is None:
        _POOL = ProcessPoolExecutor(
            max_workers=1,
            mp_context=multiprocessing.get_context("spawn"),
            max_tasks_per_child=1,
        )
    return _POOL


async def _in_process(spec: _Spec, staff: Staff) -> _Made:
    global _POOL
    db_url = get_engine().url.render_as_string(hide_password=False)
    try:
        return await asyncio.get_running_loop().run_in_executor(
            _pool(), _prepare, db_url, spec, staff
        )
    except BrokenProcessPool:
        log.exception("export process stopped while preparing %s", spec.id)
        broken, _POOL = _POOL, None  # the next job starts a new one
        if broken is not None:
            broken.shutdown(wait=False, cancel_futures=True)
        return _Made(error="The file could not be prepared.")


async def _finish(job_id: uuid.UUID, **values: Any) -> bool:
    """Close a running job; False when it was no longer running (closed by ``_tidy``)."""
    async with session_scope() as session:
        done = await session.execute(
            update(ExportJob)
            .where(ExportJob.id == job_id, ExportJob.status == "running")
            .values(finished_at=func.now(), **values)
        )
        return bool(done.rowcount)


async def _keep_refusal(job_id: uuid.UUID, row: dict[str, Any]) -> None:
    """The audit row of a download the list refused, as the server writes it for a refusal
    on screen, marked with the job."""
    row = {**row, "after": {**(row.get("after") or {}), "background_job": str(job_id)}}
    try:
        async with session_scope() as session:
            await write_audit(session, **row)
    except Exception:  # noqa: BLE001 - logged; the job still says why it failed
        log.exception("could not keep the audit row of refused export %s", job_id)


async def _run_one(job: ExportJob) -> None:
    try:
        await _prepare_one(job)
    finally:
        if job.schedule_id is not None:  # a scheduled report: its recipient is told
            from app.services.control import schedules

            try:
                await schedules.tell(job.id)
            except Exception:  # noqa: BLE001 - logged; the file is there all the same
                log.exception("could not tell the recipient of scheduled file %s", job.id)


async def _prepare_one(job: ExportJob) -> None:
    try:
        async with session_scope() as session:
            staff = await staff_for_job(session, job.requested_by)
        spec = _Spec(
            str(job.id),
            job.path,
            job.query,
            job.file_format,
            str(_dir()),
            tuple(job.columns or ()),
            job.pick_column or "",
            tuple(job.pick_values or ()),
            job.build,
        )
        made = await _in_process(spec, staff)
        if made.error is not None:
            if made.audit is not None:
                await _keep_refusal(job.id, made.audit)
            await _finish(job.id, status="failed", error=made.error)
            return
        keep = dt.timedelta(days=get_settings().cc_export_keep_days)
        kept = await _finish(
            job.id,
            status="done",
            rows=made.rows,
            file_name=made.name,
            file_key=made.key,
            file_bytes=made.size,
            file_sha256=made.sha256,
            area=made.area,
            sees=list(made.sees),
            title=made.title or None,
            filters_text=made.filters_text or None,
            fingerprint=made.fingerprint or None,
            figures=made.figures or None,
            expires_at=dt.datetime.now(dt.UTC) + keep,
            error=None,
        )
        if not kept:  # closed meanwhile: the file belongs to no job
            (_dir() / made.key).unlink(missing_ok=True)
    except asyncio.CancelledError:
        # the server is stopping: the job waits for the next run instead of staying "running"
        with contextlib.suppress(Exception):
            await asyncio.shield(_requeue(job.id))
        raise
    except AppError as exc:
        await _finish(job.id, status="failed", error=exc.message[:500])
    except Exception:
        log.exception("export job %s failed", job.id)
        await _finish(job.id, status="failed", error="The file could not be prepared.")


async def _requeue(job_id: uuid.UUID) -> None:
    async with session_scope() as session:
        await session.execute(
            update(ExportJob)
            .where(ExportJob.id == job_id, ExportJob.status == "running")
            .values(status="queued", started_at=None)
        )


async def _claim() -> ExportJob | None:
    async with session_scope() as session:
        job_id = await session.scalar(
            select(ExportJob.id)
            .where(ExportJob.status == "queued")
            .order_by(ExportJob.created_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if job_id is None:
            return None
        await session.execute(
            update(ExportJob)
            .where(ExportJob.id == job_id)
            .values(status="running", started_at=func.now())
        )
        return await session.get(ExportJob, job_id)


async def _tidy() -> int:
    """Files past their days are deleted, a job cut off while running is marked failed, and
    a file on disk that no kept job points to (its job closed or its owner deleted) goes."""
    now = dt.datetime.now(dt.UTC)
    async with session_scope() as session:
        cut = await session.execute(
            update(ExportJob)
            .where(ExportJob.status == "running", ExportJob.started_at < now - STALE)
            .values(
                status="failed",
                finished_at=func.now(),
                error="Preparing the file was cut off. Ask for it again.",
            )
            .returning(ExportJob.id, ExportJob.schedule_id)
        )
        told = [jid for jid, sid in cut.all() if sid is not None]
        old = list(
            await session.scalars(
                select(ExportJob).where(ExportJob.status == "done", ExportJob.expires_at < now)
            )
        )
        for j in old:
            if j.file_key:
                (_dir() / j.file_key).unlink(missing_ok=True)
            j.status, j.file_key = "expired", None
        kept = set(
            await session.scalars(
                select(ExportJob.file_key).where(
                    ExportJob.status == "done", ExportJob.file_key.is_not(None)
                )
            )
        )
    if told:  # a scheduled file cut off: its recipient is told, as when it fails
        from app.services.control import schedules

        for jid in told:
            try:
                await schedules.tell(jid)
            except Exception:  # noqa: BLE001 - logged; the job says why all the same
                log.exception("could not tell the recipient of scheduled file %s", jid)
    cutoff = (now - STALE).timestamp()
    for f in _dir().iterdir():
        if f.is_file() and f.name not in kept and f.stat().st_mtime < cutoff:
            f.unlink(missing_ok=True)
    return len(old)


_LOCKS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = (
    weakref.WeakKeyDictionary()
)


def _lock() -> asyncio.Lock:
    """One job at a time in this server worker: a job is taken only when the export process
    can start on it, so a waiting job is never marked as running."""
    loop = asyncio.get_running_loop()
    lock = _LOCKS.get(loop)
    if lock is None:
        lock = _LOCKS[loop] = asyncio.Lock()
    return lock


async def run_due(*, max_jobs: int = 10) -> dict[str, int]:
    """Prepare the waiting jobs (oldest first) and clear old files. Safe to call at the same
    time from several places and server workers: a job is taken by one caller only."""
    expired = await _tidy()
    done = 0
    while done < max_jobs:
        async with _lock():
            job = await _claim()
            if job is None:
                break
            await _run_one(job)
        done += 1
    return {"ran": done, "expired": expired}


__all__ = ["file", "mine", "request", "run_due"]
