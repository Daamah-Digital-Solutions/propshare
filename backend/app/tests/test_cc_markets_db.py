"""S-27 … S-31: the secondary market, the liquidity market and the providers (P3-8)."""

from __future__ import annotations

import datetime as dt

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


def _property(db, title: str, slug: str) -> object:
    return db(
        "INSERT INTO properties (title, location, property_type, total_value, unit_price, slug,"
        " status, total_units, available_units) VALUES (:t, 'Dubai', 'residential', 10000, 100,"
        " :s, 'active', 100, 50) RETURNING id",
        t=title,
        s=slug,
    )[0][0]


def _units(db, user, prop, units, reason="purchase", source=None):
    db(
        "INSERT INTO ownership_ledger (user_id, property_id, units, unit_price, reason,"
        " source_type, source_id) VALUES (:u, :p, :n, 100, :r, :st, :si)",
        u=user,
        p=prop,
        n=units,
        r=reason,
        st=source and "secondary_trade",
        si=source,
    )


async def _seed(client, db) -> dict:
    laila = await _register(client, db, "laila@inv.com", "Laila Hassan")
    omar = await _register(client, db, "omar@inv.com", "Omar Said")
    nour = await _register(client, db, "nour@inv.com", "Nour Adel")
    lina = await _register(client, db, "lina@lp.com", "Lina Provider")
    db("INSERT INTO user_roles (user_id, role) VALUES (:u, 'liquidity_provider')", u=lina)
    marina = _property(db, "Marina Heights", "marina")
    creek = _property(db, "Creek Tower", "creek")
    _units(db, laila, marina, 10)
    _units(db, nour, creek, 4)
    # Laila offers 6 units; Omar buys 4 (a partial fill), she keeps 6 in all
    offer = db(
        "INSERT INTO secondary_listings (seller_id, property_id, units_for_sale,"
        " units_remaining, price_per_unit, status, created_at) VALUES (:s, :p, 6, 2, 110,"
        " 'active', now() - interval '10 hours') RETURNING id",
        s=laila,
        p=marina,
    )[0][0]
    trade = db(
        "INSERT INTO secondary_trades (listing_id, property_id, seller_id, buyer_id, units,"
        " price_per_unit, gross, resale_fee, total_charged, seller_fee) VALUES (:l, :p, :s,"
        " :b, 4, 110, 440, 8.80, 448.80, 4.40) RETURNING id",
        l=offer,
        p=marina,
        s=laila,
        b=omar,
    )[0][0]
    _units(db, laila, marina, -4, "secondary_sale", trade)
    _units(db, omar, marina, 4, "secondary_purchase", trade)
    for user, kind, amount in ((omar, "investment", 440), (laila, "secondary_sale", 440)):
        db(
            "INSERT INTO transactions (user_id, type, amount, status, reference_id, source_type,"
            " source_id) VALUES (:u, :t, :a, 'completed', :r, 'secondary_trade', :s)",
            u=user,
            t=kind,
            a=amount,
            r=offer,
            s=trade,
        )
    # Nour's offer is cancelled
    db(
        "INSERT INTO secondary_listings (seller_id, property_id, units_for_sale,"
        " units_remaining, price_per_unit, status, cancelled_at) VALUES (:s, :p, 2, 2, 100,"
        " 'cancelled', now())",
        s=nour,
        p=creek,
    )
    # the liquidity market: one request filled by Lina, one open
    filled = db(
        "INSERT INTO lp_exit_requests (seller_id, property_id, units, units_remaining,"
        " unit_price_snapshot, discount_pct_snapshot, fee_pct_snapshot, gross, lp_price,"
        " liquidity_fee, seller_net, status, expires_at, filled_at, created_at) VALUES (:u, :p,"
        " 2, 0, 100, 5, 2, 200, 95, 4, 186, 'filled', now() + interval '1 day', now(),"
        " now() - interval '2 hours') RETURNING id",
        u=nour,
        p=creek,
    )[0][0]
    db(
        "INSERT INTO lp_positions (lp_user_id, classification, principal_amount, status,"
        " property_id, units, exit_request_id, unit_price_snapshot, discount_pct, liquidity_fee)"
        " VALUES (:u, 'active', 190, 'active', :p, 2, :r, 100, 5, 4)",
        u=lina,
        p=creek,
        r=filled,
    )
    db(
        "INSERT INTO lp_exit_requests (seller_id, property_id, units, units_remaining,"
        " unit_price_snapshot, discount_pct_snapshot, fee_pct_snapshot, gross, lp_price,"
        " liquidity_fee, seller_net, status, expires_at) VALUES (:u, :p, 3, 3, 100, 5, 2, 300,"
        " 95, 6, 279, 'open', now() + interval '1 day')",
        u=laila,
        p=marina,
    )
    return {
        "laila": laila,
        "omar": omar,
        "nour": nour,
        "lina": lina,
        "marina": marina,
        "creek": creek,
        "trade": trade,
    }


