"""0074 — approved reports (Control Center S-53, DF-17; REQ-111, AC-06).

* ``export_jobs`` keeps, for each file it prepares, the report's title, its filters as written in
  the file, and the fingerprints of its content and of its figures (``report_build``: the
  header and the rows, in any order), so a file can be approved and compared later. NULL on
  files prepared before this release (prepare them again to approve them).
* ``report_runs``: an approved report. Its file is copied to the ``approved`` folder under the
  downloads folder and kept for good; the row holds what the file was (report, address,
  filters, records and columns chosen, builder choices: a period or month left to its default
  is pinned to the one the file covered), its SHA-256, two fingerprints (the whole content, and
  the numbers and record ids alone: a renamed member leaves that one unchanged), the rights
  it was made with, who approved it, when and what it supports, and the last "run again and
  compare". The data corrections that touch it are read from ``data_corrections.reports``.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID

from alembic import op

revision = "0074"
down_revision = "0073"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '15s'")
    op.add_column("export_jobs", sa.Column("title", sa.Text()))
    op.add_column("export_jobs", sa.Column("filters_text", sa.Text()))
    op.add_column("export_jobs", sa.Column("fingerprint", sa.Text()))
    op.add_column("export_jobs", sa.Column("figures", sa.Text()))
    op.create_table(
        "report_runs",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "job_id",
            UUID(as_uuid=True),
            sa.ForeignKey("export_jobs.id", ondelete="SET NULL"),
            unique=True,
        ),
        sa.Column("code", sa.Text()),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("filters_text", sa.Text(), nullable=False, server_default=""),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("query", sa.Text(), nullable=False, server_default=""),
        sa.Column("file_format", sa.Text(), nullable=False),
        sa.Column("file_name", sa.Text(), nullable=False),
        sa.Column("file_key", sa.Text(), nullable=False),
        sa.Column("file_sha256", sa.Text(), nullable=False),
        sa.Column("file_bytes", sa.BigInteger(), nullable=False),
        sa.Column("rows", sa.Integer(), nullable=False),
        sa.Column("fingerprint", sa.Text(), nullable=False),
        sa.Column("figures", sa.Text(), nullable=False),
        sa.Column("area", sa.Text()),
        sa.Column("sees", ARRAY(sa.Text()), nullable=False, server_default="{}"),
        sa.Column("columns", ARRAY(sa.Text()), nullable=False, server_default="{}"),
        sa.Column("pick_column", sa.Text()),
        sa.Column("pick_values", ARRAY(sa.Text()), nullable=False, server_default="{}"),
        sa.Column("build", JSONB()),
        sa.Column("note", sa.Text(), nullable=False),
        sa.Column(
            "approved_by", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL")
        ),
        sa.Column(
            "approved_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("checked_at", sa.DateTime(timezone=True)),
        sa.Column("check_same", sa.Boolean()),
        sa.Column("check_exact", sa.Boolean()),
        sa.Column("check_rows", sa.Integer()),
        sa.CheckConstraint("length(note) between 1 and 1000", name="report_runs_note"),
    )
    op.create_index("report_runs_code_idx", "report_runs", ["code", "approved_at"])


def downgrade() -> None:
    op.drop_index("report_runs_code_idx", table_name="report_runs")
    op.drop_table("report_runs")
    op.drop_column("export_jobs", "figures")
    op.drop_column("export_jobs", "fingerprint")
    op.drop_column("export_jobs", "filters_text")
    op.drop_column("export_jobs", "title")
