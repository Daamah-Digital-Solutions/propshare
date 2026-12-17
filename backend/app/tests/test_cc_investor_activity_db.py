"""S-11: an investor's file in the Control Center, the remaining tabs (P3-3)."""

from __future__ import annotations

import pytest

from app.tests.cc_helpers import staff


async def _register(client, db, email: str, name: str) -> object:
    r = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "Passw0rd!23", "full_name": name},
    )
    assert r.status_code == 201, r.text
    return db("SELECT id FROM users WHERE email = :e", e=email)[0][0]


async def _seed(client, db) -> dict:
    uid = await _register(client, db, "laila@family.com", "Laila Hassan")
    omar = await _register(client, db, "omar@family.com", "Omar Said")
    pid = db(
        "INSERT INTO properties (title, location, property_type, total_value, unit_price, slug)"
        " VALUES ('Marina Heights', 'Dubai', 'residential', 1000000, 100, 'marina') RETURNING id"
    )[0][0]
    # certificates: one valid, one replaced by it
    for number, status in (("CERT-2", "valid"), ("CERT-1", "superseded")):
        db(
            "INSERT INTO investment_certificates (number, verification_code, user_id, property_id,"
            " holder_name, holder_ref, property_title, units, ownership, unit_price, value,"
            " signature, status, issued_at) VALUES (:n, :v, :u, :p, 'Laila Hassan', 'H-1',"
            " 'Marina Heights', 5, '0.05%', 100, 500, 'sig', :s,"
            " now() - CASE WHEN :s = 'valid' THEN interval '1 day' ELSE interval '9 days' END)",
            n=number,
            v="V" + number,
            u=uid,
            p=pid,
            s=status,
        )
    # exits: a listing half sold, an LP request filled
    db(
        "INSERT INTO secondary_listings (seller_id, property_id, units_for_sale, units_remaining,"
        " price_per_unit, status) VALUES (:u, :p, 4, 2, 110, 'active')",
        u=uid,
        p=pid,
    )
    db(
        "INSERT INTO lp_exit_requests (seller_id, property_id, units, units_remaining,"
        " unit_price_snapshot, discount_pct_snapshot, fee_pct_snapshot, gross, lp_price,"
        " liquidity_fee, seller_net, status, expires_at, filled_at) VALUES (:u, :p, 1, 0, 100, 5,"
        " 2, 100, 95, 2, 93, 'filled', now() + interval '1 day', now())",
        u=uid,
        p=pid,
    )
    # wallet: a transfer received names its sender
    db("UPDATE wallets SET balance = 250 WHERE user_id = :u", u=uid)
    tr = db(
        "INSERT INTO transfers (reference, sender_id, recipient_id, recipient_email, asset, amount,"
        " fee, deliver_on, status, idempotency_key, delivered_at) VALUES ('TR-ABC', :o, :u,"
        " 'laila@family.com', 'balance', 50, 1, current_date, 'delivered', 'k1', now())"
        " RETURNING id",
        o=omar,
        u=uid,
    )[0][0]
    db(
        "INSERT INTO transactions (user_id, type, amount, description, status, source_type,"
        " source_id) VALUES (:u, 'transfer', 50, 'Transfer TR-ABC from Omar Said', 'completed',"
        " 'transfer', :t)",
        u=uid,
        t=tr,
    )
    # what she sent names whom she wrote to: a name, an email
    for words in ("Transfer TR-OUT to Bob Smith", "Transfer TR-M to sam@x.com"):
        db(
            "INSERT INTO transactions (user_id, type, amount, description, status, created_at)"
            " VALUES (:u, 'transfer', -10, :d, 'completed', now() - interval '1 day')",
            u=uid,
            d=words,
        )
    # a saved bank account used by one withdrawal; an older withdrawal to a deleted account
    bank = db(
        "INSERT INTO user_bank_accounts (user_id, account_holder, bank_name, iban, currency,"
        " is_default) VALUES (:u, 'Laila Hassan', 'Emirates NBD', 'AE070331234567890123456',"
        " 'AED', true) RETURNING id",
        u=uid,
    )[0][0]
    wd = db(
        "INSERT INTO withdrawals (user_id, amount, method, provider, fee, speed, status,"
        " reference, bank_account_id, destination, destination_label, transfer_reference,"
        " completed_at) VALUES (:u, 100, 'bank', 'manual', 0, 'standard', 'completed',"
        " 'WD-0001', :b, '{\"iban\": \"AE070331234567890123456\"}',"
        " 'Emirates NBD · ••••3456', 'FT2612345', now()) RETURNING id",
        u=uid,
        b=bank,
    )[0][0]
    db(
        "INSERT INTO withdrawals (user_id, amount, method, provider, fee, speed, status,"
        " reference, destination_label, created_at) VALUES (:u, 40, 'bank', 'manual', 0,"
        " 'standard', 'failed', 'WD-0000', 'Old Bank · ••••9999', now() - interval '30 days')",
        u=uid,
    )
    # support: one ticket of theirs, one of Omar's
    for who, no, subject in ((uid, "T-1", "My withdrawal is late"), (omar, "T-2", "Other")):
        db(
            "INSERT INTO support_tickets (ticket_no, kind, user_id, priority, status, subject,"
            " context, source) VALUES (:n, 'ticket', :u, 'normal', 'open', :s, '{}', 'web')",
            n=no,
            u=who,
            s=subject,
        )
    # a ticket written before she signed in: matched by her email
    db(
        "INSERT INTO support_tickets (ticket_no, kind, contact_email, priority, status, subject,"
        " context, source, created_at) VALUES ('T-3', 'ticket', 'Laila@Family.com', 'normal',"
        " 'open', 'Question', '{}', 'web', now() - interval '1 day')"
    )
    # a plan of hers: staff changing one of its payments in the admin panel
    plan = db(
        "INSERT INTO installment_plans (investor_id, property_id, units_total, unit_price,"
        " down_payment_pct, duration_months, fee_rate, management_fee_rate, status)"
        " VALUES (:u, :p, 4, 100, 25, 3, 4, 1, 'active') RETURNING id",
        u=uid,
        p=pid,
    )[0][0]
    pay = db(
        "INSERT INTO installment_payments (plan_id, seq, kind, due_date, base_amount,"
        " fee_amount, total_amount, vest_units, status) VALUES (:p, 0, 'downpayment',"
        " current_date + 5, 100, 4, 104, 1, 'scheduled') RETURNING id",
        p=plan,
    )[0][0]
    # audit: by them, about their withdrawal, about Omar only
    for actor, action, etype, eid in (
        (uid, "auth.login", "user", uid),
        (None, "withdrawal.completed", "withdrawal", wd),
        (omar, "auth.login", "user", omar),
        # the admin panel names its view, hyphenated; a transfer she received
        (None, "admin.user-bank-account.updated", "user-bank-account", bank),
        (None, "transfer.delivered", "transfer", tr),
        (None, "admin.installment-payment.updated", "installment-payment", pay),
    ):
        db(
            "INSERT INTO audit_log (actor_id, action, entity_type, entity_id)"
            " VALUES (:a, :x, :t, :e)",
            a=actor,
            x=action,
            t=etype,
            e=str(eid),
        )
    return {"uid": uid, "omar": omar, "bank": bank, "wd": wd}


