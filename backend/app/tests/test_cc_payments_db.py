"""S-33 / S-34: the payments register and the payment-gateway messages (P4-2)."""

from __future__ import annotations

import json

import pytest

from app.tests.cc_helpers import staff
from app.tests.test_cc_markets_db import _get, _register


def _pay(db, who, *, provider, status, purpose="deposit", amount=100, method=None,
         currency="USD", ppid=None, raw=None) -> object:  # fmt: skip
    return db(
        "INSERT INTO payments (user_id, provider, provider_payment_id, amount, amount_captured,"
        " currency, status, purpose, payment_method, raw_payload) VALUES (:u, :p, :pp, :a,"
        " CASE WHEN CAST(:s AS text) = 'succeeded' THEN CAST(:a AS numeric) END, :c, :s, :pu,"
        " :m, CAST(:r AS jsonb)) RETURNING id",
        u=who,
        p=provider,
        pp=ppid,
        a=amount,
        c=currency,
        s=status,
        pu=purpose,
        m=method,
        r=json.dumps(raw) if raw is not None else None,
    )[0][0]


async def _seed(client, db) -> dict:
    laila = await _register(client, db, "laila@inv.com", "Laila Hassan")
    tess = await _register(client, db, "tess@inv.com", "Tess Test")
    db("UPDATE users SET is_test = true WHERE id = :u", u=tess)
    acct = db(
        "INSERT INTO platform_bank_accounts (bank_name, account_holder, iban) VALUES"
        " ('Emirates NBD', 'Capimax', 'AE070331234567890123456') RETURNING id"
    )[0][0]
    card = _pay(db, laila, provider="stripe", status="succeeded", amount=250, ppid="cs_1",
                method="card")  # fmt: skip
    db(
        "INSERT INTO transactions (user_id, type, amount, status, source_type, source_id)"
        " VALUES (:u, 'deposit', 250, 'completed', 'payment', :p)",
        u=laila,
        p=card,
    )
    crypto = _pay(db, laila, provider="nowpayments", status="succeeded", purpose="investment",
                  amount=400, ppid="5077", method="crypto")  # fmt: skip
    bank = _pay(db, laila, provider="manual_bank", status="pending", amount=1000,
                method="bank_transfer",
                raw={"platform_account_id": str(acct), "reference": "CPX-REF-9"})  # fmt: skip
    _pay(db, laila, provider="stripe", status="failed", amount=75, ppid="cs_2", method="card")
    _pay(db, laila, provider="stripe", status="succeeded", amount=60, currency="EUR",
         ppid="cs_3", method="card")  # fmt: skip
    _pay(db, tess, provider="stripe", status="succeeded", amount=9, ppid="cs_t", method="card")
    # a statement line matched to the bank transfer
    imp = db(
        "INSERT INTO bank_statement_imports (bank_account_id, file_name, file_format,"
        " file_sha256, line_count, columns) VALUES (:a, 's.csv', 'csv', 'x', 1, '{}') RETURNING id",
        a=acct,
    )[0][0]
    line = db(
        "INSERT INTO bank_statement_lines (import_id, bank_account_id, row_no, booked_on, amount,"
        " reference, raw, fingerprint, status) VALUES (:i, :a, 1, current_date, 1000,"
        " 'CPX-REF-9', '{}', 'f1', 'matched') RETURNING id",
        i=imp,
        a=acct,
    )[0][0]
    db(
        "INSERT INTO reconciliation_matches (line_id, target_type, target_id, amount, method)"
        " VALUES (:l, 'payment', :p, 1000, 'reference')",
        l=line,
        p=bank,
    )
    return {"laila": laila, "card": card, "crypto": crypto, "bank": bank}


@pytest.mark.asyncio
async def test_the_register_splits_deposits_from_purchases_and_links_each_payment(client, db):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    ids = await _seed(client, db)

    r = (await _get(client, admin, "/payments")).json()
    assert r["counts"] == {"succeeded": 3, "pending": 1, "failed": 1}  # the test one left out
    # REQ-072: a wallet deposit apart from a purchase; the EUR one is not summed
    assert r["succeeded_by_purpose"] == {
        "deposit": {"count": 1, "amount": "250.00"},
        "investment": {"count": 1, "amount": "400.00"},
    }
    assert r["succeeded_other_currency"] == 1
    by = {x["id"]: x for x in r["rows"]}
    card = by[str(ids["card"])]
    assert card["method"] == "card" and card["credited_at"] and card["bank_match"] is None
    bank = by[str(ids["bank"])]
    assert (bank["method"], bank["bank"], bank["reference"], bank["bank_match"]) == (
        "bank_transfer",
        "Emirates NBD",
        "CPX-REF-9",
        "reference",
    )
    assert by[str(ids["crypto"])]["purpose"] == "investment"

    assert (await _get(client, admin, "/payments", method="crypto")).json()["total"] == 1
    assert (await _get(client, admin, "/payments", state="failed")).json()["total"] == 1
    assert (await _get(client, admin, "/payments", purpose="deposit")).json()["total"] == 4
    t = (await _get(client, admin, "/payments", include_test="true")).json()
    assert t["counts"]["succeeded"] == 4
    for bad in ({"state": "x"}, {"method": "cash"}, {"purpose": "x"}, {"party": "nope"}):
        assert (await _get(client, admin, "/payments", **bad)).status_code == 422, bad

    csv = await _get(client, admin, "/payments/export.csv", method="bank_transfer")
    assert csv.status_code == 200 and "CPX-REF-9" in csv.text and "cs_1" not in csv.text


