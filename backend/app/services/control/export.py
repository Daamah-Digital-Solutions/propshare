"""Control Center downloads: one shape for every list, and every download in the audit log.

A file starts with what it is (REQ-105): the platform, the list, its filters in words, when and
by whom it was taken, how many rows and the currency of its amounts; then the rows, as the
person sees them on screen (masked for their role by the caller). No cell can run as a
spreadsheet formula. UTF-8 with a BOM, so Excel reads Arabic names. The download itself is
written to the audit log (``cc.export``).

A list longer than ``EXPORT_MAX`` rows is not refused but prepared in the background
(``export_jobs``): the same download runs there inside ``background()``, which lifts the limit
to ``BACKGROUND_MAX`` and keeps the header and rows so the file can also be written as Excel.

A report built in the report builder (S-47) is the same download with the builder's choices
applied to its rows (``report_build``) before the file is written; its preview runs it the
same way, under the on-screen limit, and is in the audit log as a preview.
"""

from __future__ import annotations

import contextlib
import csv
import datetime as dt
import io
from collections.abc import Iterable, Iterator, Sequence
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import write_audit
from app.core.errors import AppError
from app.services.control import report_build
from app.services.control.access import Staff

PLATFORM = "Capimax PropShare"
EXPORT_MAX = 50_000
CURRENCY = "USD"  # every amount on the platform (client decision Q-06)
# a list whose rows carry their own currency (a listing's sales are in the listing's currency)
PER_ROW = "As in the Currency column"
BACKGROUND_MAX = 250_000


@dataclass
class Captured:
    """What a download wrote, for a job that writes it again as Excel."""

    job_id: str
    columns: tuple[str, ...] = ()  # only these columns, in the list's order (REQ-103)
    pick_column: str = ""  # with pick_values: only the rows whose value in this column is one
    pick_values: tuple[str, ...] = ()  # of these (the chosen records, REQ-103)
    title: str = ""
    filters_text: str = ""
    header: list[str] = field(default_factory=list)
    rows: list[Sequence[Any]] = field(default_factory=list)
    extracted_at: dt.datetime | None = None
    extracted_by: str | None = None  # in place of the person's email (R-26: no email)
    build: dict[str, Any] | None = None  # the report builder's choices (S-47)
    preview: bool = False  # the builder's preview: shown on screen, not a file
    limit: int = 0  # at most this many rows of the list (the preview's limit)
    source_rows: int = 0  # the list's rows before the builder's choices
    fingerprint: str = ""
    figures: str = ""  # the fingerprint of the numbers and record ids alone
    rerun: bool = False  # an approved report run again to compare it (S-53): not a download


_JOB: ContextVar[Captured | None] = ContextVar("cc_export_job", default=None)


@contextlib.contextmanager
def background(
    job_id: str,
    columns: Sequence[str] = (),
    pick_column: str = "",
    pick_values: Sequence[str] = (),
    *,
    build: dict[str, Any] | None = None,
    preview: bool = False,
    limit: int = 0,
    rerun: bool = False,
) -> Iterator[Captured]:
    """Run a download as the job ``job_id``: no ``EXPORT_MAX`` limit, the rows kept, only
    ``columns`` when some are named, and only the rows picked when some are. With ``build``,
    the report builder's choices are applied to the rows; ``preview`` runs it for the screen,
    with at most ``limit`` rows of the list."""
    cap = Captured(
        job_id=job_id,
        columns=tuple(columns),
        pick_column=pick_column,
        pick_values=tuple(pick_values),
        build=build,
        preview=preview,
        limit=limit,
        rerun=rerun,
    )
    token = _JOB.set(cap)
    try:
        yield cap
    finally:
        _JOB.reset(token)


BOM = chr(0xFEFF)  # Excel then reads the file as UTF-8


def cell(value: Any) -> Any:
    """A CSV cell that a spreadsheet cannot run as a formula."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def head_block(
    title: str,
    filters_text: str,
    at: dt.datetime,
    email: str,
    rows: int,
    header: Sequence[str] = (),
) -> list[list[Any]]:
    """The lines every file starts with, the same in CSV, Excel and PDF; a list with a Currency
    column says its amounts are in it."""
    return [
        [PLATFORM, title],
        ["Filters", cell(filters_text)],
        ["Extracted (UTC)", at.strftime("%Y-%m-%d %H:%M:%S")],
        ["Extracted by", cell(email)],
        ["Rows", rows],
        ["Currency", PER_ROW if "Currency" in header else CURRENCY],
    ]


def _no_column(header: Sequence[str], names: Sequence[str]) -> None:
    unknown = [c for c in names if c not in header]
    if unknown:
        raise AppError(
            "CC_BAD_COLUMNS",
            "This list has no column named: " + ", ".join(unknown),
            status_code=422,
        )


def _choose(
    job: Captured, header: list[str], rows: list[Sequence[Any]]
) -> tuple[list[str], list[Sequence[Any]], list[str]]:
    """The chosen records, then the chosen columns in the list's own order (REQ-103), and the
    words that say so in the file's header. A column the list does not have is refused."""
    notes: list[str] = []
    if job.pick_column:
        _no_column(header, [job.pick_column])
        at = header.index(job.pick_column)
        wanted = {v.strip() for v in job.pick_values}
        # the value as the person sees it (masked for their role), not as written in the file
        # (where a leading - + = @ is quoted so no spreadsheet runs it)
        rows = [r for r in rows if ("" if r[at] is None else str(r[at])).strip() in wanted]
        notes.append(f"chosen records: {job.pick_column} is one of {len(wanted)} values")
    if job.columns:
        _no_column(header, job.columns)
        keep = [i for i, h in enumerate(header) if h in job.columns]
        notes.append(f"columns: {', '.join(header[i] for i in keep)}")
        header, rows = [header[i] for i in keep], [[r[i] for i in keep] for r in rows]
    return header, rows, notes


