"""Control Center DF-05 — the platform's revenue, one line per fee event.

The ``platform_revenue_entries`` view (0054) is read from the records that hold the money:
every wallet fee row, plus the fees of payments made outside the wallet, minus what is given
away (broker commission, a provider's fee share, a transfer fee given back). Customer money
never appears in it. Promotions the platform bore (Pronova, an accepted crypto shortfall,
the reinvestment discount) are lines of their own.
"""

from __future__ import annotations

import datetime as dt
import decimal
import uuid

import pytest

from app.services import revenue_service
from app.tests.test_secondary_db import (
    _buy,
    _fund_wallet,
    _grant_units,
    _list,
    _seed_property,
    _set_setting,
    _uid,
    _verified_user,
)

D = decimal.Decimal


async def _invest(client, token, pid, amount):
    return await client.post(
        "/api/v1/investments",
        json={"property_id": pid, "amount": amount, "method": "wallet"},
        headers={"Authorization": f"Bearer {token}", "Idempotency-Key": str(uuid.uuid4())},
    )


def _lines(db, kind: str) -> list[tuple]:
    return [
        (r[0], r[1], r[2], str(r[3]) if r[3] else None)
        for r in db(
            "SELECT amount, source_type, source_id::text, property_id "
            "FROM platform_revenue_entries WHERE fee_kind=:k ORDER BY amount",
            k=kind,
        )
    ]


@pytest.mark.asyncio
async def test_a_wallet_purchase_earns_its_fee_and_nothing_else(client, db):
    tok = await _verified_user(client, db, "rev1@r.com")
    uid = _uid(db, "rev1@r.com")
    _fund_wallet(db, uid, 5000)
    pid = _seed_property(db, unit_price=100)
    assert (await _invest(client, tok, pid, 1000)).status_code in (200, 201)
    inv_id, fee = db("SELECT id, platform_fee_amount FROM investments WHERE user_id=:u", u=uid)[0]

    assert _lines(db, "purchase_fee") == [(fee, "investment", str(inv_id), pid)]
    # the deposit and the purchase itself are customer money: not revenue
    assert db("SELECT count(*) FROM platform_revenue_entries")[0][0] == 1
    # here the only revenue is the fee entry itself
    fees = db("SELECT -sum(amount) FROM transactions WHERE type='fee'")[0][0]
    assert db("SELECT sum(amount) FROM platform_revenue_entries")[0][0] == fees


@pytest.mark.asyncio
async def test_a_card_purchase_earns_its_fee_from_the_purchase_record(client, db):
    await _verified_user(client, db, "rev2@r.com")
    uid = _uid(db, "rev2@r.com")
    pid = _seed_property(db, unit_price=100)
    inv = str(uuid.uuid4())
    for status, fee in [("confirmed", 20), ("expired", 30), ("pending", 40)]:
        db(
            "INSERT INTO investments (id, user_id, property_id, units, amount, status, "
            "platform_fee_amount, confirmed_via) VALUES (:i,:u,:p,10,1000,:s,:f,'card')",
            i=inv if status == "confirmed" else str(uuid.uuid4()),
            u=uid,
            p=pid,
            s=status,
            f=fee,
        )
    # only the confirmed one was paid: no wallet row exists for a card purchase
    assert _lines(db, "purchase_fee") == [(D("20.00"), "investment", inv, pid)]


@pytest.mark.asyncio
async def test_a_trade_earns_both_fees_and_gives_the_provider_share_away(client, db):
    _set_setting(db, "secondary_seller_fee_pct", "1")
    ts = await _verified_user(client, db, "rs@r.com")
    tb = await _verified_user(client, db, "rb@r.com")
    sid, bid = _uid(db, "rs@r.com"), _uid(db, "rb@r.com")
    pid = _seed_property(db, unit_price=100)
    _grant_units(db, sid, pid, 50)
    _fund_wallet(db, bid, 100000)
    listing = (await _list(client, ts, pid, 50, 100)).json()["listing_id"]
    assert (await _buy(client, tb, listing, 10)).status_code == 200
    trade, buyer_fee, seller_fee = db(
        "SELECT id, resale_fee, seller_fee FROM secondary_trades WHERE listing_id=:l", l=listing
    )[0]
    lines = _lines(db, "secondary_market_fee")
    assert sorted(a for a, *_ in lines) == sorted([buyer_fee, seller_fee])
    assert all(s == "secondary_trade" and i == str(trade) and p == pid for _a, s, i, p in lines)

    # a provider's share of a fee is given away (a negative line)
    db(
        "INSERT INTO transactions (user_id, type, amount, status, source_type, source_id) "
        "VALUES (:u,'lp_fee_share',2.50,'completed','secondary_trade',:t)",
        u=sid,
        t=trade,
    )
    assert _lines(db, "lp_fee_share") == [(D("-2.50"), "secondary_trade", str(trade), pid)]


