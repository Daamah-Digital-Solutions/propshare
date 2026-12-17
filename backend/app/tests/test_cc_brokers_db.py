"""S-24 / S-25 / S-26: brokers, their referrals and commissions in the Control Center (P3-7)."""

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


async def _get(client, headers, path, **params):
    return await client.get(f"/api/v1/cc{path}", headers=headers, params=params)


async def _seed(client, db) -> dict:
    sara = await _register(client, db, "sara@broker.com", "Sara Broker")
    db("INSERT INTO user_roles (user_id, role) VALUES (:u, 'broker')", u=sara)
    code = db(
        "INSERT INTO broker_codes (broker_id, code) VALUES (:b, 'SARA2026') RETURNING id", b=sara
    )[0][0]
    laila = await _register(client, db, "laila@inv.com", "Laila Hassan")
    omar = await _register(client, db, "omar@inv.com", "Omar Said")
    prop = db(
        "INSERT INTO properties (title, location, property_type, total_value, unit_price, slug,"
        " status, total_units, available_units) VALUES ('Marina Heights', 'Dubai',"
        " 'residential', 10000, 100, 'marina', 'active', 100, 90) RETURNING id"
    )[0][0]
    refs = {}
    for who in (laila, omar):
        refs[who] = db(
            "INSERT INTO broker_referrals (broker_id, client_id, code_id) VALUES (:b, :c, :k)"
            " RETURNING id",
            b=sara,
            c=who,
            k=code,
        )[0][0]
    inv = db(
        "INSERT INTO investments (user_id, property_id, units, amount, status) VALUES"
        " (:u, :p, 10, 1000, 'confirmed') RETURNING id",
        u=laila,
        p=prop,
    )[0][0]
    plan = db(
        "INSERT INTO installment_plans (investor_id, property_id, units_total, unit_price,"
        " down_payment_pct, duration_months, fee_rate, management_fee_rate, status)"
        " VALUES (:o, :p, 4, 100, 25, 3, 4, 1, 'active') RETURNING id",
        o=laila,
        p=prop,
    )[0][0]
    pay = db(
        "INSERT INTO installment_payments (plan_id, seq, kind, due_date, base_amount,"
        " fee_amount, total_amount, vest_units, status) VALUES (:p, 0, 'installment',"
        " current_date, 100, 4, 104, 1, 'paid') RETURNING id",
        p=plan,
    )[0][0]
    for event_type, event, basis, amount in (
        ("investment", inv, 1000, 20),
        ("installment_payment", pay, 100, 2),
    ):
        db(
            "INSERT INTO broker_commissions (broker_id, client_id, referral_id,"
            " revenue_event_type, revenue_event_id, revenue_amount, commission_rate,"
            " commission_amount, status, approved_at, paid_at) VALUES (:b, :c, :r, :t, :e, :v,"
            " 2, :a, 'paid', now(), now())",
            b=sara,
            c=laila,
            r=refs[laila],
            t=event_type,
            e=event,
            v=basis,
            a=amount,
        )
    db(
        "INSERT INTO broker_leads (broker_id, kind, status, name, email) VALUES"
        " (:b, 'client', 'invited', 'Nadia Karam', 'nadia@x.com'),"
        " (:b, 'client', 'joined', 'Laila Hassan', 'laila@inv.com'),"
        " (:b, 'property', 'listed', 'Marina Heights', NULL),"
        " (:b, 'project', 'new', 'Creek Phase 2', NULL),"
        " (:b, 'client', 'cancelled', 'Hadi Old', 'hadi@x.com')",
        b=sara,
    )
    # Omar bought on a 0% rate: a dealing without a commission
    db(
        "INSERT INTO investments (user_id, property_id, units, amount, status) VALUES"
        " (:u, :p, 3, 300, 'confirmed')",
        u=omar,
        p=prop,
    )
    # a test client's referral and commission are left out unless asked for
    tess = await _register(client, db, "tess@test.com", "Tess Test")
    db("UPDATE users SET is_test = true WHERE id = :u", u=tess)
    tref = db(
        "INSERT INTO broker_referrals (broker_id, client_id, code_id) VALUES (:b, :c, :k)"
        " RETURNING id",
        b=sara,
        c=tess,
        k=code,
    )[0][0]
    tinv = db(
        "INSERT INTO investments (user_id, property_id, units, amount, status) VALUES"
        " (:u, :p, 2, 250, 'confirmed') RETURNING id",
        u=tess,
        p=prop,
    )[0][0]
    db(
        "INSERT INTO broker_commissions (broker_id, client_id, referral_id, revenue_event_type,"
        " revenue_event_id, revenue_amount, commission_rate, commission_amount, status,"
        " approved_at, paid_at) VALUES (:b, :c, :r, 'investment', :e, 250, 2, 5, 'paid', now(),"
        " now())",
        b=sara,
        c=tess,
        r=tref,
        e=tinv,
    )
    db(
        "INSERT INTO withdrawals (user_id, amount, method, provider, status, reference,"
        " destination_label, transfer_reference, completed_at) VALUES (:u, 15, 'bank',"
        " 'stripe', 'completed', 'WD-B1', 'Bank 1234', 'TRF-9', now())",
        u=sara,
    )
    db(
        "INSERT INTO withdrawals (user_id, amount, method, provider, status, reference)"
        " VALUES (:u, 5, 'bank', 'stripe', 'pending_review', 'WD-B2')",
        u=sara,
    )
    return {"sara": sara, "laila": laila, "omar": omar, "prop": prop}


