"""0069 — downloads prepared in the background (Control Center DF-19, S-49; AC-20).

A Control Center list too long to download at once (``export.EXPORT_MAX`` rows) is asked for
as a job: the exact download the person asked for (the list's own download address with its
filters) is kept, prepared later under that person's rights at that time, and the file is
kept on the server's disk for ``cc_export_keep_days`` days. Only the person who asked can
download it; every request and download is in the audit log.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY, UUID

from alembic import op

revision = "0069"
down_revision = "0068"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '15s'")
    op.create_table(
        "export_jobs",
        sa.Column(
            "id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column(
            "requested_by",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("list_key", sa.Text(), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),  # the list's download address
        sa.Column("query", sa.Text(), nullable=False, server_default=""),  # its filters
        sa.Column("file_format", sa.Text(), nullable=False, server_default="csv"),
        # only these columns of the list, when some are named (REQ-103)
        sa.Column("columns", ARRAY(sa.Text()), nullable=False, server_default="{}"),
        # only the records whose value in this column is one of these (REQ-103)
        sa.Column("pick_column", sa.Text(), nullable=True),
        sa.Column("pick_values", ARRAY(sa.Text()), nullable=False, server_default="{}"),
        sa.Column("status", sa.Text(), nullable=False, server_default="queued"),
        sa.Column("rows", sa.Integer()),
        sa.Column("file_name", sa.Text()),
        sa.Column("file_key", sa.Text()),  # the file's name on the server's disk
        sa.Column("file_bytes", sa.BigInteger()),
        sa.Column("file_sha256", sa.Text()),
        # the area the list belongs to and the kinds of data shown unmasked when it was made:
        # the file is handed over only while the person still has both
        sa.Column("area", sa.Text()),
        sa.Column("sees", ARRAY(sa.Text()), nullable=False, server_default="{}"),
        sa.Column("error", sa.Text()),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'done', 'failed', 'expired')",
            name="export_jobs_status_check",
        ),
        sa.CheckConstraint(
            "file_format IN ('csv', 'xlsx', 'pdf')", name="export_jobs_format_check"
        ),
    )
    op.create_index("export_jobs_requested_by_idx", "export_jobs", ["requested_by", "created_at"])
    op.create_index(
        "export_jobs_queued_idx",
        "export_jobs",
        ["created_at"],
        postgresql_where=sa.text("status IN ('queued', 'running')"),
    )


def downgrade() -> None:
    op.drop_table("export_jobs")