@pytest.mark.asyncio
async def test_the_secondary_market_counts_and_a_trade_file_follows_its_entries(client, db):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    ids = await _seed(client, db)

    s = (await _get(client, admin, "/secondary")).json()
    assert (s["trades"], s["sellers"], s["buyers"], s["units"]) == (1, 1, 1, 4)
    assert (s["value"], s["buyer_fees"], s["seller_fees"]) == ("440.00", "8.80", "4.40")
    assert s["offers"] == {"active": 1, "sold": 0, "cancelled": 1}
    assert s["open_now"] == 1
    assert float(s["avg_hours_to_trade"]) >= 9.9
    assert [(r["property"], r["trades"]) for r in s["by_property"]] == [("Marina Heights", 1)]
    # the month is the UTC month, whatever the database session's time zone
    db(
        "UPDATE secondary_trades SET created_at = :at WHERE id = :t",
        at=dt.datetime(2026, 11, 1, 0, 30, tzinfo=dt.UTC),
        t=ids["trade"],
    )
    nov = (await _get(client, admin, "/secondary", start="2026-11-01", end="2026-11-30")).json()
    assert [(r["month"], r["trades"]) for r in nov["by_month"]] == [("2026-11", 1)]
    db("UPDATE secondary_trades SET created_at = now() WHERE id = :t", t=ids["trade"])
    one = (await _get(client, admin, "/secondary", property=str(ids["creek"]))).json()
    assert (one["trades"], one["offers"]["cancelled"]) == (0, 1)

    o = (await _get(client, admin, "/secondary/offers")).json()
    assert o["counts"] == {"active": 1, "sold": 0, "cancelled": 1, "all": 2}
    assert len(o["rows"]) == o["counts"]["active"]
    assert (o["rows"][0]["sold"], o["rows"][0]["remaining"]) == (4, 2)

    t = (await _get(client, admin, "/secondary/trades")).json()
    assert t["total"] == len(t["rows"]) == 1
    f = (await _get(client, admin, f"/secondary/trades/{ids['trade']}")).json()
    assert (f["seller"]["name"], f["buyer"]["name"]) == ("Laila Hassan", "Omar Said")
    assert (f["offer"]["units"], f["offer"]["remaining"]) == (6, 2)
    assert f["seller_holds_now"] == 6  # a partial exit: 10 held, 4 sold
    assert f["settlement"] == "settled_at_execution"
    assert sorted(e["type"] for e in f["wallet_entries"]) == ["investment", "secondary_sale"]
    assert sorted(m["units"] for m in f["unit_movements"]) == [-4, 4]
    assert f["plan_position"] is None

    r = await _get(client, admin, "/secondary/trades/export.csv")
    assert r.status_code == 200
    assert "Laila Hassan" in r.content.decode("utf-8-sig")
    # a test account's trade and offer stay out unless asked for (DF-02)
    db("UPDATE users SET is_test = true WHERE id = :u", u=ids["omar"])
    s = (await _get(client, admin, "/secondary")).json()
    assert (s["trades"], s["value"]) == (0, "0.00")
    assert (await _get(client, admin, "/secondary/trades")).json()["total"] == 0
    s = (await _get(client, admin, "/secondary", include_test="true")).json()
    assert (s["trades"], s["include_test"]) == (1, True)
    db("UPDATE users SET is_test = true WHERE id = :u", u=ids["laila"])
    assert (await _get(client, admin, "/secondary/offers")).json()["counts"]["active"] == 0
    db("UPDATE users SET is_test = false WHERE id IN (:a, :b)", a=ids["omar"], b=ids["laila"])
    assert (await _get(client, admin, "/secondary/trades/nope")).status_code == 404
    assert (
        await _get(client, admin, "/secondary", start="2026-02-01", end="2026-01-01")
    ).status_code == 422
    assert (await _get(client, admin, "/secondary/offers", state="lost")).status_code == 422