@pytest.mark.asyncio
async def test_withdrawal_fee_counts_once_completed(client, db):
    await _verified_user(client, db, "rw@r.com")
    uid = _uid(db, "rw@r.com")
    done = str(uuid.uuid4())
    for wid, status in [(done, "completed"), (str(uuid.uuid4()), "rejected")]:
        db(
            "INSERT INTO withdrawals (id, user_id, method, provider, amount, fee, status) "
            "VALUES (:i,:u,'card','stripe',100,1.5,:s)",
            i=wid,
            u=uid,
            s=status,
        )
    assert _lines(db, "withdrawal_fee") == [(D("1.50"), "withdrawal", done, None)]


@pytest.mark.asyncio
async def test_a_transfer_fee_given_back_is_taken_out(client, db):
    await _verified_user(client, db, "rt@r.com")
    uid = _uid(db, "rt@r.com")
    tid = str(uuid.uuid4())
    db(
        "INSERT INTO transfers (id, sender_id, recipient_email, asset, amount, fee, deliver_on, "
        "reference, idempotency_key, status) VALUES "
        "(:i,:u,'x@r.com','balance',100,2,current_date,'TR-1','k','cancelled')",
        i=tid,
        u=uid,
    )
    for typ, amount in [("transfer", -100), ("fee", -2), ("transfer", 102)]:
        db(
            "INSERT INTO transactions (user_id, type, amount, status, reference_id, "
            "source_type, source_id) VALUES (:u,:t,:a,'completed',:i,'transfer',:i)",
            u=uid,
            t=typ,
            a=amount,
            i=tid,
        )
    assert _lines(db, "transfer_fee") == [(D("2.00"), "transfer", tid, None)]
    assert _lines(db, "transfer_fee_refund") == [(D("-2.00"), "transfer", tid, None)]


@pytest.mark.asyncio
async def test_totals_add_up_by_kind_and_by_period(client, db, asession):
    tok = await _verified_user(client, db, "rtot@r.com")
    uid = _uid(db, "rtot@r.com")
    _fund_wallet(db, uid, 5000)
    pid = _seed_property(db, unit_price=100)
    assert (await _invest(client, tok, pid, 1000)).status_code in (200, 201)
    fee = db("SELECT platform_fee_amount FROM investments WHERE user_id=:u", u=uid)[0][0]
    db(
        "INSERT INTO withdrawals (user_id, method, provider, amount, fee, status, completed_at) "
        "VALUES (:u,'card','stripe',100,1.5,'completed', now() - interval '40 days')",
        u=uid,
    )

    everything = await revenue_service.totals(asession)
    assert everything["by_kind"] == {"purchase_fee": fee, "withdrawal_fee": D("1.50")}
    assert everything["earned"] == fee + D("1.50") == everything["net"]
    assert everything["given_away"] == 0

    month = await revenue_service.totals(
        asession, start=dt.datetime.now(dt.UTC) - dt.timedelta(days=30)
    )
    assert month["by_kind"] == {"purchase_fee": fee}


def _plan(db, uid, pid, *, method: str, status: str = "active", discount=0) -> str:
    plan = str(uuid.uuid4())
    db(
        "INSERT INTO installment_plans (id, investor_id, property_id, units_total, unit_price, "
        "down_payment_pct, duration_months, fee_rate, management_fee_rate, payment_method, "
        "status, discount_amount) VALUES (:i,:u,:p,12,100,25,12,4,1,:m,:s,:d)",
        i=plan,
        u=uid,
        p=pid,
        m=method,
        s=status,
        d=discount,
    )
    return plan


def _down_payment(db, plan: str, *, fee, status: str = "paid") -> str:
    pay = str(uuid.uuid4())
    db(
        "INSERT INTO installment_payments (id, plan_id, seq, kind, due_date, base_amount, "
        "fee_amount, total_amount, vest_units, status, paid_at) VALUES "
        "(:i,:p,0,'downpayment',current_date,300,:f,300+:f,3,:s,now())",
        i=pay,
        p=plan,
        f=fee,
        s=status,
    )
    return pay


@pytest.mark.asyncio
async def test_a_down_payment_paid_outside_the_wallet_earns_its_fee_once(client, db):
    await _verified_user(client, db, "rdp@r.com")
    uid = _uid(db, "rdp@r.com")
    pid = _seed_property(db)
    card = _down_payment(db, _plan(db, uid, pid, method="card"), fee=12)
    # from the wallet: the fee is the wallet entry, never counted from the plan too
    _down_payment(db, _plan(db, uid, pid, method="wallet"), fee=12)
    # not paid: nothing earned
    _down_payment(db, _plan(db, uid, pid, method="crypto"), fee=12, status="scheduled")
    assert _lines(db, "installment_fee") == [(D("12.00"), "installment_payment", card, pid)]