def check_size(count: int) -> None:
    job = _JOB.get()
    if job is not None and job.limit and count > job.limit:
        raise AppError(
            "CC_PREVIEW_TOO_LARGE",
            f"This list has more than {job.limit:,} rows, too many to preview. Narrow it with "
            "the period and filters, or download the report: it is prepared in the background.",
            status_code=422,
            details={"rows": count, "limit": job.limit},
        )
    if job is not None:
        if count > BACKGROUND_MAX:
            raise AppError(
                "CC_EXPORT_TOO_LARGE",
                f"This list has more than {BACKGROUND_MAX:,} rows. Narrow it with the filters.",
                status_code=422,
            )
        return
    if count > EXPORT_MAX:
        raise AppError(
            "CC_EXPORT_TOO_LARGE",
            f"This list has more than {EXPORT_MAX:,} rows: it is prepared in the background.",
            status_code=422,
            details={"rows": count, "limit": EXPORT_MAX},
        )


async def csv_download(
    session: AsyncSession,
    staff: Staff,
    *,
    list_key: str,
    title: str,
    entity_type: str,
    entity_id: str | None = None,
    filters_text: str,
    header: Sequence[str],
    rows: Iterable[Sequence[Any]],
    ip: str | None = None,
    file_stem: str | None = None,
    action: str = "cc.export",
    after: dict[str, Any] | None = None,
    extracted_by: str | None = None,
) -> tuple[bytes, str]:
    """The file and its name; the download is logged in the same transaction."""
    rows = list(rows)
    header = list(header)
    now = dt.datetime.now(dt.UTC)
    job = _JOB.get()
    if job is not None:
        if job.limit:
            check_size(len(rows))  # a list that does not count first is held to it too
        job.source_rows = len(rows)
    if job is not None and job.build is not None:
        header, built, notes = report_build.apply(job.build, header, rows)
        rows = list[Sequence[Any]](built)
        job.fingerprint = report_build.fingerprint(header, rows)
        notes.append(f"result fingerprint: {job.fingerprint[:16]}")
        filters_text = "; ".join([filters_text, *notes] if filters_text else notes)
        if job.build.get("name"):
            title = f"{title}: {job.build['name']}"
        after = {**(after or {}), "built": job.build.get("dataset"), "rows_before": job.source_rows}
        if job.preview:
            action = "cc.report_previewed"
    elif job is not None and (job.columns or job.pick_column):
        header, rows, notes = _choose(job, header, rows)
        filters_text = "; ".join([filters_text, *notes] if filters_text else notes)
    if job is not None and not job.fingerprint:  # any file can be approved and compared (S-53)
        job.fingerprint = report_build.fingerprint(header, rows)
    if job is not None:
        job.figures = report_build.figures(header, rows)
        if job.rerun:
            action = "cc.report_rerun"
    if job is not None:
        job.title, job.filters_text, job.extracted_at = title, filters_text, now
        job.extracted_by = extracted_by
        job.header, job.rows = header, rows
    buf = io.StringIO()
    w = csv.writer(buf)
    by = extracted_by or staff.email
    for line in head_block(title, filters_text, now, by, len(rows), header):
        w.writerow(line)
    w.writerow([])
    w.writerow(list(header))
    for row in rows:
        w.writerow([cell(v) for v in row])
    await write_audit(
        session,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        actor_id=staff.user_id,
        after={
            "list": list_key,
            "filters": filters_text,
            "rows": len(rows),
            **(
                {"background_job": job.job_id}
                if job is not None and not job.preview and not job.rerun
                else {}
            ),
            **({"rerun_of": job.job_id} if job is not None and job.rerun else {}),
            **(after or {}),
        },
        ip=ip,
    )
    stem = file_stem or list_key.replace("_", "-")
    name = f"{stem}-{now.strftime('%Y%m%d-%H%M%S')}.csv"
    return (BOM + buf.getvalue()).encode("utf-8"), name
