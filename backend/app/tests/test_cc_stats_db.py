"""P5-3 (S-45; REQ-014 … REQ-017, REQ-020, REQ-024): statistics by category. Every count is
the length of the list it opens, its breakdowns add up to it, and each category counts the
same rows as its own Control Center list."""

from __future__ import annotations

import datetime as dt

import pytest

from app.tests.cc_helpers import staff
from app.tests.test_cc_certificates_db import _seed as _seed_certificates
from app.tests.test_cc_listers_db import _seed as _seed_listers
from app.tests.test_cc_markets_db import _seed as _seed_markets
from app.tests.test_cc_money_db import _seed as _seed_money
from app.tests.test_cc_payments_db import _seed as _seed_payments

CC = "/api/v1/cc"
_TODAY = dt.date.today()
WIDE = {
    "start": (_TODAY - dt.timedelta(days=300)).isoformat(),
    "end": (_TODAY + dt.timedelta(days=1)).isoformat(),
}


async def _total(client, headers, key: str, **params) -> int:
    r = await client.get(f"{CC}/stats/{key}/rows", headers=headers, params=params)
    assert r.status_code == 200, r.text
    return r.json()["total"]


async def _own_list(client, headers, key: str, test: bool) -> int | None:
    """The category's own list, counted the way its page counts it."""
    t = {"include_test": str(test).lower()}
    get = {
        "properties": ("/properties", {"segment": "all"}, "total"),
        "investors": ("/investors", {"segment": "registered"}, "total"),
        "brokers": ("/brokers", {}, "total"),
        "providers": ("/providers", {}, "total"),
        "payments": ("/payments", {}, "total"),
        "withdrawals": ("/bank/withdrawals", {}, "total"),
        "wallets": ("/wallets", {}, "total"),
        "certificates": ("/certificates", {"state": "all"}, "total"),
        "requests": ("/support/requests", {}, "total"),
        "trades": ("/secondary/trades", WIDE, "total"),
        "offers": ("/secondary/offers", {"state": "all"}, "counts"),
        "liquidity": ("/liquidity/requests", {"state": "all"}, "counts"),
        "developers": ("/developers", None, "total"),
        "owners": ("/owners", {}, "total"),
    }.get(key)
    if get is None:
        return None
    path, params, field = get
    r = await client.get(f"{CC}{path}", headers=headers, params=t | (params or {}))
    if params is None:  # takes no filters
        r = await client.get(f"{CC}{path}", headers=headers)
    assert r.status_code == 200, (key, r.text)
    body = r.json()
    return body["counts"]["all"] if field == "counts" else body["total"]


async def _check_every_category(client, headers, *, test: bool) -> dict[str, int]:
    """Each count, each value of each breakdown, is the length of the list it opens; the
    breakdowns add up to the count; the count is what the category's own list counts."""
    p = {"include_test": str(test).lower()}
    over = (await client.get(f"{CC}/stats", headers=headers, params=p)).json()["categories"]
    totals = {}
    for cat in over:
        key = cat["key"]
        one = (await client.get(f"{CC}/stats/{key}", headers=headers, params=p)).json()
        assert one["total"] == cat["total"], key
        assert await _total(client, headers, key, **p) == cat["total"], key
        assert one["cut"] == [], key
        for name, groups in one["breakdown"].items():
            assert sum(g["count"] for g in groups) == cat["total"], (key, name)
            for g in groups:
                value = "-" if g["value"] is None else g["value"]
                assert await _total(client, headers, key, **p, **{name: value}) == g["count"], (
                    key,
                    name,
                    value,
                )
        # with a value chosen, the other breakdowns count the records with it: each count is
        # what clicking it lists
        first = next(((n, g[0]) for n, g in one["breakdown"].items() if g), None)
        if first:
            name, g = first
            v = {name: "-" if g["value"] is None else g["value"]}
            narrowed = (await client.get(f"{CC}/stats/{key}", headers=headers, params=p | v)).json()
            for other, groups in narrowed["breakdown"].items():
                if other == name:
                    continue
                assert sum(x["count"] for x in groups) == g["count"], (key, name, other)
                for x in groups[:3]:
                    w = {other: "-" if x["value"] is None else x["value"]}
                    assert await _total(client, headers, key, **p, **v, **w) == x["count"]
        if cat["parties"] is not None:
            assert cat["parties"] <= cat["total"] * max(1, len(one["by"])), key
        own = await _own_list(client, headers, key, test)
        if own is not None:
            if key == "trades":
                assert await _total(client, headers, key, **p, **WIDE) == own, key
            else:
                assert own == cat["total"], (key, own, cat["total"])
        totals[key] = cat["total"]
    return totals


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "seed", [_seed_markets, _seed_payments, _seed_certificates, _seed_listers, _seed_money]
)
async def test_every_count_is_the_list_it_opens(client, db, seed):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    await seed(client, db)
    # an empty text is no value: counted with the records that have none, and opened with "-"
    db("UPDATE properties SET country = '' WHERE id = (SELECT min(id::text)::uuid FROM properties)")
    real = await _check_every_category(client, admin, test=False)
    every = await _check_every_category(client, admin, test=True)
    assert all(every[k] >= real[k] for k in real)
    assert sum(real.values()) > 0


