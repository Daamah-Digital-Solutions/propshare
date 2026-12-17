"""Control Center DF-03 / DF-04 — every wallet entry names the event that moved the money,
and every unit movement the event that moved the units.

The live code writes ``source_type`` / ``source_id`` on every credit, debit and ownership
ledger row; after every database test, conftest checks that each named source row exists and
that the backfills never name a different one. Here: a row without a known source is refused,
the rows of one purchase / trade / installment name their exact event, and the 0052 + 0053
backfills give older rows the same source the code writes today.
"""

from __future__ import annotations

import importlib.util
import pathlib
import uuid

import pytest

from app.services import wallet_service
from app.tests.test_installments_db import _create, _h, _idem, _kyc_verify
from app.tests.test_installments_db import _seed_property as _seed_plan_property
from app.tests.test_installments_db import _user as _plain_user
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


async def _invest(client, token, pid, amount):
    return await client.post(
        "/api/v1/investments",
        json={"property_id": pid, "amount": amount, "method": "wallet"},
        headers={"Authorization": f"Bearer {token}", "Idempotency-Key": str(uuid.uuid4())},
    )


def _entries(db, uid: str) -> list[tuple]:
    """(type, amount, source_type, source_id) of what the app wrote for a user (the
    hand-made funding row has no source)."""
    return [
        (r[0], r[1], r[2], str(r[3]))
        for r in db(
            "SELECT type::text, amount, source_type, source_id FROM transactions "
            "WHERE user_id=:u AND source_type IS NOT NULL ORDER BY created_at, amount",
            u=uid,
        )
    ]


@pytest.mark.asyncio
async def test_an_entry_without_a_known_source_is_refused(client, db, asession):
    await _verified_user(client, db, "nosrc@w.com")
    uid = uuid.UUID(str(_uid(db, "nosrc@w.com")))
    with pytest.raises(ValueError):
        await wallet_service.credit(
            asession,
            user_id=uid,
            amount=10,
            reference_id=uid,
            source_type="cash_in_a_drawer",
            source_id=uid,
        )
    with pytest.raises(ValueError):
        await wallet_service.debit(
            asession,
            user_id=uid,
            reference_id=uid,
            source_type="payment",
            source_id=None,
            line_items=[],
        )
    with pytest.raises(TypeError):  # the source is a required argument
        await wallet_service.credit(asession, user_id=uid, amount=10, reference_id=uid)
    await asession.rollback()
    assert db("SELECT count(*) FROM transactions")[0][0] == 0


@pytest.mark.asyncio
async def test_a_wallet_purchase_names_its_investment(client, db):
    tok = await _verified_user(client, db, "buy@w.com")
    uid = _uid(db, "buy@w.com")
    _fund_wallet(db, uid, 5000)
    pid = _seed_property(db, unit_price=100)
    assert (await _invest(client, tok, pid, 1000)).status_code in (200, 201)
    inv = str(db("SELECT id FROM investments WHERE user_id=:u", u=uid)[0][0])
    rows = _entries(db, uid)
    assert {r[0] for r in rows} == {"investment", "fee"}
    assert all(r[2] == "investment" and r[3] == inv for r in rows)


@pytest.mark.asyncio
async def test_every_entry_of_a_trade_names_the_trade(client, db):
    _set_setting(db, "seller_fee_pct", "1")  # the seller fee line names the trade too
    ts = await _verified_user(client, db, "sell@w.com")
    tb = await _verified_user(client, db, "take@w.com")
    sid, bid = _uid(db, "sell@w.com"), _uid(db, "take@w.com")
    pid = _seed_property(db, unit_price=100)
    _grant_units(db, sid, pid, 50)
    _fund_wallet(db, bid, 100000)
    listing = (await _list(client, ts, pid, 50, 100)).json()["listing_id"]
    assert (await _buy(client, tb, listing, 10)).status_code == 200
    assert (await _buy(client, tb, listing, 5)).status_code == 200

    trades = [
        str(r[0])
        for r in db(
            "SELECT id FROM secondary_trades WHERE listing_id=:l ORDER BY created_at", l=listing
        )
    ]
    assert len(trades) == 2
    buyer, seller = _entries(db, bid), _entries(db, sid)
    assert {r[0] for r in seller} == {"secondary_sale", "fee"}
    # each trade: the buyer's investment + fee, the seller's sale + seller fee
    for trade in trades:
        assert sum(1 for r in buyer if r[3] == trade) == 2
        assert sum(1 for r in seller if r[3] == trade) == 2
    assert all(r[2] == "secondary_trade" for r in buyer + seller)


