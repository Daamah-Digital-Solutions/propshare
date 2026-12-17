"""Control Center DF-09 — where each broker commission stands (accrued / approved / paid).

Owner decision 2026-12-09: a commission still goes to the broker's wallet the moment it is
earned. So it is written ``paid`` at the time of its wallet entry, approved automatically (no
approver). Older commissions get the same through the 0057 backfill.
"""

from __future__ import annotations

import decimal
import uuid

import pytest
from sqlalchemy.exc import IntegrityError

from app.services import broker_service
from app.tests.conftest import _migration
from app.tests.test_broker_db import _broker_code, _make_broker, _register, _uid


async def _commission(client, db, asession, n: int):
    btoken, buid = await _make_broker(client, db, f"broker-st{n}@capimax.com")
    code = await _broker_code(client, btoken)
    await _register(client, f"client-st{n}@capimax.com", ref=code)
    row = await broker_service.accrue_commission(
        asession,
        client_id=_uid(db, f"client-st{n}@capimax.com"),
        revenue_event_type="investment",
        revenue_event_id=uuid.uuid4(),
        revenue_amount=decimal.Decimal("1000"),
    )
    await asession.commit()
    return row.id, buid


@pytest.mark.asyncio
async def test_a_commission_is_written_paid_when_its_wallet_entry_is(client, db, asession):
    cid, _ = await _commission(client, db, asession, 1)
    status, approved_at, approved_by, paid_at, paid_entry_at = db(
        "SELECT c.status, c.approved_at, c.approved_by, c.paid_at, t.created_at "
        "FROM broker_commissions c JOIN transactions t ON t.id = c.transaction_id WHERE c.id=:i",
        i=cid,
    )[0]
    assert status == "paid"
    assert approved_by is None  # approved automatically
    assert paid_at == paid_entry_at == approved_at  # the same moment as the credit


@pytest.mark.asyncio
async def test_the_backfill_marks_older_commissions_paid_at_their_wallet_entry(
    client, db, asession
):
    """The three shapes a commission written before 0057 can have: linked to its wallet entry,
    linked only through the entry's source (no transaction_id), and with no entry found (its
    own time). The backfill runs over the whole table; every value it writes is the true one."""
    linked, _ = await _commission(client, db, asession, 2)
    by_source, _ = await _commission(client, db, asession, 4)
    db(
        "UPDATE transactions SET created_at = created_at - interval '3 days' WHERE id IN "
        "(SELECT transaction_id FROM broker_commissions WHERE id IN (:a, :b))",
        a=linked,
        b=by_source,
    )
    db("UPDATE broker_commissions SET transaction_id = NULL WHERE id=:i", i=by_source)
    alone = uuid.uuid4()
    db(
        "INSERT INTO broker_commissions (id, broker_id, client_id, referral_id, "
        "revenue_event_type, revenue_event_id, revenue_amount, commission_rate, "
        "commission_amount, created_at) SELECT :n, broker_id, client_id, referral_id, "
        "'distribution_mgmt_fee', gen_random_uuid(), 5, 10, 0.5, now() - interval '9 days' "
        "FROM broker_commissions WHERE id=:i",
        n=alone,
        i=linked,
    )
    db(_migration("0057").BACKFILL)

    def row(i):
        return db(
            "SELECT c.status, c.approved_at, c.approved_by, c.paid_at, c.created_at, "
            "(SELECT t.created_at FROM transactions t WHERE t.source_type = 'broker_commission' "
            "AND t.source_id = c.id) FROM broker_commissions c WHERE c.id=:i",
            i=i,
        )[0]

    for cid in (linked, by_source):
        status, approved_at, approved_by, paid_at, created_at, entry_at = row(cid)
        assert status == "paid" and approved_by is None
        assert paid_at == entry_at != created_at  # the wallet entry's time, not the row's
        assert approved_at == created_at
    status, approved_at, approved_by, paid_at, created_at, entry_at = row(alone)
    assert status == "paid" and entry_at is None
    assert paid_at == approved_at == created_at


@pytest.mark.asyncio
async def test_a_paid_commission_must_say_when(client, db, asession):
    cid, _ = await _commission(client, db, asession, 3)
    with pytest.raises(IntegrityError):
        db("UPDATE broker_commissions SET paid_at = NULL WHERE id=:i", i=cid)
    with pytest.raises(IntegrityError):
        db("UPDATE broker_commissions SET status = 'settled' WHERE id=:i", i=cid)
    # a commission waiting for staff carries no approval or payment time
    with pytest.raises(IntegrityError):
        db("UPDATE broker_commissions SET status = 'accrued' WHERE id=:i", i=cid)
    with pytest.raises(IntegrityError):
        db("UPDATE broker_commissions SET status = 'approved' WHERE id=:i", i=cid)
    db(
        "UPDATE broker_commissions SET status = 'accrued', approved_at = NULL, paid_at = NULL "
        "WHERE id=:i",
        i=cid,
    )
