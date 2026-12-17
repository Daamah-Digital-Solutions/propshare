"""A distribution pays the holders at the END of its period, and each line keeps its wallet entry.

* Units are read back from the append-only ledger to the end of the period's last day (UTC):
  an investor who sold after the period is still paid for it, one who bought after is not, no
  matter when staff run it.
* Units of an installment plan still running at that moment earn nothing, counted for the
  person who held the plan then: a plan completed after the period does not make them count,
  and a plan handed to someone else after the period still counts against its holder at the
  time.
* ``distribution_items.transaction_id`` is the ``return`` entry that credited the line."""

from __future__ import annotations

import datetime as dt
import decimal
import importlib.util
import json
import pathlib
import uuid

import pytest

from app.core.errors import AppError
from app.services import distribution_service, reconciliation_service

Q1 = {"period_start": dt.date(2026, 1, 1), "period_end": dt.date(2026, 3, 31)}


def _user(db, tag: str) -> str:
    uid = str(uuid.uuid4())
    db(
        "INSERT INTO users (id, email, full_name) VALUES (:i, :e, :n)",
        i=uid,
        e=f"{tag}-{uid[:8]}@pe.com",
        n=tag,
    )
    db("INSERT INTO wallets (user_id) VALUES (:u) ON CONFLICT DO NOTHING", u=uid)
    return uid


def _property(db) -> str:
    pid = str(uuid.uuid4())
    db(
        "INSERT INTO properties (id,title,location,property_type,model,status,total_value,"
        "unit_price,total_units,available_units,minimum_investment) VALUES "
        "(:id,'Period Tower','Dubai','residential','ready-income','active',10000,100,100,100,100)",
        id=pid,
    )
    return pid


def _moved(db, uid: str, pid: str, units: int, at: str, reason: str = "purchase") -> None:
    db(
        "INSERT INTO ownership_ledger (user_id, property_id, units, unit_price, reason, fee_rate,"
        " created_at) VALUES (:u, :p, :n, 100, :r, 1, CAST(:t AS timestamptz))",
        u=uid,
        p=pid,
        n=units,
        r=reason,
        t=at,
    )


def _plan(db, uid: str, pid: str, *, total: int, status: str, created: str, completed=None) -> str:
    plan_id = str(uuid.uuid4())
    db(
        "INSERT INTO installment_plans (id, investor_id, property_id, units_total, unit_price,"
        " down_payment_pct, duration_months, fee_rate, management_fee_rate, vested_units, status,"
        " created_at, completed_at) VALUES (:i, :u, :p, :n, 100, 20, 12, 4, 1, :n, :s,"
        " CAST(:c AS timestamptz), CAST(:d AS timestamptz))",
        i=plan_id,
        u=uid,
        p=pid,
        n=total,
        s=status,
        c=created,
        d=completed,
    )
    return plan_id


def _paid(db, plan_id: str, seq: int, vest: int, at: str) -> None:
    db(
        "INSERT INTO installment_payments (plan_id, seq, kind, due_date, base_amount, fee_amount,"
        " total_amount, vest_units, status, paid_at) VALUES (:p, :s, 'installment',"
        " CAST(:t AS date), 100, 4, 104, :v, 'paid', CAST(:t AS timestamptz))",
        p=plan_id,
        s=seq,
        v=vest,
        t=at,
    )


async def _distribute(asession, pid: str, pool: str, key: str = "2026-Q1") -> dict:
    await distribution_service.run_distribution(
        asession,
        property_id=uuid.UUID(pid),
        kind="appreciation",
        period_key=key,
        gross_pool=decimal.Decimal(pool),
        created_by=None,
        **Q1,
    )
    await asession.commit()


def _paid_lines(db, pid: str) -> dict:
    return {
        str(uid): net
        for uid, net in db(
            "SELECT i.user_id, i.net_amount FROM distribution_items i JOIN distributions d"
            " ON d.id = i.distribution_id WHERE d.property_id = :p",
            p=pid,
        )
    }


@pytest.mark.asyncio
async def test_the_holders_at_the_end_of_the_period_are_paid(asession, db):
    pid = _property(db)
    seller, buyer, keeper = _user(db, "seller"), _user(db, "buyer"), _user(db, "keeper")
    _moved(db, seller, pid, 10, "2026-01-10T09:00:00Z")
    _moved(db, keeper, pid, 6, "2026-02-01T09:00:00Z")
    # the last minute of the period still counts, the first minute after it does not
    _moved(db, keeper, pid, 4, "2026-03-31T23:59:00Z")
    _moved(db, seller, pid, -4, "2026-04-01T00:00:00Z", "secondary_sale")
    _moved(db, buyer, pid, 4, "2026-04-01T00:00:00Z", "secondary_purchase")

    pv = await distribution_service.preview_distribution(
        asession,
        property_id=uuid.UUID(pid),
        kind="appreciation",
        period_key="2026-Q1",
        gross_pool=decimal.Decimal("200"),
        **Q1,
    )
    assert {str(u): n for u, _units, _g, _f, n in pv["lines"]} == {
        seller: decimal.Decimal("100.00"),
        keeper: decimal.Decimal("100.00"),
    }
    await _distribute(asession, pid, "200")
    assert _paid_lines(db, pid) == {
        seller: decimal.Decimal("100.00"),  # 10 units at the end of March, sold 4 after
        keeper: decimal.Decimal("100.00"),  # 6 + 4 bought on the last day
    }  # the buyer of April 1st is not paid for Q1