@pytest.mark.asyncio
async def test_the_liquidity_market_and_a_provider_file(client, db):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    ids = await _seed(client, db)

    # a request filled in part by two providers, then cancelled: it never reaches "filled"
    kai = await _register(client, db, "kai@lp.com", "Kai Provider")
    part = db(
        "INSERT INTO lp_exit_requests (seller_id, property_id, units, units_remaining,"
        " unit_price_snapshot, discount_pct_snapshot, fee_pct_snapshot, gross, lp_price,"
        " liquidity_fee, seller_net, status, expires_at, cancelled_at, created_at) VALUES"
        " (:u, :p, 4, 2, 100, 5, 2, 400, 95, 8, 372, 'cancelled', now() + interval '1 day',"
        " now(), now() - interval '3 hours') RETURNING id",
        u=ids["laila"],
        p=ids["marina"],
    )[0][0]
    for who in (ids["lina"], kai):
        db(
            "INSERT INTO lp_positions (lp_user_id, classification, principal_amount, status,"
            " property_id, units, exit_request_id, unit_price_snapshot, discount_pct,"
            " liquidity_fee) VALUES (:u, 'active', 95, 'active', :p, 1, :r, 100, 5, 2)",
            u=who,
            p=ids["marina"],
            r=part,
        )
    # an open request past its time, not yet marked expired by the job
    db(
        "INSERT INTO lp_exit_requests (seller_id, property_id, units, units_remaining,"
        " unit_price_snapshot, discount_pct_snapshot, fee_pct_snapshot, gross, lp_price,"
        " liquidity_fee, seller_net, status, expires_at, created_at) VALUES (:u, :p, 1, 1,"
        " 100, 5, 2, 100, 95, 2, 93, 'open', now() - interval '1 hour', now() - interval"
        " '2 days')",
        u=ids["omar"],
        p=ids["creek"],
    )

    lq = (await _get(client, admin, "/liquidity")).json()
    assert (lq["incoming"], lq["filled"], lq["fills"], lq["open_now"]) == (4, 1, 3, 1)
    # the lapsed one reads as expired: in the figures and in the list, the same way
    assert lq["incoming_by_state"]["expired"] == 1
    ro = (await _get(client, admin, "/liquidity/requests", state="open")).json()
    assert ro["counts"]["open"] == len(ro["rows"]) == lq["open_now"]
    rx = (await _get(client, admin, "/liquidity/requests", state="expired")).json()
    assert [r["state"] for r in rx["rows"]] == ["expired"]
    # what providers paid, the fees on it, and what reached the sellers
    assert (lq["units"], lq["value"], lq["fees"], lq["paid_to_sellers"]) == (
        4,
        "380.00",
        "8.00",
        "372.00",
    )
    assert (lq["providers"], lq["active_providers"]) == (2, 2)

    rq = (await _get(client, admin, "/liquidity/requests", state="filled")).json()
    assert rq["counts"]["filled"] == len(rq["rows"]) == 1
    assert rq["rows"][0]["seller"]["name"] == "Nour Adel"
    assert [x["name"] for x in rq["rows"][0]["providers"]] == ["Lina Provider"]
    rc = (await _get(client, admin, "/liquidity/requests", state="cancelled")).json()
    assert sorted(x["name"] for x in rc["rows"][0]["providers"]) == [
        "Kai Provider",
        "Lina Provider",
    ]

    # Lina sells one unit on, on the secondary market
    offer = db(
        "INSERT INTO secondary_listings (seller_id, property_id, units_for_sale,"
        " units_remaining, price_per_unit, status, lp_units) VALUES (:s, :p, 1, 0, 100, 'sold',"
        " 1) RETURNING id",
        s=ids["lina"],
        p=ids["creek"],
    )[0][0]
    db(
        "INSERT INTO secondary_trades (listing_id, property_id, seller_id, buyer_id, units,"
        " price_per_unit, gross, resale_fee, total_charged, lp_units, lp_fee_share) VALUES"
        " (:l, :p, :s, :b, 1, 100, 100, 2, 102, 1, 0.50)",
        l=offer,
        p=ids["creek"],
        s=ids["lina"],
        b=ids["omar"],
    )

    pl = (await _get(client, admin, "/providers")).json()
    assert pl["total"] == len(pl["rows"]) == 2
    # a test provider and its fills stay out unless asked for
    db("UPDATE users SET is_test = true WHERE id = :u", u=kai)
    assert (await _get(client, admin, "/providers")).json()["total"] == 1
    assert (await _get(client, admin, "/providers", include_test="true")).json()["total"] == 2
    lt = (await _get(client, admin, "/liquidity")).json()
    assert (lt["fills"], lt["units"], lt["providers"]) == (2, 3, 1)
    db("UPDATE users SET is_test = false WHERE id = :u", u=kai)
    p = (await _get(client, admin, f"/providers/{ids['lina']}")).json()
    assert p["liquidity"]["committed"] is None and p["liquidity"]["committed_note"]
    assert (p["liquidity"]["bought"], p["positions_total"]) == ("285.00", 2)
    assert (p["liquidity"]["sold_units"], p["liquidity"]["fee_share"]) == (1, "0.50")
    assert [(t["buyer"]["name"], t["value"]) for t in p["sales"]] == [("Omar Said", "100.00")]
    first = next(x for x in p["positions"] if x["request_id"] != str(part))
    assert (first["seller"]["name"], first["discount_pct"]) == ("Nour Adel", "5")
    # an older position (before 0045) holds 0 and kept the fee on its request only
    db("UPDATE lp_positions SET liquidity_fee = 0")
    p = (await _get(client, admin, f"/providers/{ids['lina']}")).json()
    # 4.00 on the filled request + 8.00 x 1/4 on the shared one
    assert p["liquidity"]["fees"] == "6.00"
    assert sorted(x["fee"] for x in p["positions"]) == ["2.00", "4.00"]
    assert (await _get(client, admin, f"/providers/{ids['omar']}")).status_code == 404

    for path in (f"/providers/{ids['lina']}/statement.csv", "/liquidity/requests/export.csv"):
        r = await _get(client, admin, path)
        assert r.status_code == 200, path
    logged = db(
        "SELECT after ->> 'list' FROM audit_log WHERE action = 'cc.export' ORDER BY created_at"
    )
    assert [x for (x,) in logged] == ["provider_positions", "liquidity_requests"]