@pytest.mark.asyncio
async def test_management_fee_is_earned_and_a_commission_is_given_away(client, db):
    await _verified_user(client, db, "rmf@r.com")
    await _verified_user(client, db, "rbk@r.com")
    uid, broker = _uid(db, "rmf@r.com"), _uid(db, "rbk@r.com")
    pid = _seed_property(db)
    dist, item = str(uuid.uuid4()), str(uuid.uuid4())
    db(
        "INSERT INTO distributions (id, property_id, period_key, period_start, period_end, "
        "gross_pool, status) VALUES (:d,:p,'2026-11',current_date,current_date,100,'completed')",
        d=dist,
        p=pid,
    )
    db(
        "INSERT INTO distribution_items (id, distribution_id, user_id, units, gross_amount, "
        "management_fee, net_amount) VALUES (:i,:d,:u,10,100,5,95)",
        i=item,
        d=dist,
        u=uid,
    )
    assert _lines(db, "management_fee") == [(D("5.00"), "distribution_item", item, pid)]

    ref = str(uuid.uuid4())
    db(
        "INSERT INTO broker_referrals (id, client_id, broker_id) VALUES (:i,:c,:b)",
        i=ref,
        c=uid,
        b=broker,
    )
    bc = str(uuid.uuid4())
    db(
        "INSERT INTO broker_commissions (id, broker_id, client_id, referral_id, "
        "revenue_event_type, revenue_event_id, revenue_amount, commission_rate, "
        "commission_amount) VALUES (:i,:b,:c,:r,'distribution_mgmt_fee',:e,5,10,0.5)",
        i=bc,
        b=broker,
        c=uid,
        r=ref,
        e=item,
    )
    # an old commission on a management fee still finds its property
    assert _lines(db, "broker_commission") == [(D("-0.50"), "broker_commission", bc, pid)]


@pytest.mark.asyncio
async def test_promotions_the_platform_bore_are_lines_of_their_own(client, db, asession):
    await _verified_user(client, db, "rpr@r.com")
    uid = _uid(db, "rpr@r.com")
    pid = _seed_property(db, unit_price=100)
    # Pronova on a purchase, and on a plan that started (not on one that never did)
    inv = str(uuid.uuid4())
    db(
        "INSERT INTO investments (id, user_id, property_id, units, amount, status, "
        "platform_fee_amount, confirmed_via, fee_settings_snapshot) VALUES "
        "(:i,:u,:p,10,1000,'confirmed',25,'pronova',"
        '\'{"pronova_discount_amount": "51.25"}\'::jsonb)',
        i=inv,
        u=uid,
        p=pid,
    )
    plan = _plan(db, uid, pid, method="pronova", discount=40)
    _plan(db, uid, pid, method="pronova", status="cancelled", discount=99)
    pronova = _lines(db, "pronova_discount")
    assert sorted(pronova) == sorted(
        [(D("-51.25"), "investment", inv, pid), (D("-40.00"), "installment_plan", plan, pid)]
    )

    # a crypto payment accepted a hair short, for a purchase that went through
    pay = str(uuid.uuid4())
    db(
        "INSERT INTO payments (id, user_id, provider, amount, amount_captured, status, purpose, "
        "related_investment_id) VALUES (:i,:u,'nowpayments',1025,1024.40,'succeeded',"
        "'investment',:v)",
        i=pay,
        u=uid,
        v=inv,
    )
    assert _lines(db, "crypto_shortfall") == [(D("-0.60"), "payment", pay, pid)]

    # a reinvestment: 10 units worth 1000 at the unit price, paid 950 from the wallet
    row = str(uuid.uuid4())
    db(
        "INSERT INTO ownership_ledger (id, user_id, property_id, units, unit_price, reason, "
        "source_type, source_id) VALUES (:i,:u,:p,10,100,'reinvest','ownership_ledger',:i)",
        i=row,
        u=uid,
        p=pid,
    )
    db(
        "INSERT INTO transactions (user_id, type, amount, status, source_type, source_id) "
        "VALUES (:u,'investment',-950,'completed','ownership_ledger',:i)",
        u=uid,
        i=row,
    )
    assert _lines(db, "reinvest_discount") == [(D("-50.00"), "ownership_ledger", row, pid)]

    t = await revenue_service.totals(asession)
    assert t["earned"] == D("25.00")  # the Pronova purchase's fee
    assert t["promotions"] == D("-141.85")
    assert t["net"] == D("25.00") and t["net_after_promotions"] == D("-116.85")
