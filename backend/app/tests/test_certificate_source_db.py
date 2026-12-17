"""Control Center DF-14 — each investment certificate names the event behind it.

A certificate is issued for a holder's units at that moment; it names the holding's last unit
movement and that movement's source (the purchase, the trade, the transfer...). A later
movement gives a new certificate that follows it, while the old one keeps its own. 0061 places
older certificates the same way (conftest also re-runs it after every test).
"""

from __future__ import annotations

import pytest

from app.tests.conftest import _migration
from app.tests.test_broker_db import (
    _fund_wallet,
    _grant_units,
    _hdr,
    _register,
    _seed_property,
    _uid,
    _verify_kyc,
)


def _cert(db, uid, pid, status="valid"):
    return db(
        "SELECT id, ledger_entry_id, source_type, source_id FROM investment_certificates "
        "WHERE user_id=:u AND property_id=:p AND status=:s",
        u=uid,
        p=pid,
        s=status,
    )[0]


@pytest.mark.asyncio
async def test_a_certificate_names_the_purchase_behind_it(client, db):
    token = await _register(client, "cert-src@x.com")
    uid = _uid(db, "cert-src@x.com")
    _verify_kyc(db, uid)
    pid = _seed_property(db)
    _fund_wallet(db, uid, 5000)
    r = await client.post(
        "/api/v1/investments",
        json={"property_id": pid, "amount": 1000, "method": "wallet"},
        headers=_hdr(token, "auto"),
    )
    assert r.status_code in (200, 201), r.text
    inv_id, entry_id = db(
        "SELECT o.source_id, o.id FROM ownership_ledger o WHERE o.user_id=:u AND o.property_id=:p",
        u=uid,
        p=pid,
    )[0]

    r = await client.get(f"/api/v1/investments/certificate/{pid}", headers=_hdr(token))
    assert r.status_code == 200, r.text[:200]
    first, ledger_entry, source_type, source_id = _cert(db, uid, pid)
    assert (ledger_entry, source_type, source_id) == (entry_id, "investment", inv_id)

    # more units arrive by another way: the next certificate follows that movement
    _grant_units(db, uid, pid, 3)
    later = db(
        "SELECT id FROM ownership_ledger WHERE user_id=:u AND property_id=:p "
        "ORDER BY created_at DESC, id DESC LIMIT 1",
        u=uid,
        p=pid,
    )[0][0]
    r = await client.get(f"/api/v1/investments/certificate/{pid}", headers=_hdr(token))
    assert r.status_code == 200
    second, ledger_entry, source_type, _ = _cert(db, uid, pid)
    assert second != first and ledger_entry == later and source_type is None  # a hand grant
    # the first one keeps the purchase it was issued for
    assert db(
        "SELECT ledger_entry_id, source_type FROM investment_certificates WHERE id=:i", i=first
    )[0] == (entry_id, "investment")

    # 0061 places both the same way the app did
    db(
        "UPDATE investment_certificates SET ledger_entry_id=NULL, source_type=NULL, "
        "source_id=NULL WHERE user_id=:u",
        u=uid,
    )
    for sql in _migration("0061").BACKFILL:
        db(sql)
    assert _cert(db, uid, pid)[1] == later
    assert db(
        "SELECT ledger_entry_id, source_type, source_id FROM investment_certificates WHERE id=:i",
        i=first,
    )[0] == (entry_id, "investment", inv_id)
