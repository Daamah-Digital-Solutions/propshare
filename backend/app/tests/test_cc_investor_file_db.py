"""S-11: an investor's file in the Control Center, first tabs (P3-2)."""

from __future__ import annotations

import pytest

from app.tests.cc_helpers import staff


def _property(db, title: str, slug: str, price: int = 100) -> object:
    return db(
        "INSERT INTO properties (title, location, property_type, total_value, unit_price, slug)"
        " VALUES (:t, 'Dubai', 'residential', 1000000, :u, :s) RETURNING id",
        t=title,
        s=slug,
        u=price,
    )[0][0]


async def _register(client, db, email: str, name: str) -> object:
    r = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "Passw0rd!23", "full_name": name},
    )
    assert r.status_code == 201, r.text
    return db("SELECT id FROM users WHERE email = :e", e=email)[0][0]


async def _seed(client, db) -> dict:
    r = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "laila@family.com",
            "password": "Passw0rd!23",
            "full_name": "Laila Hassan",
            "phone": "+971501234567",
        },
    )
    assert r.status_code == 201, r.text
    await client.post(
        "/api/v1/auth/register",
        json={"email": "omar@family.com", "password": "Passw0rd!23", "full_name": "Omar Said"},
    )
    uid = db("SELECT id FROM users WHERE email = 'laila@family.com'")[0][0]
    omar = db("SELECT id FROM users WHERE email = 'omar@family.com'")[0][0]
    db("UPDATE users SET country_of_residence = 'AE' WHERE id = :u", u=uid)
    db(
        "UPDATE kyc_verifications SET status = 'verified', verified_at = now(),"
        " id_number = 'P1234567' WHERE user_id = :u",
        u=uid,
    )
    a = _property(db, "Marina Heights", "marina", price=120)  # the price went up from 100
    b = _property(db, "Palm Villas", "palm")
    c = _property(db, "Creek Tower", "creek")
    db(
        "INSERT INTO investments (user_id, property_id, units, amount, status, confirmed_via,"
        " unit_price_snapshot, platform_fee_amount, total_charged, payment_reference,"
        " confirmed_at) VALUES"
        " (:u, :a, 5, 500, 'confirmed', 'card', 100, 10, 510, 'pi_123', now() - interval '2 days'),"
        " (:u, :a, 2, 200, 'pending', NULL, 100, 4, 204, NULL, NULL),"
        " (:u, :b, 3, 300, 'completed', 'wallet', 100, 6, 306, NULL, now() - interval '1 day')",
        u=uid,
        a=a,
        b=b,
    )
    # the Palm Villas units went to Omar by a transfer both ledger rows point at
    tr = db(
        "INSERT INTO transfers (reference, sender_id, recipient_id, recipient_email,"
        " recipient_name, asset, property_id, units, amount, deliver_on, status,"
        " idempotency_key) VALUES ('TR-1', :u, :o, 'omar@family.com', 'Omar Said', 'units',"
        " :b, 3, 300, current_date, 'delivered', 'k-tr') RETURNING id",
        u=uid,
        o=omar,
        b=b,
    )[0][0]
    db(
        "INSERT INTO ownership_ledger (user_id, property_id, units, unit_price, reason, ref_id)"
        " VALUES (:u, :a, 5, 100, 'purchase', NULL), (:u, :b, 3, 100, 'purchase', NULL),"
        " (:u, :b, -3, 100, 'transfer_out', :t), (:o, :b, 3, 100, 'transfer_in', :t),"
        " (:u, :a, 1, 120, 'reinvest', NULL)",
        u=uid,
        o=omar,
        a=a,
        b=b,
        t=tr,
    )
    # a broker brought her
    broker = await _register(client, db, "broker@family.com", "Karim Nabil")
    db("INSERT INTO broker_referrals (broker_id, client_id) VALUES (:b, :c)", b=broker, c=uid)
    plan = db(
        "INSERT INTO installment_plans (investor_id, property_id, units_total, unit_price,"
        " down_payment_pct, duration_months, fee_rate, management_fee_rate, status)"
        " VALUES (:u, :c, 4, 100, 25, 3, 4, 1, 'active') RETURNING id",
        u=uid,
        c=c,
    )[0][0]
    for seq, kind, due, status in (
        (0, "downpayment", "current_date - 60", "paid"),
        (1, "installment", "current_date - 30", "paid"),
        (2, "installment", "current_date - 1", "scheduled"),  # late: due yesterday, unpaid
        (3, "final", "current_date + 30", "scheduled"),
    ):
        db(
            "INSERT INTO installment_payments (plan_id, seq, kind, due_date, base_amount,"
            f" fee_amount, total_amount, vest_units, status, paid_at) VALUES (:p, :s, :k, {due},"
            " 100, 4, 104, 1, :st, CASE WHEN :st = 'paid' THEN now() END)",
            p=plan,
            s=seq,
            k=kind,
            st=status,
        )
    # a checkout that expired: its unpaid payment was cancelled, it owes nothing
    gone = db(
        "INSERT INTO installment_plans (investor_id, property_id, units_total, unit_price,"
        " down_payment_pct, duration_months, fee_rate, management_fee_rate, status)"
        " VALUES (:u, :c, 2, 100, 25, 3, 4, 1, 'expired') RETURNING id",
        u=uid,
        c=c,
    )[0][0]
    db(
        "INSERT INTO installment_payments (plan_id, seq, kind, due_date, base_amount, fee_amount,"
        " total_amount, vest_units, status) VALUES (:p, 0, 'downpayment', current_date - 90, 50,"
        " 2, 52, 1, 'cancelled')",
        p=gone,
    )
    for status, net, key in (("completed", 12.5, "2026-10"),):
        d = db(
            "INSERT INTO distributions (property_id, period_key, period_start, period_end,"
            " gross_pool, status) VALUES (:a, :k, current_date - 30, current_date - 1, 100, :s)"
            " RETURNING id",
            a=a,
            k=key,
            s=status,
        )[0][0]
        db(
            "INSERT INTO distribution_items (distribution_id, user_id, units, gross_amount,"
            " management_fee, net_amount) VALUES (:d, :u, 5, :g, 1, :n)",
            d=d,
            u=uid,
            g=net + 1,
            n=net,
        )
    return {"user": uid, "omar": omar, "a": a, "b": b, "c": c, "plan": plan}