@pytest.mark.asyncio
async def test_every_line_keeps_the_wallet_entry_that_paid_it(asession, db):
    pid = _property(db)
    a, b = _user(db, "a"), _user(db, "b")
    _moved(db, a, pid, 3, "2026-01-05T00:00:00Z")
    _moved(db, b, pid, 1, "2026-01-05T00:00:00Z")
    await _distribute(asession, pid, "40")
    rows = db(
        "SELECT i.user_id, i.net_amount, t.amount, t.type, t.reference_id = i.distribution_id"
        " FROM distribution_items i JOIN transactions t ON t.id = i.transaction_id"
        " JOIN distributions d ON d.id = i.distribution_id WHERE d.property_id = :p",
        p=pid,
    )
    assert len(rows) == 2
    for _uid, net, amount, kind, same_distribution in rows:
        assert amount == net and kind == "return" and same_distribution

    # lines paid before the fix had no link: migration 0050 fills them from the ledger
    linked = dict(db("SELECT user_id, transaction_id FROM distribution_items"))
    db("UPDATE distribution_items SET transaction_id = NULL")
    db(_migration_0050().BACKFILL)
    assert dict(db("SELECT user_id, transaction_id FROM distribution_items")) == linked


def _migration_0050():
    path = (
        pathlib.Path(__file__).resolve().parents[2]
        / "alembic"
        / "versions"
        / "0050_distribution_item_transaction.py"
    )
    spec = importlib.util.spec_from_file_location("migration_0050", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.asyncio
async def test_plan_units_count_as_they_stood_at_the_end_of_the_period(asession, db):
    pid = _property(db)
    s, t, u = _user(db, "s"), _user(db, "t"), _user(db, "u")
    # S: 10 units bought outright, and a plan still running at the end of March, paid in full
    # in May. Its 7 units vested by March earn nothing for Q1.
    _moved(db, s, pid, 10, "2026-01-02T00:00:00Z")
    sp = _plan(
        db,
        s,
        pid,
        total=10,
        status="completed",
        created="2026-01-05T00:00:00Z",
        completed="2026-05-05T00:00:00Z",
    )
    _paid(db, sp, 0, 4, "2026-01-05T00:00:00Z")
    _paid(db, sp, 1, 3, "2026-02-05T00:00:00Z")
    _paid(db, sp, 2, 3, "2026-05-05T00:00:00Z")
    _moved(db, s, pid, 4, "2026-01-05T00:00:00Z", "installment_vest")
    _moved(db, s, pid, 3, "2026-02-05T00:00:00Z", "installment_vest")
    _moved(db, s, pid, 3, "2026-05-05T00:00:00Z", "installment_vest")
    # T: 5 units bought outright, and a running plan handed over to U in April. At the end of
    # March T held the plan: its 5 vested units earn nothing, for T.
    _moved(db, t, pid, 5, "2026-01-02T00:00:00Z")
    tp = _plan(db, u, pid, total=10, status="active", created="2026-01-06T00:00:00Z")
    _paid(db, tp, 0, 5, "2026-01-06T00:00:00Z")
    _moved(db, t, pid, 5, "2026-01-06T00:00:00Z", "installment_vest")
    _moved(db, t, pid, -5, "2026-04-10T00:00:00Z", "lp_buyback")
    _moved(db, u, pid, 5, "2026-04-10T00:00:00Z", "lp_acquire")
    db(
        "INSERT INTO audit_log (action, entity_type, entity_id, after, created_at) VALUES"
        " ('installment.plan.handed_over', 'installment_plan', :p, CAST(:a AS jsonb),"
        " CAST('2026-04-10T00:00:00Z' AS timestamptz))",
        p=tp,
        a=json.dumps({"from_user_id": t, "to_user_id": u}),
    )

    await _distribute(asession, pid, "1500")
    # eligible at the end of March: S 17 - 7 = 10, T 10 - 5 = 5, U nothing yet
    assert _paid_lines(db, pid) == {s: decimal.Decimal("1000.00"), t: decimal.Decimal("500.00")}


@pytest.mark.asyncio
async def test_nobody_held_units_at_the_end_of_the_period(asession, db):
    pid = _property(db)
    _moved(db, _user(db, "late"), pid, 5, "2026-04-02T00:00:00Z")
    with pytest.raises(Exception) as err:
        await distribution_service.preview_distribution(
            asession,
            property_id=uuid.UUID(pid),
            kind="appreciation",
            period_key="2026-Q1",
            gross_pool=decimal.Decimal("100"),
            **Q1,
        )
    assert "nobody held units at the end of 2026-03-31" in str(err.value.message)


def test_a_period_that_has_not_ended_cannot_be_distributed():
    today = dt.datetime.now(dt.UTC).date()
    args = ("rental", "2026-x", today.replace(day=1))
    with pytest.raises(AppError) as err:
        distribution_service._check_inputs(*args, today + dt.timedelta(days=1), 10)
    assert err.value.code == "PERIOD_NOT_ENDED"
    distribution_service._check_inputs(*args, today, 10)  # its last day is fine


def _member(db, group: str, name: str, user=None) -> str:
    mid = str(uuid.uuid4())
    db(
        "INSERT INTO family_members (id, family_group_id, name, relationship, user_id)"
        " VALUES (:i, :g, :n, 'child', :u)",
        i=mid,
        g=group,
        n=name,
        u=user,
    )
    return mid


def _allocation(db, group, src, dst, pid, units, status, created, materialized=None) -> None:
    db(
        "INSERT INTO family_transfers (family_group_id, from_member_id, to_member_id,"
        " property_id, units, status, created_at, materialized_at) VALUES (:g, :f, :t, :p, :n,"
        " :s, CAST(:c AS timestamptz), CAST(:m AS timestamptz))",
        g=group,
        f=src,
        t=dst,
        p=pid,
        n=units,
        s=status,
        c=created,
        m=materialized,
    )


@pytest.mark.asyncio
async def test_the_family_split_reads_the_allocations_at_the_end_of_the_period(asession, db):
    pid = _property(db)
    holder = _user(db, "holder")
    _moved(db, holder, pid, 20, "2026-01-05T00:00:00Z")
    group = str(uuid.uuid4())
    db("INSERT INTO family_groups (id, owner_id, name) VALUES (:i, :o, 'F')", i=group, o=holder)
    me = _member(db, group, "Me", holder)
    waiting, landed, late, cancelled, done = (
        _member(db, group, n) for n in ("Waiting", "Landed", "Late", "Cancelled", "Done")
    )
    _allocation(db, group, me, waiting, pid, 5, "pending", "2026-03-01T00:00:00Z")
    # pending on March 31st, became the member's own units in April: counts for Q1
    _allocation(
        db, group, me, landed, pid, 3, "completed", "2026-03-10T00:00:00Z", "2026-04-03T00:00:00Z"
    )
    _allocation(db, group, me, late, pid, 4, "pending", "2026-04-02T00:00:00Z")  # after Q1
    _allocation(db, group, me, cancelled, pid, 2, "cancelled", "2026-02-01T00:00:00Z")
    _allocation(
        db, group, me, done, pid, 1, "completed", "2026-02-10T00:00:00Z", "2026-02-10T00:00:00Z"
    )

    await _distribute(asession, pid, "200")
    recorded = dict(
        db(
            "SELECT m.name, a.amount FROM family_return_allocations a"
            " JOIN family_members m ON m.id = a.member_id"
        )
    )
    # 8 of the holder's 20 units were allocated and not yet the members' own: 200 x 8/20
    assert recorded == {"Waiting": decimal.Decimal("50.00"), "Landed": decimal.Decimal("30.00")}


@pytest.mark.asyncio
async def test_the_backfill_leaves_an_ambiguous_line_unlinked(asession, db):
    pid = _property(db)
    a, b = _user(db, "a"), _user(db, "b")
    _moved(db, a, pid, 1, "2026-01-05T00:00:00Z")
    _moved(db, b, pid, 1, "2026-01-05T00:00:00Z")
    await _distribute(asession, pid, "20")
    linked = dict(db("SELECT user_id, transaction_id FROM distribution_items"))
    db("UPDATE distribution_items SET transaction_id = NULL")
    # a second return entry for a under the same distribution: which one paid the line is unknown
    (twin,) = db(
        "INSERT INTO transactions SELECT (jsonb_populate_record(NULL::transactions,"
        " to_jsonb(t) || jsonb_build_object('id', gen_random_uuid()))).* FROM transactions t"
        " WHERE t.id = :x RETURNING id",
        x=linked[uuid.UUID(a)],
    )
    db(_migration_0050().BACKFILL)
    assert dict(db("SELECT user_id, transaction_id FROM distribution_items")) == {
        uuid.UUID(a): None,
        uuid.UUID(b): linked[uuid.UUID(b)],
    }
    # the nightly reconciliation flags the unlinked line (and only it)
    report = await reconciliation_service.run(asession)
    (paid,) = [c for c in report["checks"] if c["name"] == "distribution_paid"]
    assert paid["drift_count"] == 1 and paid["samples"][0]["paid"] is None
    db("DELETE FROM transactions WHERE id = :i", i=twin[0])
    db(_migration_0050().BACKFILL)
    assert dict(db("SELECT user_id, transaction_id FROM distribution_items")) == linked
    report = await reconciliation_service.run(asession)
    (paid,) = [c for c in report["checks"] if c["name"] == "distribution_paid"]
    assert paid["drift_count"] == 0
