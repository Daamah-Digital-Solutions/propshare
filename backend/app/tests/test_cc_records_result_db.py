"""R5: the records on the executive dashboard (S-09, K-31 … K-37, LNK-1), the operating result
on both bases, by platform, with what is incomplete (LNK-2, LNK-3), and the unified search over
the records sections (LNK-5)."""

from __future__ import annotations

import datetime as dt

from app.tests.cc_helpers import staff

R = "/api/v1/cc/records"
CC = "/api/v1/cc"


def _list(db, kind: str, key: str) -> str:
    return str(db("SELECT id FROM cc_lists WHERE kind=:k AND key=:y", k=kind, y=key)[0][0])


def _usd(card_value) -> str:
    return next((x["value"] for x in card_value if x["currency"] == "USD"), "0.00")


async def _setup(client, db):
    hf, _ = await staff(client, db, "fin-r@x.com", roles=("finance",))
    hf2, _ = await staff(client, db, "fin-s@x.com", roles=("finance",))
    today = dt.date.today()
    prop, brx = _list(db, "platform", "propshare"), _list(db, "platform", "brx")
    shared = _list(db, "platform", "shared")
    base = {
        "expense_date": today.isoformat(),
        "category_id": _list(db, "expense_category", "technology"),
        "entity_id": _list(db, "entity", "operating_company"),
    }
    # 1000 shared 600/400, 200 on PropShare, a euro one without a rate, a draft
    ids = []
    for extra in (
        {
            "description": "Servers",
            "amount": "1000",
            "platform_id": shared,
            "allocation_basis": "usage",
            "allocations": [
                {"platform_id": prop, "amount": "600"},
                {"platform_id": brx, "amount": "400"},
            ],
        },  # noqa: E501
        {
            "description": "Ads",
            "amount": "200",
            "platform_id": prop,
            "category_id": _list(db, "expense_category", "marketing"),
        },  # noqa: E501
        {"description": "Lawyer", "amount": "300", "platform_id": prop, "currency": "EUR"},
    ):
        e = (await client.post(f"{R}/expenses", headers=hf, json={**base, **extra})).json()
        await client.post(f"{R}/expenses/{e['id']}/submit", headers=hf, json={})
        await client.post(f"{R}/expenses/{e['id']}/approve", headers=hf2, json={})
        ids.append(e["id"])
    # the euro one cannot be approved without a rate: it stays in review
    draft = (
        await client.post(
            f"{R}/expenses",
            headers=hf,
            json={**base, "description": "Draft", "amount": "50", "platform_id": prop},
        )
    ).json()  # noqa: E501
    await client.post(
        f"{R}/expenses/{ids[0]}/payments",
        headers=hf,
        json={"amount": "250", "paid_on": today.isoformat()},
    )  # noqa: E501
    paypal = str(db("SELECT id FROM providers WHERE name='PayPal'")[0][0])
    await client.post(
        f"{R}/fees",
        headers=hf,
        json={
            "provider_id": paypal,
            "amount": "30",
            "platform_id": prop,
            "payment_status": "deducted",
            "paid_date": today.isoformat(),
        },
    )  # noqa: E501
    await client.post(
        f"{R}/fees",
        headers=hf,
        json={"provider_id": paypal, "kind": "refund", "amount": "5", "platform_id": prop},
    )  # noqa: E501
    # revenue: a purchase fee of 100
    u = db("INSERT INTO users (email) VALUES ('buyer-r@x.com') RETURNING id")[0][0]
    p = db(
        "INSERT INTO properties (title, location, property_type, total_value, unit_price, slug, status, total_units, available_units) VALUES ('Tower R', 'Dubai', 'residential', 10000, 100, 'tower-r', 'active', 100, 80) RETURNING id"  # noqa: E501
    )[0][0]
    db(
        "INSERT INTO investments (user_id, property_id, units, amount, platform_fee_amount, status, confirmed_at) VALUES (:u, :p, 1, 1000, 100, 'confirmed', now())",  # noqa: E501
        u=u,
        p=p,
    )
    return hf, ids, draft, prop, brx