@pytest.mark.asyncio
async def test_a_broker_file_splits_referrals_and_follows_each_commission(client, db):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    ids = await _seed(client, db)
    sara = str(ids["sara"])

    lst = (await _get(client, admin, "/brokers")).json()
    assert lst["total"] == len(lst["rows"]) == 1
    assert lst["referrals"] == {"investors": 2, "properties": 2}
    assert lst["commissions"] == {"accrued": "0.00", "approved": "0.00", "paid": "22.00"}
    row = lst["rows"][0]
    assert (row["name"], row["codes"], row["invited"], row["role"]) == (
        "Sara Broker",
        ["SARA2026"],
        1,
        True,
    )

    f = (await _get(client, admin, f"/brokers/{sara}")).json()
    assert (f["investors"], f["properties"], f["commission_count"]) == (2, 2, 2)
    assert (f["basis"], f["remaining"]) == ("1100.00", "0.00")
    assert f["settlement"] == {
        "wallet_balance": "0.00",
        "withdrawn": "15.00",
        "withdrawals": 1,
        "in_progress": "5.00",
        "withdrawals_in_progress": 1,
    }
    assert (f["invited"], f["cancelled_invitations"]) == (1, 1)

    r = (await _get(client, admin, f"/brokers/{sara}/referrals")).json()
    by = {x["client"]["name"]: x for x in r["investors"]}
    # a purchase of 1000 and a plan of 4 x 100
    assert (by["Laila Hassan"]["state"], by["Laila Hassan"]["operations"]) == ("dealt", 2)
    assert by["Laila Hassan"]["operations_value"] == "1400.00"
    assert (by["Omar Said"]["state"], by["Omar Said"]["commission"]) == ("dealt", "0.00")
    assert "Tess Test" not in by and r["investors_total"] == 2
    assert [x["name"] for x in r["invited"]] == ["Nadia Karam"] and r["invited_total"] == 1
    assert [x["name"] for x in r["cancelled"]] == ["Hadi Old"]
    assert sorted(x["kind"] for x in r["properties"]) == ["project", "property"]

    c = (await _get(client, admin, f"/brokers/{sara}/commissions")).json()
    assert c["total"] == 2 and c["rows"][0]["rate"] == "2"
    assert {x["event"]: x["property"] for x in c["rows"]} == {
        "investment": "Marina Heights",
        "installment_payment": "Marina Heights",
    }
    paid = (await _get(client, admin, f"/brokers/{sara}/commissions", state="paid")).json()
    assert paid["total"] == 2
    accrued = (await _get(client, admin, f"/brokers/{sara}/commissions", state="accrued")).json()
    assert accrued["total"] == 0
    bad = await _get(client, admin, f"/brokers/{sara}/commissions", state="lost")
    assert bad.status_code == 422
    # the file follows the list's period: nothing was made in 2020, the wallet stands as now
    old = {"start": "2020-01-01", "end": "2020-12-31"}
    f20 = (await _get(client, admin, f"/brokers/{sara}", **old)).json()
    assert (f20["investors"], f20["properties"], f20["commission_count"]) == (0, 0, 0)
    assert f20["settlement"] == f["settlement"] and "2020-01-01" in f20["scope"]
    assert (await _get(client, admin, f"/brokers/{sara}/commissions", **old)).json()["total"] == 0
    r20 = (await _get(client, admin, f"/brokers/{sara}/referrals", **old)).json()
    assert r20["investors_total"] == 0

    # the statement: referrals, commissions and the withdrawal with its bank reference
    s = await _get(client, admin, f"/brokers/{sara}/statement.csv")
    assert s.status_code == 200, s.text
    text = s.content.decode("utf-8-sig")
    assert "Sara Broker" in text.splitlines()[0]
    for word in ("Investor referral", "Property referral", "Invited client", "TRF-9", "WD-B1"):
        assert word in text, word
    a = await _get(client, admin, "/brokers/export.csv")
    assert a.status_code == 200
    assert "SARA2026" in a.content.decode("utf-8-sig")
    # test data on request; a period
    t = (await _get(client, admin, "/brokers", include_test="true")).json()
    assert (t["referrals"]["investors"], t["commissions"]["paid"]) == (3, "27.00")
    # the file follows the list's choice
    tf = (await _get(client, admin, f"/brokers/{sara}", include_test="true")).json()
    assert tf["investors"] == 3
    tr = (await _get(client, admin, f"/brokers/{sara}/referrals", include_test="true")).json()
    assert "Tess Test" in str(tr)
    old = (await _get(client, admin, "/brokers", start="2000-01-01", end="2000-01-31")).json()
    assert (old["referrals"]["investors"], old["commissions"]["paid"]) == (0, "0.00")
    bad = await _get(client, admin, "/brokers", start="2000-02-01", end="2000-01-01")
    assert bad.status_code == 422
    logged = db(
        "SELECT after ->> 'list' FROM audit_log WHERE action = 'cc.export' ORDER BY created_at"
    )
    assert [x for (x,) in logged] == ["broker_statement", "brokers"]

    # an investor is not a broker; a bad id is not found
    for path in (f"/brokers/{ids['omar']}", "/brokers/nope"):
        assert (await _get(client, admin, path)).status_code == 404, path


