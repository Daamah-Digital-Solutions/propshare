"""0068 — the audit log cannot be emptied by mistake (Control Center DF-21, after 0064).

0064 refuses every UPDATE and DELETE on ``audit_log``; ``TRUNCATE`` fires neither, so one
statement could still wipe the whole trail. A statement trigger now refuses it too, unless the
transaction says, in so many words, that wiping the trail is meant:

    SET LOCAL capimax.audit_truncate = 'allowed';

Only two callers ever do: the test suite, which empties every table between tests, and the
pre-launch reset script (``scripts/reset_for_launch.sh`` without ``--keep-audit``). Anyone
who owns the table can still drop the trigger; this guards against a mistake, not the owner.
"""

from __future__ import annotations

from alembic import op

revision = "0068"
down_revision = "0067"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '15s'")
    op.execute(
        """
CREATE FUNCTION audit_log_no_truncate() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF coalesce(current_setting('capimax.audit_truncate', true), '') = 'allowed' THEN
    RETURN NULL;
  END IF;
  RAISE EXCEPTION 'audit_log is append-only: TRUNCATE refused'
    USING ERRCODE = 'insufficient_privilege';
END
$$
"""
    )
    op.execute(
        "CREATE TRIGGER audit_log_no_truncate BEFORE TRUNCATE ON audit_log "
        "FOR EACH STATEMENT EXECUTE FUNCTION audit_log_no_truncate()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS audit_log_no_truncate ON audit_log")
    op.execute("DROP FUNCTION IF EXISTS audit_log_no_truncate()")