@pytest.mark.asyncio
async def test_gateway_messages_link_their_payment_and_the_body_is_logged(client, db):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    ids = await _seed(client, db)
    # real shapes: a Checkout Session event (the row keeps the cs_ id, our id comes back as
    # client_reference_id); a NOWPayments IPN (its payment_id is not the invoice the row keeps)
    stripe = json.dumps(
        {
            "id": "evt_1",
            "type": "checkout.session.completed",
            "data": {
                "object": {
                    "id": "cs_1",
                    "payment_intent": "pi_9",
                    "client_reference_id": str(ids["card"]),
                }
            },
        }
    )
    db(
        "UPDATE payments SET raw_payload = CAST(:r AS jsonb) WHERE id = :p",
        r=json.dumps({"nowpayments": {"88001": {"status": "finished"}}}),
        p=ids["crypto"],
    )
    ipn = {"payment_id": 88001, "invoice_id": 5077, "order_id": str(ids["crypto"])}
    for provider, body, outcome, error in (
        ("stripe", stripe, "processed", None),
        # an expired session names only itself
        (
            "stripe",
            json.dumps({"id": "evt_2", "data": {"object": {"id": "cs_2"}}}),
            "ignored",
            None,
        ),
        # as gateway_message_service._failed writes them
        ("nowpayments", json.dumps(ipn), "error", "IntegrityError"),
        ("stripe", "not json", "error", "WEBHOOK_SIGNATURE_INVALID: Invalid signature."),
        ("nowpayments", json.dumps({"payment_id": "9999"}), None, None),
        # a re-deposit NOWPayments added to the crypto payment: only its parent names it
        (
            "nowpayments",
            json.dumps({"payment_id": 9100, "parent_payment_id": 88001}),
            "processed",
            None,
        ),
    ):
        db(
            "INSERT INTO gateway_messages (provider, channel, body, body_sha256, body_bytes,"
            " outcome, error) VALUES (:p, 'payment', :b, 'h', length(:b), :o, :e)",
            p=provider,
            b=body,
            o=outcome,
            e=error,
        )
    r = (await _get(client, admin, "/payments/messages")).json()
    assert r["counts"] == {"handled": 3, "error": 1, "refused": 1, "unfinished": 1}
    by = {x["payment_key"]: x for x in r["rows"]}
    assert by["cs_1"]["payment_id"] == str(ids["card"])
    assert by["88001"]["payment_id"] == str(ids["crypto"]) and by["88001"]["kind"] == "error"
    assert by["cs_2"]["payment_id"] is not None
    assert by["9999"]["payment_id"] is None
    assert by["9100"]["payment_id"] == str(ids["crypto"])  # no payment here carries that id
    assert r["opens_body"] is True
    errs = (await _get(client, admin, "/payments/messages", kind="error")).json()
    assert errs["total"] == 1
    assert (await _get(client, admin, "/payments/messages", channel="x")).status_code == 422

    mid = by["cs_1"]["id"]
    body = await client.get(f"/api/v1/cc/payments/messages/{mid}", headers=admin)
    assert body.status_code == 200 and "evt_1" in body.json()["body"]
    assert db("SELECT entity_id FROM audit_log WHERE action = 'cc.gateway_message_viewed'") == [
        (mid,)
    ]


@pytest.mark.asyncio
async def test_payments_need_finance_and_the_body_needs_personal_and_bank_sight(client, db):
    await staff(client, db, "admin@x.com", admin=True)
    await _seed(client, db)
    db(
        "INSERT INTO gateway_messages (provider, channel, body, body_sha256, body_bytes)"
        " VALUES ('stripe', 'payment', '{}', 'h', 2)"
    )
    mid = str(db("SELECT id FROM gateway_messages")[0][0])
    fin, _ = await staff(client, db, "fin@x.com", roles=("finance",))
    assert (await _get(client, fin, "/payments")).status_code == 200
    assert (await _get(client, fin, f"/payments/messages/{mid}")).status_code == 200

    db("INSERT INTO staff_roles (key, name, name_ar, sort) VALUES ('fv', 'Fv', 'مالية', 99)")
    db("INSERT INTO staff_role_areas (role_key, area, access) VALUES ('fv', 'finance', 'view')")
    fv, _ = await staff(client, db, "fv@x.com", roles=("fv",))
    r = (await _get(client, fv, "/payments")).json()
    assert "Laila" not in str(r) and "CPX-REF-9" not in str(r)  # names and bank refs hidden
    assert (await _get(client, fv, "/payments/messages")).json()["opens_body"] is False
    assert (await _get(client, fv, f"/payments/messages/{mid}")).status_code == 403
    assert (await _get(client, fv, "/payments/export.csv")).status_code == 403

    cs, _ = await staff(client, db, "cs@x.com", roles=("customer_service",))
    for path in ("/payments", "/payments/messages"):
        assert (await _get(client, cs, path)).status_code == 403, path