async def test_operating_result_dashboard_and_search(client, db):
    hf, ids, draft, prop, brx = await _setup(client, db)
    today = dt.date.today().isoformat()
    period = {"start": today, "end": today}
    acc = (await client.get(f"{R}/result", headers=hf, params=period)).json()
    assert acc["revenue"]["usd"] == "100.00"
    assert acc["expenses"]["usd"] == "1200.00"  # the euro one has no rate
    assert acc["fees"]["usd"] == "25.00"
    assert acc["result_usd"] == "-1125.00"
    inc = acc["incomplete"]
    assert [x["id"] for x in inc["expenses_waiting_approval"]] == sorted(
        [ids[2], draft["id"]], key=lambda i: db("SELECT ref FROM expenses WHERE id=:i", i=i)[0][0]
    )  # noqa: E501
    cash = (await client.get(f"{R}/result", headers=hf, params={**period, "basis": "cash"})).json()
    assert (cash["expenses"]["usd"], cash["fees"]["usd"], cash["result_usd"]) == (
        "250.00",
        "30.00",
        "-180.00",
    )  # noqa: E501
    # by platform: PropShare carries 600 of the shared 1000, the 200, its fees and its revenue
    ps = (await client.get(f"{R}/result", headers=hf, params={**period, "platform": prop})).json()
    assert (ps["expenses"]["usd"], ps["revenue"]["usd"], ps["result_usd"]) == (
        "800.00",
        "100.00",
        "-725.00",
    )  # noqa: E501
    bx = (await client.get(f"{R}/result", headers=hf, params={**period, "platform": brx})).json()
    assert (bx["expenses"]["usd"], bx["revenue_included"], bx["result_usd"]) == (
        "400.00",
        False,
        "-400.00",
    )  # noqa: E501
    assert (await client.get(f"{R}/result.csv", headers=hf, params=period)).status_code == 200
    # the dashboard screen S-09: each card is what its records add up to
    he, _ = await staff(client, db, "exe-r@x.com", roles=("executive",))
    scr = await client.get(f"{CC}/dashboard/costs", headers=he, params=period)
    assert scr.status_code == 200, scr.text
    cards = {c["key"]: c for c in scr.json()["cards"]}
    assert _usd(cards["expenses_due"]["value"]) == "1200.00"
    assert _usd(cards["expenses_paid"]["value"]) == "250.00"
    assert _usd(cards["expenses_left"]["value"]) == "950.00"
    assert _usd(cards["provider_costs"]["value"]) == "25.00"
    assert _usd(cards["operating_result"]["value"]) == "-1125.00"
    rec = (
        await client.get(f"{CC}/kpis/operating_result/records", headers=he, params=period)
    ).json()
    assert rec["total"] == 5 and _usd(rec["value"]) == "-1125.00"
    # a role that does not see the costs gets neither the screen nor its records
    hs, _ = await staff(client, db, "sup-r@x.com", roles=("customer_service",))
    me = (
        (await client.get(f"{CC}/dashboard", headers=hs)).json()
        if (await client.get(f"{CC}/dashboard", headers=hs)).status_code == 200
        else {"screens": []}
    )  # noqa: E501
    assert "costs" not in [s["key"] for s in me["screens"]]
    assert (
        await client.get(f"{CC}/kpis/expenses_due/records", headers=hs, params=period)
    ).status_code == 403  # noqa: E501
    # the search finds an expense by its reference and words, a provider, a document
    ref = db("SELECT ref FROM expenses WHERE id=:i", i=ids[1])[0][0]
    s1 = (await client.get(f"{CC}/search", headers=hf, params={"q": ref})).json()
    assert any(g["type"] == "expense" and g["items"][0]["id"] == ids[1] for g in s1["groups"])
    s2 = (await client.get(f"{CC}/search", headers=hf, params={"q": "PayPal"})).json()
    assert {"fee", "provider"} <= {g["type"] for g in s2["groups"]}
    ht, _ = await staff(client, db, "tech-r2@x.com", roles=("technology",))
    s3 = (await client.get(f"{CC}/search", headers=ht, params={"q": "Servers"})).json()
    assert "expense" in {g["type"] for g in s3["groups"]}  # technology views the costs
    s4 = (await client.get(f"{CC}/search", headers=hs, params={"q": ref})).json()
    assert not any(g["type"] == "expense" for g in s4["groups"])
