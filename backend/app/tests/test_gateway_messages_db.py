"""Control Center DF-06 — every payment-gateway message kept as it arrived, with what handling
it gave.

The message is saved the moment it arrives, in its own transaction: a message whose handling
fails (a bad signature, an unknown payment) is still there, with the error. The outcome of a
handled one is saved with the handling itself.
"""

from __future__ import annotations

import hashlib
import json

import pytest

from app.core.config import get_settings
from app.services import gateway_message_service, payment_service
from app.tests.test_payments_reconcile_db import (
    _pending_card_deposit,
    _register,
    _uid,
    _webhook,
)


def _messages(db) -> list[tuple]:
    return db(
        "SELECT provider, channel, event_key, outcome, error, body, body_sha256, body_bytes, "
        "result, handled_at FROM gateway_messages ORDER BY received_at, handled_at"
    )


@pytest.mark.asyncio
async def test_a_handled_message_is_kept_with_its_outcome(client, db, monkeypatch):
    monkeypatch.setattr(get_settings(), "stripe_webhook_secret", "whsec_t", raising=False)
    await _register(client, "gm1@g.com")
    uid = _uid(db, "gm1@g.com")
    pid = _pending_card_deposit(db, uid=uid, cs="cs_gm1", amount=15, minutes_old=0)

    r = await _webhook(client, payment_id=pid, cs="cs_gm1", cents=1500, event_id="evt_gm1")
    assert r.status_code == 200 and r.json()["result"] == "credited"
    # the same event delivered again: kept too, and it says it was a duplicate
    again = await _webhook(client, payment_id=pid, cs="cs_gm1", cents=1500, event_id="evt_gm1")
    assert again.json()["status"] == "duplicate"

    rows = _messages(db)
    assert [(r[0], r[1], r[2]) for r in rows] == [("stripe", "payment", "evt_gm1")] * 2
    first, second = rows
    assert first[3] == r.json()["status"] and first[8] == r.json()
    assert second[3] == "duplicate"
    # the body is the bytes the gateway sent
    body = json.loads(first[5])
    assert body["id"] == "evt_gm1" and body["data"]["object"]["id"] == "cs_gm1"
    assert first[6] == hashlib.sha256(first[5].encode()).hexdigest()
    assert first[7] == len(first[5].encode())
    assert first[4] is None and first[9] is not None


@pytest.mark.asyncio
async def test_a_message_whose_handling_fails_is_still_kept_with_the_error(client, db, monkeypatch):
    monkeypatch.setattr(get_settings(), "stripe_webhook_secret", "whsec_t", raising=False)
    await _register(client, "gm2@g.com")
    uid = _uid(db, "gm2@g.com")
    pid = _pending_card_deposit(db, uid=uid, cs="cs_gm2", amount=15, minutes_old=0)
    body = json.dumps({"id": "evt_forged", "type": "checkout.session.completed"}).encode()

    r = await client.post(
        "/api/v1/payments/webhooks/stripe",
        content=body,
        headers={"stripe-signature": "t=1,v1=bad", "content-type": "application/json"},
    )
    assert r.status_code >= 400
    (row,) = _messages(db)
    assert row[:4] == ("stripe", "payment", "evt_forged", "error")
    assert row[4] and row[4].split(":")[0] == r.json()["error"]["code"]
    assert row[9] is not None
    # nothing else happened: the payment is still pending, no money moved
    assert db("SELECT status FROM payments WHERE id=:i", i=pid)[0][0] == "pending"
    assert db("SELECT count(*) FROM transactions")[0][0] == 0


@pytest.mark.asyncio
async def test_payout_messages_are_kept_on_their_own_channel(client, db, monkeypatch):
    monkeypatch.setattr(get_settings(), "nowpayments_ipn_secret", "ipn_t", raising=False)
    body = json.dumps({"id": "po_1", "status": "FINISHED"}).encode()
    r = await client.post(
        "/api/v1/payments/webhooks/nowpayments-payouts",
        content=body,
        headers={"x-nowpayments-sig": "bad", "content-type": "application/json"},
    )
    assert r.status_code >= 400
    (row,) = _messages(db)
    assert row[:4] == ("nowpayments", "payout", "po_1", "error")
    assert row[4].startswith("WEBHOOK_SIGNATURE_INVALID")


