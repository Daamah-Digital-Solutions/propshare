"""S-12: an investor's statements downloaded by staff from the investor file (P3-4)."""

from __future__ import annotations

import csv
import datetime as dt
import io

import pytest

from app.tests.cc_helpers import staff


async def _seed(client, db) -> dict:
    r = await client.post(
        "/api/v1/auth/register",
        json={"email": "laila@family.com", "password": "Passw0rd!23", "full_name": "Laila Hassan"},
    )
    assert r.status_code == 201, r.text
    uid = db("SELECT id FROM users WHERE email = 'laila@family.com'")[0][0]
    pid = db(
        "INSERT INTO properties (title, location, property_type, total_value, unit_price, slug)"
        " VALUES ('Creek Tower', 'Dubai', 'residential', 1000000, 100, 'creek') RETURNING id"
    )[0][0]
    plan = db(
        "INSERT INTO installment_plans (investor_id, property_id, units_total, unit_price,"
        " down_payment_pct, duration_months, fee_rate, management_fee_rate, status)"
        " VALUES (:u, :p, 4, 100, 25, 3, 4, 1, 'active') RETURNING id",
        u=uid,
        p=pid,
    )[0][0]
    db(
        "INSERT INTO installment_payments (plan_id, seq, kind, due_date, base_amount,"
        " fee_amount, total_amount, vest_units, status, paid_at) VALUES (:p, 0, 'downpayment',"
        " current_date - 10, 100, 4, 104, 1, 'paid', now())",
        p=plan,
    )
    bank = db(
        "INSERT INTO user_bank_accounts (user_id, account_holder, bank_name, iban, currency)"
        " VALUES (:u, 'Laila Hassan', 'Emirates NBD', 'AE070331234567890123456', 'AED')"
        " RETURNING id",
        u=uid,
    )[0][0]
    for ref, when in (("WD-0002", "now()"), ("WD-0001", "now() - interval '400 days'")):
        db(
            "INSERT INTO withdrawals (user_id, amount, method, provider, fee, speed, status,"
            " reference, bank_account_id, destination, transfer_reference, created_at)"
            " VALUES (:u, 100, 'bank', 'manual', 0, 'standard', 'completed', :r, :b,"
            f" '{{\"iban\": \"AE070331234567890123456\"}}', 'FT1', {when})",
            u=uid,
            r=ref,
            b=bank,
        )
    return {"uid": uid, "plan": plan}


def _get(client, headers, uid, kind: str, **params):
    return client.get(
        f"/api/v1/cc/investors/{uid}/statements/{kind}", headers=headers, params=params
    )


@pytest.mark.asyncio
async def test_staff_download_the_investors_own_statements_and_each_is_logged(client, db):
    fin, fin_id = await staff(client, db, "fin@x.com", roles=("finance",))
    db(
        "UPDATE staff_role_areas SET can_export = true"
        " WHERE role_key = 'finance' AND access <> 'none'"
    )
    ids = await _seed(client, db)
    uid = ids["uid"]
    today = dt.date.today()
    period = {"start": (today - dt.timedelta(days=30)).isoformat(), "end": today.isoformat()}

    r = await _get(client, fin, uid, "wallet", format="pdf", **period)
    assert r.status_code == 200, r.text
    assert r.content.startswith(b"%PDF") and r.headers["cache-control"] == "no-store"
    r = await _get(client, fin, uid, "units", format="xlsx", **period)
    assert r.status_code == 200 and r.content.startswith(b"PK")
    r = await _get(client, fin, uid, "installments", format="pdf", plan_id=str(ids["plan"]))
    assert r.status_code == 200 and r.content.startswith(b"%PDF")

    r = await _get(client, fin, uid, "withdrawals", format="csv", **period)
    assert r.status_code == 200, r.text
    lines = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"))))
    assert lines[0][1] == f"Withdrawals statement: Laila Hassan ({uid})"
    assert lines[4] == ["Rows", "1"]  # the older one is outside the period
    row = lines[8]
    assert row[0] == "WD-0002" and row[6].startswith("Emirates NBD · AE07") and row[7] == "FT1"

    logged = db(
        "SELECT action, entity_id, after->>'statement', actor_id FROM audit_log"
        " WHERE action IN ('cc.statement', 'cc.export') ORDER BY created_at, id"
    )
    assert [(a, e, k) for a, e, k, _ in logged] == [
        ("cc.statement", str(uid), "wallet"),
        ("cc.statement", str(uid), "units"),
        ("cc.statement", str(uid), "installments"),
        ("cc.statement", str(uid), "withdrawals"),
    ]
    assert {who for *_, who in logged} == {fin_id}

    # another investor's plan cannot come through this investor's file, and is not logged
    r = await client.post(
        "/api/v1/auth/register",
        json={"email": "omar@family.com", "password": "Passw0rd!23", "full_name": "Omar Said"},
    )
    omar = db("SELECT id FROM users WHERE email = 'omar@family.com'")[0][0]
    other = db(
        "INSERT INTO installment_plans (investor_id, property_id, units_total, unit_price,"
        " down_payment_pct, duration_months, fee_rate, management_fee_rate, status)"
        " SELECT :o, property_id, 2, 100, 25, 3, 4, 1, 'active' FROM installment_plans"
        " WHERE id = :p RETURNING id",
        o=omar,
        p=ids["plan"],
    )[0][0]
    r = await _get(client, fin, uid, "installments", format="pdf", plan_id=str(other))
    assert r.status_code == 404
    assert db("SELECT count(*) FROM audit_log WHERE action = 'cc.statement'")[0][0] == 4