@pytest.mark.asyncio
async def test_markets_hide_people_and_need_their_area(client, db):
    await staff(client, db, "admin@x.com", admin=True)
    ids = await _seed(client, db)
    db("INSERT INTO staff_roles (key, name, name_ar, sort) VALUES ('mk', 'Markets', 'أسواق', 99)")
    db("INSERT INTO staff_role_areas (role_key, area, access) VALUES ('mk', 'after_sales', 'view')")
    reader, _ = await staff(client, db, "reader@x.com", roles=("mk",))
    f = (await _get(client, reader, f"/secondary/trades/{ids['trade']}")).json()
    assert "Laila" not in str(f) and "laila@" not in str(f)
    # no download right; the providers are a party's file
    assert (await _get(client, reader, "/secondary/trades/export.csv")).status_code == 403
    assert (await _get(client, reader, "/providers")).status_code == 403
    cs, _ = await staff(client, db, "cs@x.com", roles=("customer_service",))
    for path in ("/secondary", "/secondary/trades", "/liquidity", "/liquidity/requests"):
        assert (await _get(client, cs, path)).status_code == 403, path


@pytest.mark.asyncio
async def test_a_plan_trade_tells_a_part_from_the_whole_plan(client, db):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    ids = await _seed(client, db)
    marina = db("SELECT id FROM properties WHERE slug = 'marina'")[0][0]

    def plan(owner, units, parent=None, age="0 hours"):
        return db(
            "INSERT INTO installment_plans (investor_id, property_id, units_total, unit_price,"
            " down_payment_pct, duration_months, fee_rate, management_fee_rate, status,"
            " parent_plan_id, created_at) VALUES (:o, :p, :n, 100, 25, 3, 4, 1, 'active', :pp,"
            " now() - CAST(:age AS interval)) RETURNING id",
            o=owner,
            p=marina,
            n=units,
            pp=parent,
            age=age,
        )[0][0]

    def sold(seller, buyer, units, bought_plan, seller_plan):
        offer = db(
            "INSERT INTO secondary_listings (seller_id, property_id, units_for_sale,"
            " units_remaining, price_per_unit, status, plan_id) VALUES (:s, :p, :n, 0, 110,"
            " 'sold', :pl) RETURNING id",
            s=seller,
            p=marina,
            n=units,
            pl=seller_plan,
        )[0][0]
        return db(
            "INSERT INTO secondary_trades (listing_id, property_id, seller_id, buyer_id, units,"
            " price_per_unit, gross, resale_fee, total_charged, plan_id, position_value,"
            " paid_principal, assumed_principal, assumed_fees) VALUES (:l, :p, :s, :b, :n, 110,"
            " 120, 1.20, 121.20, :pl, 330, 90, 210, 8.40) RETURNING id",
            l=offer,
            p=marina,
            s=seller,
            b=buyer,
            n=units,
            pl=bought_plan,
        )[0][0]

    # Laila sells 3 of her 10: Omar gets a plan split from hers, made with the trade
    hers = plan(ids["laila"], 7, age="30 days")
    part = sold(ids["laila"], ids["omar"], 3, plan(ids["omar"], 3, parent=hers), hers)
    f = (await _get(client, admin, f"/secondary/trades/{part}")).json()["plan_position"]
    assert (f["whole"], f["seller_plan_id"]) == (False, str(hers))
    # Nour sells her whole plan (itself split from another long ago): the plan passes on
    old = plan(ids["nour"], 2, parent=hers, age="20 days")
    whole = sold(ids["nour"], ids["omar"], 2, old, old)
    f = (await _get(client, admin, f"/secondary/trades/{whole}")).json()["plan_position"]
    assert (f["whole"], f["seller_plan_id"], f["buyer_plan_id"]) == (True, None, str(old))
