"""Test helper: move what a test did so far into the past.

A distribution pays the people who held the units at the end of its period (the ledger read
back to that moment). Tests buy units "now" and distribute for a past period, so they first
move their history back: every ownership move, installment payment, plan event, resale,
family allocation and plan hand-over keeps its order, it just happened ``years`` earlier."""

from __future__ import annotations

_MOVES = (
    ("ownership_ledger", ("created_at",)),
    ("installment_payments", ("paid_at", "created_at")),
    ("installment_plans", ("created_at", "completed_at", "holder_since")),
    ("secondary_trades", ("created_at",)),
    # a family allocation is read as it stood at the end of the period (DF-15)
    ("family_transfers", ("created_at", "materialized_at")),
    ("audit_log", ("created_at",)),
    # a certificate follows the movements it states (DF-14)
    ("investment_certificates", ("issued_at", "created_at", "superseded_at")),
)


def move_history_back(db, years: int = 5) -> None:
    for table, cols in _MOVES:
        sets = ", ".join(f"{c} = {c} - make_interval(years => {int(years)})" for c in cols)
        if table == "audit_log":
            # the log refuses edits (0064, DF-21); only this test helper moves it, in one
            # statement with the guard lifted and put back
            db(
                "ALTER TABLE audit_log DISABLE TRIGGER audit_log_append_only; "
                f"UPDATE audit_log SET {sets}; "
                "ALTER TABLE audit_log ENABLE TRIGGER audit_log_append_only"
            )
        else:
            db(f"UPDATE {table} SET {sets}")