@pytest.mark.asyncio
async def test_brokers_hide_people_from_a_role_without_personal_data_and_need_the_area(client, db):
    await staff(client, db, "admin@x.com", admin=True)
    ids = await _seed(client, db)
    sara = str(ids["sara"])
    db(
        "INSERT INTO staff_roles (key, name, name_ar, sort) VALUES ('parties_reader', 'Reader',"
        " 'قارئ', 99)"
    )
    db(
        "INSERT INTO staff_role_areas (role_key, area, access)"
        " VALUES ('parties_reader', 'parties', 'view')"
    )
    reader, _ = await staff(client, db, "reader@x.com", roles=("parties_reader",))
    # no finance view: no wallet or withdrawal figure
    assert (await _get(client, reader, f"/brokers/{sara}")).json()["settlement"] is None
    row = (await _get(client, reader, "/brokers")).json()["rows"][0]
    assert "Sara" not in (row["name"] or "") and "sara@" not in (row["email"] or "")
    r = (await _get(client, reader, f"/brokers/{sara}/referrals")).json()
    assert all("Laila" not in (x["client"]["name"] or "") for x in r["investors"])
    assert all("Nadia" not in (x["name"] or "") for x in r["invited"])
    # no download right on parties or finance
    for path in (f"/brokers/{sara}/statement.csv", "/brokers/export.csv"):
        assert (await _get(client, reader, path)).status_code == 403, path
    # finance downloads with its own right
    fin, _ = await staff(client, db, "fin@x.com", roles=("finance",))
    db(
        "UPDATE staff_role_areas SET can_export = true"
        " WHERE role_key = 'finance' AND area = 'finance'"
    )
    assert (await _get(client, fin, f"/brokers/{sara}/statement.csv")).status_code == 200
    # a parties exporter without finance: the statement leaves the withdrawals out
    db("UPDATE staff_role_areas SET can_export = true WHERE role_key = 'parties_reader'")
    s = await _get(client, reader, f"/brokers/{sara}/statement.csv")
    assert s.status_code == 200
    assert "WD-B1" not in s.content.decode("utf-8-sig")
    # a role without the parties area
    db(
        "INSERT INTO staff_roles (key, name, name_ar, sort) VALUES ('props_only', 'Props',"
        " 'عقارات', 98)"
    )
    db(
        "INSERT INTO staff_role_areas (role_key, area, access)"
        " VALUES ('props_only', 'properties', 'view')"
    )
    props, _ = await staff(client, db, "props@x.com", roles=("props_only",))
    for path in ("/brokers", f"/brokers/{sara}", f"/brokers/{sara}/commissions"):
        assert (await _get(client, props, path)).status_code == 403, path
