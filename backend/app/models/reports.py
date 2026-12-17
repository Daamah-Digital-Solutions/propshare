"""Control Center reports (P5). ``ExportJob`` — a download prepared in the background
(DF-19, S-49); DDL owned by alembic/0069 (+ ``build``, 0070). ``ReportTemplate`` — a report
built and saved in the report builder (S-47); DDL owned by alembic/0070. ``ReportSchedule`` — a
template run on a schedule (S-48); DDL owned by alembic/0071 (+ ``export_jobs.schedule_id``).
``DataQualityCount`` / ``DataCorrection`` — the data quality page (S-51); DDL owned by
alembic/0072. ``SnapshotRun`` — a month whose end was kept (DF-17, S-52); DDL owned by
alembic/0073 (the snapshot rows themselves are written and read in SQL by
``services/control/history.py``). ``ReportRun`` — an approved report (S-53); DDL owned by
alembic/0074."""

from __future__ import annotations

import datetime
import uuid

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    SmallInteger,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

_NOW = func.now()

EXPORT_STATUSES = ("queued", "running", "done", "failed", "expired")
EXPORT_FORMATS = ("csv", "xlsx", "pdf")


class ExportJob(Base):
    __tablename__ = "export_jobs"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    requested_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    list_key: Mapped[str] = mapped_column(Text, nullable=False)
    path: Mapped[str] = mapped_column(Text, nullable=False)
    query: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    file_format: Mapped[str] = mapped_column(Text, nullable=False, server_default="csv")
    columns: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default="{}")
    pick_column: Mapped[str | None] = mapped_column(Text)
    pick_values: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default="{}")
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="queued")
    rows: Mapped[int | None] = mapped_column(Integer)
    file_name: Mapped[str | None] = mapped_column(Text)
    file_key: Mapped[str | None] = mapped_column(Text)
    file_bytes: Mapped[int | None] = mapped_column(BigInteger)
    file_sha256: Mapped[str | None] = mapped_column(Text)
    # 0074 (S-53): the report's title, its filters as written in the file, and the fingerprint
    # of its figures, so the file can be approved and compared later
    title: Mapped[str | None] = mapped_column(Text)
    filters_text: Mapped[str | None] = mapped_column(Text)
    fingerprint: Mapped[str | None] = mapped_column(Text)
    figures: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    area: Mapped[str | None] = mapped_column(Text)
    sees: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default="{}")
    # a report built in the report builder: the choices it is prepared with (0070)
    build: Mapped[dict | None] = mapped_column(JSONB)
    # prepared by a scheduled report (0071): its recipient is told when it is ready
    schedule_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("report_schedules.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=_NOW
    )
    started_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))


class ReportTemplate(Base):
    __tablename__ = "report_templates"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    owner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    dataset: Mapped[str] = mapped_column(Text, nullable=False)
    spec: Mapped[dict] = mapped_column(JSONB, nullable=False)
    shared: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    sees: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default="{}")
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=_NOW
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=_NOW
    )


SCHEDULE_FREQUENCIES = ("daily", "weekly", "monthly")


class ReportSchedule(Base):
    __tablename__ = "report_schedules"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    template_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("report_templates.id", ondelete="CASCADE"), nullable=False
    )
    owner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    frequency: Mapped[str] = mapped_column(Text, nullable=False)
    weekday: Mapped[int | None] = mapped_column(SmallInteger)
    month_day: Mapped[int | None] = mapped_column(SmallInteger)
    hour: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    file_format: Mapped[str] = mapped_column(Text, nullable=False, server_default="xlsx")
    recipients: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    next_run_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_run_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    last_result: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=_NOW
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=_NOW
    )


class DataQualityCount(Base):
    """How many records a data quality check found on a day (S-51); DDL owned by alembic/0072."""

    __tablename__ = "data_quality_counts"

    day: Mapped[datetime.date] = mapped_column(Date, primary_key=True)
    check_key: Mapped[str] = mapped_column(Text, primary_key=True)
    count: Mapped[int] = mapped_column(Integer, nullable=False)
    counted_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_NOW
    )


class DataCorrection(Base):
    """A correction recorded against a record a data quality check flagged (S-51); DDL owned
    by alembic/0072."""

    __tablename__ = "data_corrections"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    check_key: Mapped[str] = mapped_column(Text, nullable=False)
    record_id: Mapped[str] = mapped_column(Text, nullable=False)
    field: Mapped[str] = mapped_column(Text, nullable=False)
    before: Mapped[str | None] = mapped_column(Text)
    after: Mapped[str | None] = mapped_column(Text)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    reports: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default="{}")
    corrected_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    corrected_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_NOW
    )
    fixed_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))


class SnapshotRun(Base):
    """A month whose end was kept: holdings, wallet balances and installment arrears (DF-17,
    S-52); DDL owned by alembic/0073."""

    __tablename__ = "snapshot_runs"

    as_of: Mapped[datetime.date] = mapped_column(Date, primary_key=True)
    taken_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_NOW
    )
    holdings: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    balances: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    arrears: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")


class ReportRun(Base):
    """An approved report, kept for good with its file's hash and the fingerprint of its
    figures (S-53); DDL owned by alembic/0074."""

    __tablename__ = "report_runs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("export_jobs.id", ondelete="SET NULL"), unique=True
    )
    code: Mapped[str | None] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    filters_text: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    path: Mapped[str] = mapped_column(Text, nullable=False)
    query: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    file_format: Mapped[str] = mapped_column(Text, nullable=False)
    file_name: Mapped[str] = mapped_column(Text, nullable=False)
    file_key: Mapped[str] = mapped_column(Text, nullable=False)
    file_sha256: Mapped[str] = mapped_column(Text, nullable=False)
    file_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    rows: Mapped[int] = mapped_column(Integer, nullable=False)
    fingerprint: Mapped[str] = mapped_column(Text, nullable=False)
    figures: Mapped[str] = mapped_column(Text, nullable=False)
    area: Mapped[str | None] = mapped_column(Text)
    sees: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default="{}")
    columns: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default="{}")
    pick_column: Mapped[str | None] = mapped_column(Text)
    pick_values: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default="{}")
    build: Mapped[dict | None] = mapped_column(JSONB)
    note: Mapped[str] = mapped_column(Text, nullable=False)
    approved_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    approved_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_NOW
    )
    checked_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    check_same: Mapped[bool | None] = mapped_column(Boolean)
    check_exact: Mapped[bool | None] = mapped_column(Boolean)
    check_rows: Mapped[int | None] = mapped_column(Integer)