@pytest.mark.asyncio
async def test_parties_once_and_active_in_the_period(client, db):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    await _seed_markets(client, db)
    cats = {
        c["key"]: c
        for c in (await client.get(f"{CC}/stats", headers=admin, params=WIDE)).json()["categories"]
    }
    trades = cats["trades"]
    people = db(
        "SELECT count(DISTINCT p) FROM (SELECT buyer_id p FROM secondary_trades"
        " UNION ALL SELECT seller_id FROM secondary_trades) x"
    )[0][0]
    assert trades["total"] >= 1 and trades["parties"] == people
    # a provider took a position in the period; none in a period long gone
    assert cats["providers"]["active"] >= 1
    old = {"start": "2001-01-01", "end": "2001-01-31"}
    gone = {
        c["key"]: c
        for c in (await client.get(f"{CC}/stats", headers=admin, params=old)).json()["categories"]
    }
    assert gone["providers"]["active"] == 0
    # with no period there is no "active" figure, and the counts are not dated
    plain = (await client.get(f"{CC}/stats", headers=admin)).json()["categories"]
    assert all(c["active"] is None for c in plain)


@pytest.mark.asyncio
async def test_rows_open_their_records_and_hide_what_the_role_does_not_see(client, db):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    await _seed_markets(client, db)
    r = await client.get(f"{CC}/stats/trades/rows", headers=admin)
    seen = r.json()["rows"][0]
    assert seen["party"]["email"].endswith(".com") and seen["property"]["title"]
    # a role without personal data sees the party masked; one without the area, nothing
    db("INSERT INTO staff_roles (key, name, name_ar, sort) VALUES ('blind', 'Blind', 'ب', 99)")
    db(
        "INSERT INTO staff_role_areas (role_key, area, access)"
        " VALUES ('blind', 'after_sales', 'view')"
    )
    blind, _ = await staff(client, db, "blind@cc.com", roles=("blind",))
    row = (await client.get(f"{CC}/stats/trades/rows", headers=blind)).json()["rows"][0]
    assert row["party"]["email"] != seen["party"]["email"]
    assert row["party"]["name"] != seen["party"]["name"]
    assert (await client.get(f"{CC}/stats/payments", headers=blind)).status_code == 403
    keys = {c["key"] for c in (await client.get(f"{CC}/stats", headers=blind)).json()["categories"]}
    assert "trades" in keys and "payments" not in keys and "investors" not in keys


@pytest.mark.asyncio
async def test_bad_requests_are_refused(client, db):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    for path, params, code in (
        ("/stats/nope", {}, 404),
        ("/stats/holdings/rows", {"month": "2026-01"}, 422),
        ("/stats/developers/rows", {"state": "x"}, 422),
        ("/stats/payments/rows", {"month": "2026-13"}, 422),
        ("/stats/payments/rows", {"month": "9999-12"}, 422),
        ("/stats/payments", {"month": "x"}, 422),
        ("/stats/developers", {"country": "AE"}, 422),
        ("/stats/payments/rows", {"offset": -1}, 422),
        ("/stats", {"start": "2026-02-01", "end": "2026-01-01"}, 422),
    ):
        r = await client.get(f"{CC}{path}", headers=admin, params=params)
        assert r.status_code == code, (path, params, r.text)


@pytest.mark.asyncio
async def test_active_counts_real_sales_only(client, db):
    """A developer or owner is active for a sale in the period: test buyers left out unless
    asked for; a plan taken over whole is still the sale its buyer made, and a part taken out
    of a plan is not a sale of its own."""
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    await _seed_listers(client, db)

    async def active(test: bool) -> int:
        r = await client.get(
            f"{CC}/stats", headers=admin, params=WIDE | {"include_test": str(test).lower()}
        )
        return next(c for c in r.json()["categories"] if c["key"] == "developers")["active"]

    assert await active(False) >= 1
    db(
        "UPDATE users SET is_test = true WHERE id IN (SELECT user_id FROM investments"
        " UNION SELECT investor_id FROM installment_plans)"
    )
    assert await active(False) == 0
    assert await active(True) >= 1
    db("UPDATE investments SET status = 'cancelled'")
    assert await active(True) >= 1  # the plans started
    db("UPDATE installment_plans SET holder_since = now()")
    assert await active(True) >= 1  # taken over whole: still the sales their buyers made
    pid, uid = db("SELECT property_id, investor_id FROM installment_plans LIMIT 1")[0]
    root = db(
        "INSERT INTO installment_plans (investor_id, property_id, units_total, unit_price,"
        " down_payment_pct, duration_months, fee_rate, management_fee_rate, status)"
        " VALUES (:u, :p, 1, 100, 25, 3, 4, 1, 'cancelled') RETURNING id",
        u=uid,
        p=pid,
    )[0][0]
    db("UPDATE installment_plans SET parent_plan_id = :r WHERE id <> :r", r=root)
    assert await active(True) == 0  # every plan now a part of one that never started
