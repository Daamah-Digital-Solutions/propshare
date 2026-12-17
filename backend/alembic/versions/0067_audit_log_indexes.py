"""0067 — indexes for the Control Center's audit log (S-55) and search box (S-09).

* The log is listed newest first and filtered by who and by action: an index for each, so a
  page stays fast as the log grows (until now only (entity_type, entity_id) and created_at).
* The search box matches references from their start (WD-, TR-, PSC-, CPX-, a gateway id, a
  verification code, a member's transfer reference): ``text_pattern_ops`` lets an index serve a
  prefix whatever the database collation. Names and emails are matched anywhere in them, for
  the roles that see personal data only; that stays a scan of ``users``, small for years.

* The investor list (S-10) runs newest account first and looks up each one's purchases.

Indexes only; nothing written.
"""

from __future__ import annotations

from alembic import op

revision = "0067"
down_revision = "0066"
branch_labels = None
depends_on = None


# index, table, column or expression matched from its start by the search box
PREFIX = (
    ("ix_withdrawals_reference_prefix", "withdrawals", "reference"),
    ("ix_transfers_reference_prefix", "transfers", "reference"),
    ("ix_certificates_number_prefix", "investment_certificates", "number"),
    ("ix_certificates_code_prefix", "investment_certificates", "verification_code"),
    ("ix_support_tickets_no_prefix", "support_tickets", "ticket_no"),
    ("ix_payments_provider_id_prefix", "payments", "provider_payment_id"),
    ("ix_payments_member_reference", "payments", "(raw_payload ->> 'reference')"),
)


# index, table, columns: the investor list (S-10)
PLAIN = (
    ("ix_investments_user", "investments", "user_id"),
    ("ix_users_created_at", "users", "created_at DESC, id DESC"),
)


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '15s'")
    op.execute("CREATE INDEX ix_audit_log_newest ON audit_log (created_at DESC, id DESC)")
    op.execute("CREATE INDEX ix_audit_log_actor ON audit_log (actor_id, created_at DESC)")
    # "withdrawal" finds withdrawal.* : a prefix match, which needs the pattern operator class
    op.execute("CREATE INDEX ix_audit_log_action ON audit_log (action text_pattern_ops)")
    for name, table, column in PREFIX:
        op.execute(f"CREATE INDEX {name} ON {table} ({column} text_pattern_ops)")
    for name, table, columns in PLAIN:
        op.execute(f"CREATE INDEX IF NOT EXISTS {name} ON {table} ({columns})")


def downgrade() -> None:
    for name, _table, _columns in reversed(PLAIN):
        op.execute(f"DROP INDEX IF EXISTS {name}")
    for name, _table, _column in reversed(PREFIX):
        op.execute(f"DROP INDEX IF EXISTS {name}")
    op.execute("DROP INDEX IF EXISTS ix_audit_log_action")
    op.execute("DROP INDEX IF EXISTS ix_audit_log_actor")
    op.execute("DROP INDEX IF EXISTS ix_audit_log_newest")