def _get(client, headers, uid, tab: str = ""):
    return client.get(f"/api/v1/cc/investors/{uid}{'/' + tab if tab else ''}", headers=headers)


@pytest.mark.asyncio
async def test_the_file_shows_what_the_investor_has(client, db):
    fin, _ = await staff(client, db, "fin@x.com", roles=("finance",))
    ids = await _seed(client, db)
    uid = ids["user"]

    o = (await _get(client, fin, uid)).json()
    assert (o["name"], o["email"], o["phone"], o["country"]) == (
        "Laila Hassan",
        "laila@family.com",
        "+971501234567",
        "AE",
    )
    assert o["kyc"]["status"] == "verified" and "P1234567" not in str(o)
    assert o["broker"]["email"] == "broker@family.com" and o["staff"] is False
    # invested: direct 800 + the plan she started 400 + reinvested 120 (data dictionary, K-03)
    assert o["figures"] == {
        "purchases": 2,
        "properties_bought": 3,
        "invested": "1320.00",
        "plans": 1,
        "properties_held": 1,
        "units_held": 6,
        "returns_paid": "12.50",
    }

    inv = (await _get(client, fin, uid, "investments")).json()
    summary = inv["summary"]
    assert (summary["invested"], summary["direct"], summary["charged"]) == (
        "1320.00",
        "800.00",
        "816.00",
    )
    assert (summary["plans"], summary["reinvested"]) == ("400.00", "120.00")
    assert [p["title"] for p in summary["properties"]] == [
        "Marina Heights",
        "Creek Tower",
        "Palm Villas",
    ]
    assert len(inv["purchases"]) == 3
    card = next(p for p in inv["purchases"] if p["channel"] == "card")
    assert (card["units"], card["unit_price"], card["value"], card["platform_fee"]) == (
        5,
        "100.00",
        "500.00",
        "10.00",
    )
    assert card["charged"] == "510.00" and card["reference"] == "pi_123"
    pending = next(p for p in inv["purchases"] if p["status"] == "pending")
    assert pending["went_through"] is False

    h = (await _get(client, fin, uid, "holdings")).json()
    assert h["positions"] == [
        {
            "property_id": str(ids["a"]),
            "title": "Marina Heights",
            "test": False,
            "units": 6,
            "unit_price": "120.00",
            "value": "720.00",
        }
    ]
    assert h["value"] == "720.00" and len(h["movements"]) == h["movements_total"] == 4
    assert {m["reason"] for m in h["movements"]} == {"purchase", "transfer_out", "reinvest"}
    sent = next(m for m in h["movements"] if m["reason"] == "transfer_out")
    assert sent["counterparty"] == "Omar Said"

    plans = (await _get(client, fin, uid, "installments")).json()["plans"]
    p, expired = sorted(plans, key=lambda x: x["status"] != "active")
    assert expired["status"] == "expired"
    assert (expired["late"], expired["remaining"], expired["next_due"]) == (0, "0.00", None)
    assert not any(s["late"] for s in expired["schedule"])
    assert p["property_title"] == "Creek Tower" and p["status"] == "active"
    assert p["down_payment"]["status"] == "paid" and p["down_payment"]["pct"] == 25
    assert (p["paid"], p["remaining"], p["installments_left"]) == ("200.00", "200.00", 2)
    assert (p["late"], p["late_amount"]) == (1, "104.00")
    assert [s["late"] for s in p["schedule"]] == [False, False, True, False]

    r = (await _get(client, fin, uid, "returns")).json()
    assert r["paid"] == "12.50" and "due" not in r
    assert [(x["period"], x["paid"]) for x in r["lines"]] == [("2026-10", True)]