@pytest.mark.asyncio
async def test_a_statement_needs_the_download_right_the_area_and_personal_sight(client, db):
    ids = await _seed(client, db)
    uid = ids["uid"]
    today = dt.date.today().isoformat()
    # customer service: parties and support, no finance; give it the parties download right
    cs, _ = await staff(client, db, "cs@x.com", roles=("customer_service",))
    db(
        "UPDATE staff_role_areas SET can_export = true"
        " WHERE role_key = 'customer_service' AND area = 'parties'"
    )
    r = await _get(client, cs, uid, "units", format="pdf", start=today, end=today)
    assert r.status_code == 200, r.text
    r = await _get(client, cs, uid, "wallet", format="pdf", start=today, end=today)
    assert r.status_code == 403  # the wallet is finance's

    # finance without the download right on parties (as seeded)
    fin, _ = await staff(client, db, "fin@x.com", roles=("finance",))
    r = await _get(client, fin, uid, "wallet", format="pdf", start=today, end=today)
    assert r.status_code == 403

    # a role that opens and downloads but sees personal data hidden
    db("INSERT INTO staff_roles (key, name, name_ar, sort) VALUES ('reader', 'Reader', 'قارئ', 99)")
    db(
        "INSERT INTO staff_role_areas (role_key, area, access, can_export)"
        " VALUES ('reader', 'parties', 'view', true)"
    )
    reader, _ = await staff(client, db, "reader@x.com", roles=("reader",))
    r = await _get(client, reader, uid, "units", format="pdf", start=today, end=today)
    assert r.status_code == 403 and r.json()["error"]["details"]["needs"] == "personal"
    # each refused statement left a trace: the wallet for customer service and for finance
    # (no download right), and the one hidden from the reader
    refused = db(
        "SELECT after ->> 'statement', after ->> 'area' FROM audit_log"
        " WHERE action = 'cc.export_refused' ORDER BY created_at"
    )
    assert [tuple(x) for x in refused] == [("wallet", None), (None, "parties"), ("units", None)]

    # bad asks
    r = await _get(client, cs, uid, "units", format="csv", start=today, end=today)
    assert r.status_code == 422
    r = await _get(client, cs, uid, "units", format="pdf")
    assert r.status_code == 422
    r = await _get(client, cs, uid, "installments", format="pdf", plan_id="nope")
    assert r.status_code == 422
    r = await _get(
        client,
        cs,
        uid,
        "installments",
        format="pdf",
        plan_id="00000000-0000-0000-0000-000000000000",
    )
    assert r.status_code == 404
    r = await _get(client, cs, uid, "taxes", format="pdf")
    assert r.status_code == 404
    assert db("SELECT count(*) FROM audit_log WHERE action = 'cc.statement'") == [(1,)]