@pytest.mark.asyncio
async def test_a_unit_movement_without_a_known_source_is_refused(client, db, asession):
    from app.models import OwnershipLedger

    await _verified_user(client, db, "nounits@w.com")
    uid = uuid.UUID(str(_uid(db, "nounits@w.com")))
    pid = uuid.UUID(_seed_property(db))
    bad = [(None, None), ("payment", uid), ("investment", None), ("ownership_ledger", uid)]
    for source_type, source_id in bad:
        asession.add(
            OwnershipLedger(
                user_id=uid,
                property_id=pid,
                units=1,
                unit_price=100,
                reason="purchase",
                source_type=source_type,
                source_id=source_id,
            )
        )
        with pytest.raises(ValueError):
            await asession.flush()
        await asession.rollback()
    assert db("SELECT count(*) FROM ownership_ledger")[0][0] == 0


@pytest.mark.asyncio
async def test_every_unit_movement_of_a_trade_names_the_trade(client, db):
    ts = await _verified_user(client, db, "usell@w.com")
    tb = await _verified_user(client, db, "ubuy@w.com")
    sid, bid = _uid(db, "usell@w.com"), _uid(db, "ubuy@w.com")
    pid = _seed_property(db, unit_price=100)
    _grant_units(db, sid, pid, 50)
    _fund_wallet(db, bid, 100000)
    listing = (await _list(client, ts, pid, 50, 100)).json()["listing_id"]
    assert (await _buy(client, tb, listing, 10)).status_code == 200
    trade = str(db("SELECT id FROM secondary_trades WHERE listing_id=:l", l=listing)[0][0])
    rows = db(
        "SELECT user_id, units, source_type, source_id FROM ownership_ledger "
        "WHERE reason IN ('secondary_sale', 'secondary_purchase') ORDER BY units"
    )
    assert [(str(r[0]), r[1]) for r in rows] == [(str(sid), -10), (str(bid), 10)]
    assert all(r[2] == "secondary_trade" and str(r[3]) == trade for r in rows)


def _migration(revision: str = "0052"):
    name = {"0052": "0052_transaction_source.py", "0053": "0053_ownership_source.py"}[revision]
    path = pathlib.Path(__file__).parents[2] / "alembic/versions" / name
    spec = importlib.util.spec_from_file_location(f"m{revision}", path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.asyncio
async def test_backfill_gives_older_entries_the_source_the_code_writes(client, db):
    # a wallet purchase, two trades on one listing, an installment plan paid in part
    tok = await _verified_user(client, db, "b1@w.com")
    uid = _uid(db, "b1@w.com")
    _fund_wallet(db, uid, 100000)
    pid = _seed_property(db, unit_price=100)
    assert (await _invest(client, tok, pid, 1000)).status_code in (200, 201)

    ts = await _verified_user(client, db, "s1@w.com")
    sid = _uid(db, "s1@w.com")
    _grant_units(db, sid, pid, 20)
    listing = (await _list(client, ts, pid, 20, 100)).json()["listing_id"]
    assert (await _buy(client, tok, listing, 5)).status_code == 200
    assert (await _buy(client, tok, listing, 5)).status_code == 200

    ptok, puid = await _plain_user(client, db, "p1@w.com")
    _kyc_verify(db, puid)
    db("UPDATE wallets SET balance=100000 WHERE user_id=:u", u=puid)
    plan_pid = _seed_plan_property(db)
    plan = (await _create(client, ptok, plan_pid, amount=1200, duration=12)).json()
    for p in plan["payments"][1:3]:
        r = await client.post(
            f"/api/v1/installments/payments/{p['id']}/pay", headers={**_h(ptok), **_idem()}
        )
        assert r.status_code == 200, r.text

    live = db("SELECT id, source_type, source_id FROM transactions WHERE source_type IS NOT NULL")
    kinds = {r[1] for r in live}
    assert {"investment", "secondary_trade", "installment_payment"} <= kinds

    # older rows: no source. The backfill must find the very same one for each.
    db("UPDATE transactions SET source_type=NULL, source_id=NULL")
    for sql in _migration().BACKFILL:
        db(sql)
    after = db("SELECT id, source_type, source_id FROM transactions WHERE source_type IS NOT NULL")
    assert sorted(map(tuple, after)) == sorted(map(tuple, live))
    # the hand-made funding row stays "not known"
    assert db("SELECT count(*) FROM transactions WHERE source_type IS NULL")[0][0] == 1

    # the unit movements of the same events (DF-04, 0053)
    units = "SELECT id, source_type, source_id FROM ownership_ledger WHERE source_type IS NOT NULL"
    live_units = db(units)
    assert {"investment", "secondary_trade", "installment_payment"} <= {r[1] for r in live_units}
    db("UPDATE ownership_ledger SET source_type=NULL, source_id=NULL")
    for sql in _migration("0053").BACKFILL:
        db(sql)
    assert sorted(map(tuple, db(units))) == sorted(map(tuple, live_units))
    # the units granted by hand stay "not known"
    assert db("SELECT count(*) FROM ownership_ledger WHERE source_type IS NULL")[0][0] == 1