@pytest.mark.asyncio
async def test_a_plan_taken_over_is_marked_and_a_staff_account_says_so(client, db):
    admin, admin_id = await staff(client, db, "admin@x.com", admin=True)
    ids = await _seed(client, db)
    # Omar took Laila's plan over a week ago; the payments before that were hers
    db(
        "UPDATE installment_plans SET investor_id = :o, holder_since = now() - interval '7 days',"
        " entry_price = 110 WHERE id = :p",
        o=ids["omar"],
        p=ids["plan"],
    )
    db(
        "UPDATE installment_payments SET paid_at = now() - interval '30 days'"
        " WHERE plan_id = :p AND status = 'paid'",
        p=ids["plan"],
    )
    (p,) = (await _get(client, admin, ids["omar"], "installments")).json()["plans"]
    assert p["taken_over_at"] is not None and p["entry_price"] == "110.00"
    assert [s["by_previous_holder"] for s in p["schedule"]] == [True, True, False, False]
    # not a plan Omar started; Laila started it: still her purchase, though Omar holds it now
    assert (await _get(client, admin, ids["omar"])).json()["figures"]["plans"] == 0
    assert (await _get(client, admin, ids["user"])).json()["figures"]["plans"] == 1

    o = (await _get(client, admin, admin_id)).json()
    assert o["staff"] is True and o["investor"] is False


@pytest.mark.asyncio
async def test_the_file_is_hidden_and_refused_by_role(client, db):
    """A role with the parties area but not personal data (none is seeded, so one is made)
    sees the file with names and contact masked, the counterparty of a transfer included."""
    db(
        "INSERT INTO staff_roles (key, name, name_ar, sort)"
        " VALUES ('reader', 'Reader', 'قارئ', 99);"
        " INSERT INTO staff_role_areas (role_key, area, access)"
        " VALUES ('reader', 'parties', 'view')"
    )
    reader, _ = await staff(client, db, "reader@x.com", roles=("reader",))
    exe, _ = await staff(client, db, "exe@x.com", roles=("executive",))
    ids = await _seed(client, db)
    uid = ids["user"]

    o = (await _get(client, reader, uid)).json()
    assert (o["name"], o["email"], o["phone"]) == ("L••• H•••", "l•••@family.com", "•••567")
    assert o["broker"]["email"] == "b•••@family.com" and o["broker"]["name"] == "K••• N•••"
    moves = (await _get(client, reader, uid, "holdings")).json()["movements"]
    shown = [m["counterparty"] for m in moves if m["counterparty"]]
    assert shown == ["O••• S•••"]

    for tab in ("", "investments", "holdings", "installments", "returns"):
        r = await _get(client, exe, uid, tab)
        assert r.status_code == 403, tab
    r = await _get(client, reader, uid, "secrets")
    assert r.status_code == 404
    for bad in ("not-an-id", "00000000-0000-0000-0000-000000000000"):
        r = await _get(client, reader, bad)
        assert r.status_code == 404 and r.json()["error"]["code"] == "CC_NOT_FOUND"
