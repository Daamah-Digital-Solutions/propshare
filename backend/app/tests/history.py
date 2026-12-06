"""Test helper: move what a test did so far into the past.

A distribution pays the people who held the units at the end of its period (the ledger read
back to that moment). Tests buy units "now" and distribute for a past period, so they first
move their history back: every ownership move, installment payment, plan event, resale and
plan hand-over keeps its order, it just happened ``years`` earlier."""

from __future__ import annotations

_MOVES = (
    ("ownership_ledger", ("created_at",)),
    ("installment_payments", ("paid_at", "created_at")),
    ("installment_plans", ("created_at", "completed_at", "holder_since")),
    ("secondary_trades", ("created_at",)),
    ("audit_log", ("created_at",)),
)


def move_history_back(db, years: int = 5) -> None:
    for table, cols in _MOVES:
        sets = ", ".join(f"{c} = {c} - make_interval(years => {int(years)})" for c in cols)
        db(f"UPDATE {table} SET {sets}")
