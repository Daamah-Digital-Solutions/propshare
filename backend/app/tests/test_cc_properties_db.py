"""S-18 / S-19: the property list with its counts, and a property's file (P3-5)."""

from __future__ import annotations

import csv
import io

import pytest

from app.tests.cc_helpers import staff


async def _register(client, db, email: str, name: str) -> object:
    r = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "Passw0rd!23", "full_name": name},
    )
    assert r.status_code == 201, r.text
    return db("SELECT id FROM users WHERE email = :e", e=email)[0][0]


def _property(db, title, slug, status, build, *, units=100, left=100, test=False, country="AE"):
    return db(
        "INSERT INTO properties (title, location, property_type, total_value, unit_price, slug,"
        " status, construction_status, total_units, available_units, is_test, country)"
        " VALUES (:t, 'Dubai', 'residential', 10000, 100, :s, :st, :b, :n, :l, :x, :c)"
        " RETURNING id",
        t=title,
        s=slug,
        st=status,
        b=build,
        n=units,
        l=left,
        x=test,
        c=country,
    )[0][0]


async def _seed(client, db) -> dict:
    marina = _property(db, "Marina Heights", "marina", "active", "under_construction", left=90)
    palm = _property(db, "Palm Villas", "palm", "funded", "ready", left=0, country="EG")
    _property(db, "Draft Tower", "draft", "draft", "planned")
    _property(db, "Sample Tower", "sample", "active", "ready", test=True)
    # the SPV document makes Marina contracted; Palm has none
    db(
        "INSERT INTO documents (property_id, title, type, file_url) VALUES"
        " (:p, 'Marina SPV', 'spv', 'https://x/spv.pdf'),"
        " (:p, 'Insurance', 'insurance', 'https://x/ins.pdf')",
        p=marina,
    )
    laila = await _register(client, db, "laila@inv.com", "Laila Hassan")
    omar = await _register(client, db, "omar@inv.com", "Omar Said")
    db(
        "INSERT INTO investments (user_id, property_id, units, amount, status, total_charged)"
        " VALUES (:u, :p, 5, 500, 'confirmed', 510), (:u, :p, 2, 200, 'pending', 204)",
        u=laila,
        p=marina,
    )
    plan = db(
        "INSERT INTO installment_plans (investor_id, property_id, units_total, unit_price,"
        " down_payment_pct, duration_months, fee_rate, management_fee_rate, status)"
        " VALUES (:u, :p, 4, 100, 25, 3, 4, 1, 'active') RETURNING id",
        u=omar,
        p=marina,
    )[0][0]
    for seq, kind, due, status in (
        (0, "downpayment", "current_date - 60", "paid"),
        (1, "installment", "current_date - 5", "scheduled"),  # late
        (2, "installment", "current_date", "scheduled"),  # due today: not late yet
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
    db(
        "INSERT INTO ownership_ledger (user_id, property_id, units, unit_price, reason) VALUES"
        " (:l, :p, 5, 100, 'purchase'), (:o, :p, 1, 100, 'installment_vest'),"
        " (:l, :p, -1, 100, 'transfer_out'), (:o, :p, 1, 100, 'transfer_in')",
        l=laila,
        o=omar,
        p=marina,
    )
    db(
        "INSERT INTO transfers (reference, sender_id, recipient_id, recipient_email,"
        " recipient_name, asset, property_id, units, amount, deliver_on, status,"
        " idempotency_key) VALUES ('TR-1', :l, :o, 'omar@inv.com', 'Omar Said', 'units', :p,"
        " 1, 100, current_date, 'delivered', 'k-tr')",
        l=laila,
        o=omar,
        p=marina,
    )
    listing = db(
        "INSERT INTO secondary_listings (seller_id, property_id, units_for_sale, units_remaining,"
        " price_per_unit, status) VALUES (:l, :p, 2, 1, 115, 'active') RETURNING id",
        l=laila,
        p=marina,
    )[0][0]
    db(
        "INSERT INTO secondary_trades (listing_id, property_id, seller_id, buyer_id, units,"
        " price_per_unit, gross, resale_fee, total_charged) VALUES (:x, :p, :l, :o, 1, 115, 115,"
        " 2, 117)",
        x=listing,
        p=marina,
        l=laila,
        o=omar,
    )
    db(
        "INSERT INTO property_prices (property_id, previous_price, price, label, effective_from)"
        " VALUES (:p, 90, 100, 'Valuation', now() - interval '10 days')",
        p=marina,
    )
    d = db(
        "INSERT INTO distributions (property_id, period_key, period_start, period_end,"
        " gross_pool, total_net, total_management_fee, status) VALUES (:p, '2026-11',"
        " current_date - 40, current_date - 10, 100, 90, 5, 'completed') RETURNING id",
        p=marina,
    )[0][0]
    db(
        "INSERT INTO distribution_items (distribution_id, user_id, units, gross_amount,"
        " management_fee, net_amount) VALUES (:d, :l, 5, 50, 2.5, 47.5), (:d, :o, 5, 50, 2.5,"
        " 42.5)",
        d=d,
        l=laila,
        o=omar,
    )
    return {"marina": marina, "palm": palm, "laila": laila, "omar": omar, "plan": plan}


async def _get(client, headers, path, **params):
    return await client.get(f"/api/v1/cc{path}", headers=headers, params=params)


@pytest.mark.asyncio
async def test_each_count_is_its_list_with_its_definition(client, db):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    ids = await _seed(client, db)

    c = (await _get(client, admin, "/properties/counts")).json()
    got = {x["segment"]: x["value"] for x in c["counts"]}
    assert got == {"all": 3, "contracted": 1, "published": 2, "open": 1, "sold_out": 1}
    assert all(x["definition"] for x in c["counts"])
    # the listing state and the construction state are counted apart
    assert {x["status"]: x["value"] for x in c["by_status"]} == {
        "draft": 1,
        "under_review": 0,
        "active": 1,
        "funded": 1,
        "closed": 0,
    }
    assert {x["status"]: x["value"] for x in c["by_construction"]} == {
        "planned": 1,
        "under_construction": 1,
        "completed": 0,
        "ready": 1,
    }
    assert c["offered"] == [{"currency": "USD", "value": "20000.00"}]  # published only
    with_test = (await _get(client, admin, "/properties/counts", include_test="true")).json()
    assert {x["segment"]: x["value"] for x in with_test["counts"]}["open"] == 2

    for segment, n in got.items():
        page = (await _get(client, admin, "/properties", segment=segment)).json()
        assert page["total"] == n == len(page["rows"]), segment
    contracted = (await _get(client, admin, "/properties", segment="contracted")).json()
    row = contracted["rows"][0]
    assert (row["id"], row["spv_document"]) == (str(ids["marina"]), True)
    # sold and buyers as the property card counts them: a purchase that went through and a
    # plan started (the pending purchase is not counted)
    assert (row["sold_units"], row["investors"], row["available_units"]) == (9, 2, 90)

    # filters
    ready = (await _get(client, admin, "/properties/counts", construction="ready")).json()
    assert {x["segment"]: x["value"] for x in ready["counts"]}["all"] == 1
    eg = (await _get(client, admin, "/properties", country="EG")).json()
    assert [r["title"] for r in eg["rows"]] == ["Palm Villas"]
    found = (await _get(client, admin, "/properties", q="marin")).json()
    assert [r["title"] for r in found["rows"]] == ["Marina Heights"]
    for bad in ({"status": "sold"}, {"construction": "x"}, {"developer": "nope"}):
        r = await _get(client, admin, "/properties", **bad)
        assert r.status_code == 422, bad
    r = await _get(client, admin, "/properties", segment="nope")
    assert r.status_code == 422
    f = (await _get(client, admin, "/properties/facets")).json()
    assert f["countries"] == ["AE", "EG"]

    # the download: the same list, its definition on top, logged
    r = await _get(client, admin, "/properties/export.csv", segment="published")
    assert r.status_code == 200, r.text
    lines = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"))))
    assert lines[0][1].startswith("Published (K-05): ")
    assert lines[1] == ["Filters", "list=published"]
    titles = {ln[1] for ln in lines if ln and ln[0] in (str(ids["marina"]), str(ids["palm"]))}
    assert titles == {"Marina Heights", "Palm Villas"}
    logged = db(
        "SELECT entity_type, after ->> 'list' FROM audit_log WHERE action = 'cc.export'"
        " ORDER BY created_at DESC LIMIT 1"
    )
    assert logged == [("property", "properties")]


@pytest.mark.asyncio
async def test_the_property_file_shows_its_data_dealings_and_tabs(client, db):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    ids = await _seed(client, db)
    pid = str(ids["marina"])

    o = (await _get(client, admin, f"/properties/{pid}")).json()
    assert (o["status"], o["construction"], o["currency"]) == (
        "active",
        "under_construction",
        "USD",
    )
    assert o["dealings"] == {
        "units_offered": 100,
        "units_sold": 9,
        "units_for_sale": 90,
        "buyers": 2,
        "entered_investors": 0,
        "holders": 2,
        "units_held": 6,
    }
    assert {d["type"] for d in o["documents"]} == {"spv", "insurance"}
    assert "file_url" not in str(o)  # documents are listed, not opened from here

    b = (await _get(client, admin, f"/properties/{pid}/buyers")).json()
    assert (b["purchases"], b["plans"], b["total"]) == (1, 1, 2)
    assert {(r["kind"], r["buyer"]["id"]) for r in b["rows"]} == {
        ("purchase", str(ids["laila"])),
        ("plan", str(ids["omar"])),
    }

    late = (await _get(client, admin, f"/properties/{pid}/overdue")).json()
    assert (late["total"], late["amount"], late["plans"]) == (1, "104.00", 1)
    assert (late["rows"][0]["seq"], late["rows"][0]["days_late"]) == (1, 5)

    t = (await _get(client, admin, f"/properties/{pid}/transfers")).json()
    assert t["total"] == 1
    assert (t["rows"][0]["from"]["name"], t["rows"][0]["to"]["name"]) == (
        "Laila Hassan",
        "Omar Said",
    )

    s = (await _get(client, admin, f"/properties/{pid}/secondary")).json()
    assert (s["listings_total"], s["trades_total"], s["units_traded"]) == (1, 1, 1)
    assert s["trades"][0]["price_per_unit"] == "115.00"

    lq = (await _get(client, admin, f"/properties/{pid}/liquidity")).json()
    assert (lq["requests_total"], lq["positions_total"]) == (0, 0)

    pr = (await _get(client, admin, f"/properties/{pid}/prices")).json()
    assert [(x["previous_price"], x["price"]) for x in pr["history"]] == [("90.00", "100.00")]
    assert pr["trades"][0]["price_per_unit"] == "115.00"

    rt = (await _get(client, admin, f"/properties/{pid}/returns")).json()
    assert (rt["collected"], rt["paid"], rt["management_fee"], rt["left"]) == (
        "100.00",
        "90.00",
        "5.00",
        "5.00",
    )
    assert rt["rows"][0]["beneficiaries"] == 2
    assert rt["realised_yield_12m"] == "1.00"  # 100 over a value of 10,000

    r = await _get(client, admin, f"/properties/{pid}/taxes")
    assert r.status_code == 404
    r = await _get(client, admin, "/properties/00000000-0000-0000-0000-000000000000")
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_the_area_decides_who_opens_it_and_people_are_masked(client, db):
    db(
        "INSERT INTO staff_roles (key, name, name_ar, sort) VALUES ('prop_reader', 'Reader',"
        " 'قارئ', 99)"
    )
    db(
        "INSERT INTO staff_role_areas (role_key, area, access)"
        " VALUES ('prop_reader', 'properties', 'view')"
    )
    reader, _ = await staff(client, db, "reader@x.com", roles=("prop_reader",))
    listings, _ = await staff(client, db, "listings@x.com", roles=("listings",))
    cs, _ = await staff(client, db, "cs@x.com", roles=("customer_service",))
    ids = await _seed(client, db)
    pid = str(ids["marina"])

    b = (await _get(client, reader, f"/properties/{pid}/buyers")).json()
    names = {r["buyer"]["name"] for r in b["rows"]}
    assert names == {"L••• H•••", "O••• S•••"}
    assert "laila@inv.com" not in str(b)
    b = (await _get(client, listings, f"/properties/{pid}/buyers")).json()
    assert {r["buyer"]["name"] for r in b["rows"]} == {"Laila Hassan", "Omar Said"}

    r = await _get(client, reader, "/properties/export.csv")
    assert r.status_code == 403  # the reader has no download right
    r = await _get(client, listings, "/properties/export.csv")
    assert r.status_code == 200
    for path in (
        "/properties",
        "/properties/counts",
        f"/properties/{pid}",
        f"/properties/{pid}/buyers",
    ):
        r = await _get(client, cs, path)
        assert r.status_code == 403, path


@pytest.mark.asyncio
async def test_projects_list_their_listings(client, db):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    ids = await _seed(client, db)
    dev = db(
        "INSERT INTO saved_developers (slug, name, profile, versions) VALUES ('emaar', 'Emaar',"
        " '{}', '{}') RETURNING id"
    )[0][0]
    proj = db(
        "INSERT INTO projects (developer_id, name, value, currency, stage) VALUES (:d,"
        " 'Marina Phase 1', 50000, 'USD', 'under_construction') RETURNING id",
        d=dev,
    )[0][0]
    db(
        "UPDATE properties SET project_id = :p, developer_id = :d WHERE id IN (:a, :b)",
        p=proj,
        d=dev,
        a=ids["marina"],
        b=ids["palm"],
    )
    lst = (await _get(client, admin, "/projects")).json()
    assert lst["total"] == 1
    row = lst["rows"][0]
    assert (row["name"], row["developer"]["name"], row["listings"], row["published"]) == (
        "Marina Phase 1",
        "Emaar",
        2,
        2,
    )
    f = (await _get(client, admin, f"/projects/{proj}")).json()
    assert {x["title"] for x in f["listings"]} == {"Marina Heights", "Palm Villas"}
    assert (f["units"], f["units_sold"]) == (200, 9)
    page = (await _get(client, admin, "/properties", project=str(proj))).json()
    assert page["total"] == 2 and page["rows"][0]["project"]["name"] == "Marina Phase 1"
    f = (await _get(client, admin, "/properties/facets")).json()
    assert f["developers"] == [{"id": str(dev), "name": "Emaar"}]
    r = await _get(client, admin, "/projects/nope")
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_the_edges_the_figures_must_get_right(client, db):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    ids = await _seed(client, db)
    pid = str(ids["marina"])
    # a sample listing without the flag is still a test listing; a stray value breaks nothing
    _property(db, "Sample B", "sample-b", "active", "ready")
    db("""UPDATE properties SET content = '{"sample": true}' WHERE slug = 'sample-b'""")
    db("""UPDATE properties SET content = '{"sample": "yes"}' WHERE slug = 'draft'""")
    # a second currency on offer
    db("UPDATE properties SET currency = 'AED' WHERE id = :p", p=ids["palm"])
    # an owner's submission waiting for review is not a listing yet
    owner = await _register(client, db, "karim@owner.com", "Karim Nabil")
    db(
        "INSERT INTO properties (title, location, property_type, total_value, unit_price, slug,"
        " status, owner_id) VALUES ('Villa', 'Dubai', 'residential', 1, 1, 'villa',"
        " 'under_review', :o)",
        o=owner,
    )
    c = (await _get(client, admin, "/properties/counts")).json()
    assert {x["segment"]: x["value"] for x in c["counts"]}["all"] == 3
    assert c["offered"] == [
        {"currency": "AED", "value": "10000.00"},
        {"currency": "USD", "value": "10000.00"},
    ]
    # Laila buys again: two purchases, one buyer
    db(
        "INSERT INTO investments (user_id, property_id, units, amount, status) VALUES"
        " (:u, :p, 1, 100, 'completed')",
        u=ids["laila"],
        p=ids["marina"],
    )
    b = (await _get(client, admin, f"/properties/{pid}/buyers")).json()
    assert (b["purchases"], b["people"]) == (2, 2)
    o = (await _get(client, admin, f"/properties/{pid}")).json()
    assert o["dealings"]["buyers"] == b["people"]
    # a missed installment counts; one of a finished plan does not
    db(
        "UPDATE installment_payments SET status = 'overdue' WHERE plan_id = :p AND seq = 2",
        p=ids["plan"],
    )
    late = (await _get(client, admin, f"/properties/{pid}/overdue")).json()
    assert late["total"] == 2
    db("UPDATE installment_plans SET status = 'completed' WHERE id = :p", p=ids["plan"])
    late = (await _get(client, admin, f"/properties/{pid}/overdue")).json()
    assert late["total"] == 0
    # an appreciation payout is listed but not added to the rental figures
    db(
        "INSERT INTO distributions (property_id, kind, period_key, period_start, period_end,"
        " gross_pool, total_net, total_management_fee, status) VALUES (:p, 'appreciation',"
        " '2026-12', current_date - 9, current_date - 1, 500, 500, 0, 'completed')",
        p=ids["marina"],
    )
    rt = (await _get(client, admin, f"/properties/{pid}/returns")).json()
    assert (rt["collected"], rt["realised_yield_12m"], len(rt["rows"])) == ("100.00", "1.00", 2)
    # a provider bought units of it
    lp = await _register(client, db, "lp@inv.com", "Lina Provider")
    req = db(
        "INSERT INTO lp_exit_requests (seller_id, property_id, units, units_remaining,"
        " unit_price_snapshot, discount_pct_snapshot, fee_pct_snapshot, gross, lp_price,"
        " liquidity_fee, seller_net, status, expires_at, filled_at) VALUES (:u, :p, 3, 0, 100,"
        " 5, 2, 300, 95, 6, 279, 'filled', now() + interval '1 day', now()) RETURNING id",
        u=ids["laila"],
        p=ids["marina"],
    )[0][0]
    db(
        "INSERT INTO lp_positions (lp_user_id, classification, principal_amount, status,"
        " property_id, units, exit_request_id) VALUES (:u, 'active', 285, 'active', :p, 3, :r)",
        u=lp,
        p=ids["marina"],
        r=req,
    )
    lq = (await _get(client, admin, f"/properties/{pid}/liquidity")).json()
    assert (lq["requests_total"], lq["positions_total"]) == (1, 1)
    assert lq["units_bought_by_providers"] == 3
    assert lq["requests"][0]["seller"]["name"] == "Laila Hassan"

    # the downloads: the right needed, the property named, logged
    for tab in ("buyers", "prices", "returns"):
        r = await _get(client, admin, f"/properties/{pid}/{tab}/export.csv")
        assert r.status_code == 200, (tab, r.text)
        first = r.content.decode("utf-8-sig").splitlines()[0]
        assert "Marina Heights" in first, tab
    r = await _get(client, admin, f"/properties/{pid}/overdue/export.csv")
    assert r.status_code == 404
    logged = db(
        "SELECT after ->> 'list' FROM audit_log WHERE action = 'cc.export'"
        " AND entity_id = :p ORDER BY created_at",
        p=pid,
    )
    assert [x for (x,) in logged] == ["property_buyers", "property_prices", "property_returns"]


@pytest.mark.asyncio
async def test_a_project_counts_no_test_listing_and_needs_the_area(client, db):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    cs, _ = await staff(client, db, "cs@x.com", roles=("customer_service",))
    ids = await _seed(client, db)
    proj = db(
        "INSERT INTO projects (name, currency, stage) VALUES ('Phase 2', 'USD', 'planned')"
        " RETURNING id"
    )[0][0]
    db(
        "UPDATE properties SET project_id = :p WHERE id = :a OR slug = 'sample'",
        p=proj,
        a=ids["marina"],
    )
    f = (await _get(client, admin, f"/projects/{proj}")).json()
    assert (len(f["listings"]), f["listings_total"], f["units"], f["units_sold"]) == (2, 1, 100, 9)
    lst = (await _get(client, admin, "/projects")).json()
    assert lst["rows"][0]["listings"] == 1
    for path in ("/projects", f"/projects/{proj}"):
        r = await _get(client, cs, path)
        assert r.status_code == 403, path