@pytest.mark.asyncio
async def test_a_refused_message_keeps_only_its_start_and_a_nul_does_not_break_it(
    client, db, monkeypatch
):
    monkeypatch.setattr(get_settings(), "stripe_webhook_secret", "whsec_t", raising=False)
    # an escaped NUL and a lone surrogate in the id: Postgres text holds neither
    body = b'{"id": "evt_\\u0000x\\ud800", "pad": "' + b"a" * 20_000 + b'"}'
    r = await client.post(
        "/api/v1/payments/webhooks/stripe",
        content=body,
        headers={"stripe-signature": "t=1,v1=bad", "content-type": "application/json"},
    )
    assert r.status_code == 401 and r.json()["error"]["code"] == "WEBHOOK_SIGNATURE_INVALID"
    (row,) = db(
        "SELECT outcome, length(body), body_truncated, body_bytes, body_sha256, event_key "
        "FROM gateway_messages"
    )
    assert row[0] == "error"
    assert row[1] == gateway_message_service.REJECTED_BODY and row[2] is True
    # what arrived is still described in full
    assert row[3] == len(body) and row[4] == hashlib.sha256(body).hexdigest()
    assert "\x00" not in row[5] and row[5].startswith("evt_x")

    # a raw NUL in the body itself: refused the same way, and still kept
    r = await client.post(
        "/api/v1/payments/webhooks/stripe",
        content=b'{"id": "evt_nul"}\x00',
        headers={"stripe-signature": "t=1,v1=bad", "content-type": "application/json"},
    )
    assert r.status_code == 401
    assert db("SELECT count(*) FROM gateway_messages WHERE outcome = 'error'")[0][0] == 2


@pytest.mark.asyncio
async def test_when_the_message_cannot_be_kept_the_gateway_gets_the_same_answer(
    client, db, monkeypatch
):
    monkeypatch.setattr(get_settings(), "stripe_webhook_secret", "whsec_t", raising=False)
    await _register(client, "gm3@g.com")
    uid = _uid(db, "gm3@g.com")
    pid = _pending_card_deposit(db, uid=uid, cs="cs_gm3", amount=15, minutes_old=0)

    def _broken():
        raise RuntimeError("database away")

    monkeypatch.setattr(gateway_message_service.dbmod, "get_sessionmaker", _broken)
    r = await _webhook(client, payment_id=pid, cs="cs_gm3", cents=1500, event_id="evt_gm3")
    assert r.status_code == 200 and r.json()["result"] == "credited"
    assert _messages(db) == []
    assert db("SELECT status FROM payments WHERE id=:i", i=pid)[0][0] == "succeeded"


@pytest.mark.asyncio
async def test_a_handling_that_breaks_half_way_is_kept_as_an_error_and_undone(
    client, db, monkeypatch
):
    monkeypatch.setattr(get_settings(), "stripe_webhook_secret", "whsec_t", raising=False)
    await _register(client, "gm4@g.com")
    uid = _uid(db, "gm4@g.com")
    pid = _pending_card_deposit(db, uid=uid, cs="cs_gm4", amount=15, minutes_old=0)
    real = payment_service.process_webhook

    async def _breaks_after_crediting(session, **kw):
        await real(session, **kw)  # the wallet is credited in the request's transaction...
        raise RuntimeError("broke half way")  # ...then the handling fails

    monkeypatch.setattr(payment_service, "process_webhook", _breaks_after_crediting)
    r = await _webhook(client, payment_id=pid, cs="cs_gm4", cents=1500, event_id="evt_gm4")
    assert r.status_code == 500

    (row,) = _messages(db)
    assert row[2:5] == ("evt_gm4", "error", "RuntimeError")
    # the request rolled back: no credit, the payment still pending
    assert db("SELECT status FROM payments WHERE id=:i", i=pid)[0][0] == "pending"
    assert db("SELECT count(*) FROM transactions")[0][0] == 0
