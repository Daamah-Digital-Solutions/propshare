"""S-38: client money, the parties' dues and the platform's revenue, apart (P4-5)."""

from __future__ import annotations

import datetime as dt
import uuid

import pytest

from app.tests.cc_helpers import staff
from app.tests.test_cc_certificates_db import _property
from app.tests.test_cc_markets_db import _get, _register


def _transfer(db, sender, *, status, amount=100, fee=0, ref=None) -> str:
    tid = str(uuid.uuid4())
    db(
        "INSERT INTO transfers (id, sender_id, recipient_email, asset, amount, fee, deliver_on,"
        " reference, idempotency_key, status) VALUES (:i, :u, 'x@r.com', 'balance', :a, :f,"
        " current_date, :r, :k, :s)",
        i=tid,
        k=f"k-{tid}",
        u=sender,
        a=amount,
        f=fee,
        r=ref or f"TR-{tid[:8]}",
        s=status,
    )
    return tid


def _fee(db, uid, amount, source_id, days_ago) -> None:
    db(
        "INSERT INTO transactions (user_id, type, amount, status, source_type, source_id,"
        " created_at) VALUES (:u, 'fee', :a, 'completed', 'transfer', :s,"
        " now() - make_interval(days => CAST(:d AS int)))",
        u=uid,
        a=-amount,
        s=source_id,
        d=days_ago,
    )


async def _seed(client, db) -> dict:
    laila = await _register(client, db, "laila@inv.com", "Laila Hassan")
    tess = await _register(client, db, "tess@inv.com", "Tess Test")
    db("UPDATE users SET is_test = true WHERE id = :u", u=tess)
    db("UPDATE wallets SET balance = 300, pending_balance = 50 WHERE user_id = :u", u=laila)
    db("UPDATE wallets SET balance = 9 WHERE user_id = :u", u=tess)
    # dues: an amount sent and waiting, a cash gift in escrow, a member's kept returns
    waiting = _transfer(db, laila, status="waiting", amount=100, fee=5)
    _transfer(db, laila, status="delivered", amount=70)  # handed over: not owed
    _transfer(db, tess, status="waiting", amount=11)  # a test account's
    db(
        "INSERT INTO scheduled_gifts (giver_id, recipient_name, asset_type, amount,"
        " scheduled_for, series_id, status) VALUES (:u, 'Omar', 'wallet', 40,"
        " current_date + 3, gen_random_uuid(), 'scheduled')",
        u=laila,
    )
    gid = str(uuid.uuid4())
    db("INSERT INTO family_groups (id, owner_id, name) VALUES (:g, :u, 'Hassan')", g=gid, u=laila)
    db(
        "INSERT INTO family_members (family_group_id, name, relationship, pending_returns)"
        " VALUES (:g, 'Nour', 'daughter', 25)",
        g=gid,
    )
    # revenue: a transfer fee 2 days ago and an older one, a completed withdrawal's fee
    _fee(db, laila, 5, waiting, 2)
    older = _transfer(db, laila, status="delivered", amount=10, fee=3)
    _fee(db, laila, 3, older, 40)
    # a fee on a test listing goes with the listing
    sample = _property(db, "Sample tower", "sample-tower", test=True)
    on_sample = str(uuid.uuid4())
    db(
        "INSERT INTO transfers (id, sender_id, recipient_email, asset, property_id, units, amount,"
        " fee, deliver_on, reference, idempotency_key, status) VALUES (:i, :u, 'x@r.com',"
        " 'units', :p, 1, 100, 4, current_date, 'TR-SAMPLE01', :k, 'cancelled')",
        i=on_sample,
        k=f"k-{on_sample}",
        u=laila,
        p=sample,
    )
    _fee(db, laila, 4, on_sample, 1)
    db(
        "INSERT INTO withdrawals (user_id, method, provider, amount, fee, status, completed_at)"
        " VALUES (:u, 'card', 'stripe', 100, 2, 'completed', now() - interval '1 day')",
        u=laila,
    )
    return {"laila": laila}


@pytest.mark.asyncio
async def test_client_money_dues_and_revenue_are_each_on_their_own(client, db):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    await _seed(client, db)
    r = (await _get(client, admin, "/money")).json()
    # Laila's wallet and the admin's own, Tess (test) left out
    assert r["client_money"] == {
        "wallets": 2,
        "available": "300.00",
        "held": "50.00",
        "total": "350.00",
    }
    assert r["dues"] == {
        "transfers": {"count": 1, "amount": "100.00"},
        "gifts": {"count": 1, "amount": "40.00"},
        "total": "140.00",
    }
    # still in Laila's wallet: shown apart, not a due
    assert r["promised_from_wallets"] == {"family_returns": {"count": 1, "amount": "25.00"}}
    rev = r["revenue"]
    assert {x["kind"]: x["amount"] for x in rev["earned"]} == {
        "transfer_fee": "8.00",
        "withdrawal_fee": "2.00",
    }
    assert (rev["earned_total"], rev["net"]) == ("10.00", "10.00")
    assert rev["checks"] == {
        "lines_twice": 0,
        "counted_twice": 0,
        "counted_twice_amount": "0.00",
        "ok": True,
    }

    since = (dt.datetime.now(dt.UTC).date() - dt.timedelta(days=10)).isoformat()
    p = (await _get(client, admin, "/money", start=since)).json()["revenue"]
    assert p["earned_total"] == "7.00"

    t = (await _get(client, admin, "/money", include_test="true")).json()
    assert t["client_money"]["available"] == "309.00"
    assert t["dues"]["transfers"] == {"count": 2, "amount": "111.00"}
    # with test data: the fee on the sample listing too
    assert {x["kind"]: x["amount"] for x in t["revenue"]["earned"]}["transfer_fee"] == "12.00"

    bad = await _get(client, admin, "/money", start="2026-12-09", end="2026-01-01")
    assert bad.status_code == 422


@pytest.mark.asyncio
async def test_money_needs_the_finance_area(client, db):
    await staff(client, db, "admin@x.com", admin=True)
    fin, _ = await staff(client, db, "fin@x.com", roles=("finance",))
    assert (await _get(client, fin, "/money")).status_code == 200
    cs, _ = await staff(client, db, "cs@x.com", roles=("customer_service",))
    assert (await _get(client, cs, "/money")).status_code == 403


@pytest.mark.asyncio
async def test_a_fee_counted_from_the_wallet_and_the_purchase_fails_the_check(client, db):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    laila = await _register(client, db, "laila@inv.com", "Laila Hassan")
    prop = _property(db, "Marina", "marina")
    inv = db(
        "INSERT INTO investments (user_id, property_id, units, amount, status,"
        " platform_fee_amount, confirmed_via) VALUES (:u, :p, 1, 100, 'confirmed', 2, 'card')"
        " RETURNING id",
        u=laila,
        p=prop,
    )[0][0]
    ok = (await _get(client, admin, "/money")).json()["revenue"]["checks"]
    assert ok["ok"] is True
    # a wallet fee entry for the same purchase whose reference is not set (0052 source only)
    db(
        "INSERT INTO transactions (user_id, type, amount, status, source_type, source_id)"
        " VALUES (:u, 'fee', -2, 'completed', 'investment', :i)",
        u=laila,
        i=inv,
    )
    bad = (await _get(client, admin, "/money")).json()["revenue"]["checks"]
    assert (bad["counted_twice"], bad["counted_twice_amount"], bad["ok"]) == (1, "2.00", False)