def _tab(client, headers, uid, tab: str):
    return client.get(f"/api/v1/cc/investors/{uid}/{tab}", headers=headers)


@pytest.mark.asyncio
async def test_the_remaining_tabs_show_what_the_investor_did(client, db):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    ids = await _seed(client, db)
    uid = ids["uid"]

    async def tab(name: str) -> dict:
        r = await _tab(client, admin, uid, name)
        assert r.status_code == 200, (name, r.text)
        return r.json()

    c = await tab("certificates")
    assert c["valid"] == 1
    assert [x["number"] for x in c["certificates"]] == ["CERT-2", "CERT-1"]  # newest first

    e = await tab("exits")
    assert [(x["units"], x["sold"], x["status"]) for x in e["listings"]] == [(4, 2, "active")]
    lp = e["liquidity_requests"][0]
    assert (lp["filled"], lp["seller_net"], lp["status"]) == (1, "93.00", "filled")

    w = await tab("wallet")
    assert w["wallet"]["balance"] == "250.00" and w["total"] == 3
    assert w["entries"][0]["description"] == "Transfer TR-ABC from Omar Said"

    t = await tab("transfers")
    got = t["transfers"][0]
    assert (got["reference"], got["direction"], got["other"]["email"]) == (
        "TR-ABC",
        "received",
        "omar@family.com",
    )

    p = await tab("payouts")
    acct = p["bank_accounts"][0]
    assert (acct["withdrawals"], acct["default"], acct["currency"]) == (1, True, "AED")
    assert acct["number"] == "AE070331234567890123456"  # the admin sees bank details
    assert p["total"] == 2
    new, old = p["withdrawals"]
    # the trace: WD- -> the withdrawal -> the account it went to, with the bank's reference
    assert (new["reference"], new["account_id"], new["bank_reference"]) == (
        "WD-0001",
        str(ids["bank"]),
        "FT2612345",
    )
    assert new["account"].startswith("Emirates NBD · AE07")
    assert (old["reference"], old["account"]) == ("WD-0000", "Old Bank · ••••9999")

    s = await tab("support")
    assert [x["ticket_no"] for x in s["tickets"]] == ["T-1", "T-3"]
    assert (s["open"], s["total"]) == (2, 2)

    a = await tab("audit")
    assert a["total"] == 5
    assert {(x["action"], x["by_them"]) for x in a["rows"]} == {
        ("auth.login", True),
        ("withdrawal.completed", False),
        ("admin.user-bank-account.updated", False),
        ("transfer.delivered", False),
        ("admin.installment-payment.updated", False),
    }
    # a certificate's verification code opens the public check: not sent here
    assert "verification_code" not in str(c)
    r = await _tab(client, admin, uid, "taxes")
    assert r.status_code == 404
    r = await _tab(client, admin, "00000000-0000-0000-0000-000000000000", "wallet")
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_each_tab_asks_for_its_area_and_hides_what_the_role_does_not_see(client, db):
    """A role with the parties and finance areas but no personal or bank sight (none is seeded,
    so one is made); customer service opens parties and support but not finance."""
    db("INSERT INTO staff_roles (key, name, name_ar, sort) VALUES ('reader', 'Reader', 'قارئ', 99)")
    db(
        "INSERT INTO staff_role_areas (role_key, area, access) VALUES"
        " ('reader', 'parties', 'view'), ('reader', 'finance', 'view')"
    )
    reader, _ = await staff(client, db, "reader@x.com", roles=("reader",))
    cs, _ = await staff(client, db, "cs@x.com", roles=("customer_service",))
    ids = await _seed(client, db)
    uid = ids["uid"]

    w = (await _tab(client, reader, uid, "wallet")).json()
    assert [e["description"] for e in w["entries"]][0] == "Transfer TR-ABC from O••• S•••"
    assert {e["description"] for e in w["entries"][1:]} == {
        "Transfer TR-OUT to B••• S•••",
        "Transfer TR-M to s•••@x.com",
    }
    p = (await _tab(client, reader, uid, "payouts")).json()
    acct = p["bank_accounts"][0]
    assert acct["number"] == "••••3456" and acct["holder"] == "L••• H•••"
    assert "AE07" not in str(p)
    t = (await _tab(client, reader, uid, "transfers")).json()
    assert t["transfers"][0]["other"]["email"] == "o•••@family.com"

    for tab in ("support", "audit"):  # the reader opens neither
        r = await _tab(client, reader, uid, tab)
        assert r.status_code == 403, tab
    r = await _tab(client, cs, uid, "wallet")  # customer service does not open finance
    assert r.status_code == 403
    r = await _tab(client, cs, uid, "support")
    assert r.status_code == 200 and r.json()["tickets"][0]["ticket_no"] == "T-1"
