"""P6-1 (K-01 … K-27; REQ-095 … REQ-099, AC-07): the executive dashboard's indicator engine.

Every card is worked out over the records it opens, so the records add up to it; a breakdown
adds up to it and each of its rows opens its own records; a figure of the period is compared
with the period just before, of the same length; test data is left out unless asked for; each
figure counts what the screen that already shows it counts; and a role that does not see
personal data sees it masked."""

from __future__ import annotations

import csv
import datetime as dt
import decimal
import io

import pytest

from app.services.control import dictionary, kpis
from app.tests.cc_helpers import staff
from app.tests.test_cc_after_sales_db import _seed as _seed_after_sales
from app.tests.test_cc_brokers_db import _seed as _seed_brokers
from app.tests.test_cc_investors_db import _seed as _seed_investors
from app.tests.test_cc_listers_db import _property, _register
from app.tests.test_cc_listers_db import _seed as _seed_listers
from app.tests.test_cc_markets_db import _seed as _seed_markets
from app.tests.test_cc_money_db import _seed as _seed_money
from app.tests.test_cc_payments_db import _seed as _seed_payments

CC = "/api/v1/cc"
CENT = decimal.Decimal("0.01")
TODAY = dt.datetime.now(dt.UTC).date()
WIDE = {"start": (TODAY - dt.timedelta(days=200)).isoformat(), "end": TODAY.isoformat()}
# the period just before WIDE, of the same length
BEFORE = {
    "start": (TODAY - dt.timedelta(days=401)).isoformat(),
    "end": (TODAY - dt.timedelta(days=201)).isoformat(),
}


def test_every_screen_names_real_figures_and_breakdowns():
    assert len(kpis.FIGURES) == len(kpis.FIGURES_LIST)  # no key twice
    for f in kpis.FIGURES_LIST:
        assert f.kpi in dictionary.BY_CODE, f.key
        keys = {c.key for c in f.columns}
        if f.unit == "money":
            assert "currency" in keys, f.key  # never added across currencies
        if f.of:
            assert f.of in keys, f.key
        for d in f.dims:
            assert d.col in keys and (d.label_col is None or d.label_col in keys), (f.key, d)
        assert f.order.startswith("r."), f.key
    for s in kpis.SCREENS_LIST:
        for c in s.cards:
            assert c in kpis.FIGURES, (s.key, c)
        for t in s.tables:
            f = kpis.FIGURES[t.figure]
            assert t.dim in {d.key for d in f.dims}, (s.key, t.key)
            assert (t.kpi or f.kpi) in dictionary.BY_CODE
    assert [s.code for s in kpis.SCREENS_LIST] == [f"S-0{i}" for i in range(1, 10)]


def _aggregate(f: kpis.Figure, cols: list[str], rows: list[list]) -> object:
    """The figure, added up from its records the way a reader of the list would."""
    recs = [dict(zip(cols, r, strict=True)) for r in rows]
    if f.unit == "money":
        by: dict[str, decimal.Decimal] = {}
        for r in recs:
            cur = r["currency"] or ""
            by[cur] = by.get(cur, decimal.Decimal(0)) + decimal.Decimal(r[f.of] or 0)
        return [{"currency": c, "value": str(v.quantize(CENT))} for c, v in sorted(by.items())]
    if f.measure == "count":
        return len(recs)
    if f.measure == "sum":
        return sum(int(r[f.of] or 0) for r in recs)
    seen = {r[f.of] for r in recs if r[f.of] is not None}
    if f.measure == "distinct":
        return len(seen)
    if f.measure == "avg":
        xs = [decimal.Decimal(r[f.of]) for r in recs if r[f.of] is not None]
        return str((sum(xs) / len(xs)).quantize(CENT)) if xs else None
    assert f.measure == "per"
    return str((decimal.Decimal(len(recs)) / len(seen)).quantize(CENT)) if seen else None


async def _records(client, headers, key: str, params: dict, **more) -> dict:
    r = await client.get(
        f"{CC}/kpis/{key}/records", headers=headers, params=params | {"limit": 200} | more
    )
    assert r.status_code == 200, (key, r.text)
    body = r.json()
    assert body["total"] == len(body["rows"]), key  # the seeds fit one page
    return body


def _additive(f: kpis.Figure) -> bool:
    return f.measure in ("count", "sum")


def _usd(v: list[dict]) -> str:
    return next((x["value"] for x in v if x["currency"] == "USD"), "0.00")


async def _check_every_card(client, headers, params: dict) -> dict[str, object]:
    """AC-07: each figure is what its records add up to, each card is that figure, a breakdown
    adds up to it and each of its rows opens records that add up to the row."""
    values: dict[str, object] = {}
    for f in kpis.FIGURES_LIST:
        body = await _records(client, headers, f.key, params)
        cols = [c["key"] for c in body["columns"]]
        assert _aggregate(f, cols, body["rows"]) == body["value"], f.key
        values[f.key] = body["value"]
    for s in kpis.SCREENS_LIST:
        r = await client.get(f"{CC}/dashboard/{s.key}", headers=headers, params=params)
        assert r.status_code == 200, (s.key, r.text)
        out = r.json()
        assert [c["key"] for c in out["cards"]] == list(s.cards)
        for card in out["cards"]:
            assert card["value"] == values[card["key"]], (s.key, card["key"])
            assert card["definition"]["label"] == dictionary.BY_CODE[card["kpi"]].label
        for t in out["tables"]:
            f = kpis.FIGURES[t["figure"]]
            assert t["total"] == values[f.key], t["key"]
            assert not t["more"]
            if _additive(f) and f.unit == "money":
                by: dict[str, decimal.Decimal] = {}
                for row in t["rows"]:
                    by[row["currency"]] = by.get(row["currency"], 0) + decimal.Decimal(
                        row["figure"]
                    )
                assert [
                    {"currency": c, "value": str(v.quantize(CENT))} for c, v in sorted(by.items())
                ] == t["total"], t["key"]
            elif _additive(f):
                assert sum(row["figure"] for row in t["rows"]) == t["total"], t["key"]
            for row in t["rows"][:3]:
                value = "-" if row["value"] is None else row["value"]
                one = await _records(client, headers, f.key, params, dim=t["dim"], value=value)
                got = one["value"]
                if f.unit == "money":
                    got = next(x["value"] for x in got if x["currency"] == row["currency"])
                assert got == row["figure"], (t["key"], value)
            if t["top"]:
                share = t["top_share"]
                if f.unit == "money":
                    totals = {x["currency"]: decimal.Decimal(x["value"]) for x in t["total"]}
                    assert [part["currency"] for part in share] == list(totals)
                    for part in share:
                        # the group with no value (no owner, no developer) is not one of the top
                        rows = [
                            x
                            for x in t["rows"]
                            if x["currency"] == part["currency"] and x["value"] is not None
                        ]
                        whole = totals[part["currency"]]
                        top = sum(decimal.Decimal(x["figure"]) for x in rows[: t["top"]])
                        want = None if whole == 0 else str((100 * top / whole).quantize(CENT))
                        assert part["pct"] == want, t["key"]
                else:
                    named = [x for x in t["rows"] if x["value"] is not None]
                    top = sum(x["figure"] for x in named[: t["top"]])
                    want = (
                        None
                        if not t["total"]
                        else str((decimal.Decimal(100 * top) / t["total"]).quantize(CENT))
                    )
                    assert share == [{"currency": None, "pct": want}], t["key"]
    return values


async def _check_compared(client, headers, params: dict, before: dict) -> None:
    """A figure of the period is compared with the period just before, of the same length; a
    figure of what stands now is not."""
    for s in kpis.SCREENS_LIST:
        out = (await client.get(f"{CC}/dashboard/{s.key}", headers=headers, params=params)).json()
        assert (out["previous_start"], out["previous_end"]) == (before["start"], before["end"])
        for card in out["cards"]:
            f = kpis.FIGURES[card["key"]]
            if not f.flow:
                assert card["previous"] is None and card["change"] is None, f.key
                continue
            was = (await _records(client, headers, f.key, before))["value"]
            assert card["previous"] == was, f.key
            if f.unit == "money":
                now = {x["currency"]: decimal.Decimal(x["value"]) for x in card["value"]}
                old = {x["currency"]: decimal.Decimal(x["value"]) for x in was}
                for ch in card["change"]:
                    a = now.get(ch["currency"], decimal.Decimal(0))
                    b = old.get(ch["currency"], decimal.Decimal(0))
                    assert decimal.Decimal(ch["value"]) == a - b, f.key
            elif f.unit in ("hours", "ratio"):
                if card["value"] is None or was is None:
                    assert card["change"] is None, f.key
                else:
                    diff = decimal.Decimal(card["value"]) - decimal.Decimal(was)
                    assert card["change"]["value"] == str(diff.quantize(CENT)), f.key
            else:
                assert card["change"]["value"] == card["value"] - was, f.key


async def _check_same_as_the_screens(client, headers, test: bool, values: dict) -> None:
    """Each figure counts what the screen that already shows it counts."""
    t = {"include_test": str(test).lower()}

    async def get(path, **params):
        r = await client.get(f"{CC}{path}", headers=headers, params=t | params)
        assert r.status_code == 200, (path, r.text)
        return r.json()

    inv = {c["segment"]: c["value"] for c in (await get("/investors/counts"))["counts"]}
    assert inv == {
        "registered": values["investors"],
        "verified": values["verified"],
        "bought": values["buyers"],
        "holding": values["holders"],
    }
    props = await get("/properties/counts")
    seg = {c["segment"]: c["value"] for c in props["counts"]}
    assert seg == {
        "all": values["listings"],
        "contracted": values["contracted"],
        "published": values["published"],
        "open": values["open"],
        "sold_out": values["sold_out"],
    }
    assert props["offered"] == values["offered"]
    sec = await get("/secondary", **WIDE)
    assert (
        sec["trades"],
        sec["sellers"],
        sec["buyers"],
        sec["units"],
        sec["value"],
        sec["plan_cash"],
        sec["avg_hours_to_trade"],
    ) == (
        values["trades"],
        values["trade_sellers"],
        values["trade_buyers"],
        values["trade_units"],
        _usd(values["trade_value"]),
        _usd(values["trade_plan_cash"]),
        values["offer_hours"],
    )
    liq = await get("/liquidity", **WIDE)
    assert (
        liq["incoming"],
        liq["fills"],
        liq["value"],
        liq["open_now"],
        liq["active_providers"],
    ) == (
        values["lp_received"],
        values["lp_bought"],
        _usd(values["lp_bought_value"]),
        values["lp_open"],
        values["lp_active_providers"],
    )
    money = await get("/money", **WIDE)
    rev = money["revenue"]
    assert (
        rev["net"],
        rev["earned_total"],
        rev["given_away_total"],
        rev["promotions_total"],
        money["client_money"]["total"],
    ) == (
        _usd(values["revenue"]),
        _usd(values["revenue_earned"]),
        _usd(values["revenue_given"]),
        _usd(values["promotions"]),
        _usd(values["client_money"]),
    )
    late = await get("/after-sales", kind="installments")
    assert late["counts"].get("overdue", 0) == values["overdue_count"]
    whole = {c["key"]: c for c in (await get("/stats"))["categories"]}
    period = {c["key"]: c for c in (await get("/stats", **WIDE))["categories"]}
    for key in ("developers", "owners", "brokers", "providers"):
        assert whole[key]["total"] == values[key], key
        assert period[key]["active"] == values["active_" + key], key


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "seed",
    [
        _seed_markets,
        _seed_listers,
        _seed_after_sales,
        _seed_money,
        _seed_payments,
        _seed_brokers,
        _seed_investors,
    ],
)
async def test_every_card_is_the_records_it_opens(client, db, seed):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    await seed(client, db)
    real = await _check_every_card(client, admin, WIDE)
    every = await _check_every_card(client, admin, WIDE | {"include_test": "true"})
    await _check_compared(client, admin, WIDE, BEFORE)
    await _check_same_as_the_screens(client, admin, False, real)
    await _check_same_as_the_screens(client, admin, True, every)
    for key, v in real.items():
        if isinstance(v, int) and kpis.FIGURES[key].measure in ("count", "sum"):
            assert every[key] >= v, key  # test data only ever adds


@pytest.mark.asyncio
async def test_the_period_and_the_one_before(client, db):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    prop = _property(db, "Marina Heights", "marina", "active", left=80)
    laila = await _register(client, db, "laila@inv.com", "Laila Hassan")
    omar = await _register(client, db, "omar@inv.com", "Omar Said")
    tess = await _register(client, db, "tess@inv.com", "Tess Test")
    db("UPDATE users SET is_test = true WHERE id = :u", u=tess)
    # Omar signed up in the period before
    db("UPDATE users SET created_at = now() - interval '45 days' WHERE id = :u", u=omar)
    for user, amount, days in ((laila, 500, 2), (laila, 300, 5), (omar, 200, 40), (omar, 1000, 70)):
        db(
            "INSERT INTO investments (user_id, property_id, units, amount, status, created_at)"
            " VALUES (:u, :p, 1, :a, 'confirmed', now() - make_interval(days => :d))",
            u=user,
            p=prop,
            a=amount,
            d=days,
        )
    # a test account's purchase: left out unless asked for
    db(
        "INSERT INTO investments (user_id, property_id, units, amount, status) VALUES"
        " (:u, :p, 1, 999, 'confirmed')",
        u=tess,
        p=prop,
    )
    # a plan Omar started 40 days ago, and a part of it Laila took over yesterday: one sale,
    # Omar's, when the plan was started (3 units of 100: 2 kept, 1 handed on)
    plan = db(
        "INSERT INTO installment_plans (investor_id, property_id, units_total, unit_price,"
        " down_payment_pct, duration_months, fee_rate, management_fee_rate, status, created_at)"
        " VALUES (:o, :p, 2, 100, 25, 3, 4, 1, 'active', now() - interval '40 days')"
        " RETURNING id",
        o=omar,
        p=prop,
    )[0][0]
    db(
        "INSERT INTO installment_plans (investor_id, property_id, units_total, unit_price,"
        " down_payment_pct, duration_months, fee_rate, management_fee_rate, status, created_at,"
        " parent_plan_id, holder_since) VALUES (:l, :p, 1, 100, 25, 3, 4, 1, 'active',"
        " now() - interval '1 day', :parent, now() - interval '1 day')",
        l=laila,
        p=prop,
        parent=plan,
    )
    month = {
        "start": (TODAY - dt.timedelta(days=29)).isoformat(),
        "end": TODAY.isoformat(),
    }
    out = (await client.get(f"{CC}/dashboard/sales", headers=admin, params=month)).json()
    assert out["previous_start"] == (TODAY - dt.timedelta(days=59)).isoformat()
    assert out["previous_end"] == (TODAY - dt.timedelta(days=30)).isoformat()
    cards = {c["key"]: c for c in out["cards"]}
    assert cards["sales"]["value"] == [{"currency": "USD", "value": "800.00"}]
    assert cards["sales"]["previous"] == [{"currency": "USD", "value": "500.00"}]
    assert cards["sales"]["change"] == [{"currency": "USD", "value": "300.00", "pct": "60.00"}]
    assert (cards["sales_count"]["value"], cards["sales_count"]["previous"]) == (2, 2)
    assert cards["sales_count"]["change"] == {"value": 0, "pct": "0.00"}
    kinds = next(t for t in out["tables"] if t["key"] == "sales_kind")["rows"]
    assert {r["value"]: r["figure"] for r in kinds} == {"purchase": "800.00"}
    # the plan part is part of its plan's sale: in the period before, Omar's, with all 3 units
    before = {"start": out["previous_start"], "end": out["previous_end"]}
    plans = await _records(client, admin, "sales", before, dim="kind", value="plan")
    cols = [c["key"] for c in plans["columns"]]
    assert [
        (r[cols.index("name")], r[cols.index("units")], r[cols.index("amount")])
        for r in plans["rows"]
    ] == [("Omar Said", 3, "300.00")]
    # with test data, Tess's purchase joins the period
    with_test = (
        await client.get(
            f"{CC}/dashboard/sales", headers=admin, params=month | {"include_test": "true"}
        )
    ).json()
    assert next(c for c in with_test["cards"] if c["key"] == "sales")["value"] == [
        {"currency": "USD", "value": "1799.00"}
    ]
    # Laila signed up in the period, Omar in the one before; Tess is a test account
    summary = (await client.get(f"{CC}/dashboard/summary", headers=admin, params=month)).json()
    new = next(c for c in summary["cards"] if c["key"] == "new_investors")
    assert (new["value"], new["previous"], new["change"]) == (1, 1, {"value": 0, "pct": "0.00"})
    stock = next(c for c in summary["cards"] if c["key"] == "investors")
    assert (stock["value"], stock["previous"], stock["change"], stock["flow"]) == (
        2,
        None,
        None,
        False,
    )
    # the last 30 days when no period is given
    plain = (await client.get(f"{CC}/dashboard/summary", headers=admin)).json()
    assert (plain["start"], plain["end"]) == (month["start"], month["end"])


@pytest.mark.asyncio
async def test_rights_masking_and_bad_requests(client, db):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    boss, _ = await staff(client, db, "boss@x.com", roles=("executive",))
    finance, _ = await staff(client, db, "money@x.com", roles=("finance",))
    await _seed_listers(client, db)
    # the executive opens the dashboard and its records, with names and emails masked
    r = await client.get(f"{CC}/dashboard", headers=boss)
    assert r.status_code == 200
    assert [s["code"] for s in r.json()["screens"]] == [f"S-0{i}" for i in range(1, 10)]
    seen = await _records(client, boss, "sales", WIDE)
    cols = [c["key"] for c in seen["columns"]]
    names = {row[cols.index("name")] for row in seen["rows"]}
    emails = {row[cols.index("email")] for row in seen["rows"]}
    assert names == {"L••• H•••", "O••• S•••"}
    assert emails == {"l•••@inv.com", "o•••@inv.com"}
    full = await _records(client, admin, "sales", WIDE)
    assert {row[cols.index("name")] for row in full["rows"]} == {"Laila Hassan", "Omar Said"}
    assert seen["value"] == full["value"]  # masking hides who, never how much
    # the owners in a breakdown are people: masked too
    s8 = (await client.get(f"{CC}/dashboard/concentration", headers=boss, params=WIDE)).json()
    owners = next(t for t in s8["tables"] if t["key"] == "top_owner")["rows"]
    assert all(r["label"] is None or "•••" in r["label"] for r in owners)
    # the executive downloads the records, with the definition and the period on top; the
    # download is in the audit log
    r = await client.get(f"{CC}/kpis/sales/export.csv", headers=boss, params=WIDE)
    assert r.status_code == 200, r.text
    text = r.content.decode("utf-8-sig")
    assert "Primary sales (K-12)" in text and "test data left out" in text
    body = list(csv.reader(io.StringIO(text)))
    assert ["O••• S•••" in row for row in body].count(True) == 1
    logged = db(
        "SELECT count(*) FROM audit_log WHERE action = 'cc.export'"
        " AND after->>'list' = 'kpi_records' AND entity_id = 'kpi:sales'"
    )[0][0]
    assert logged == 1  # the log says which figure's records left
    # the amounts are in the listing's currency: the file says so
    assert ["Currency", "As in the Currency column"] in list(csv.reader(io.StringIO(text)))
    # a role without the dashboard: refused everywhere
    for path in (
        "/dashboard",
        "/dashboard/summary",
        "/kpis/sales/records",
        "/kpis/sales/export.csv",
    ):
        assert (await client.get(f"{CC}{path}", headers=finance)).status_code == 403, path
    # unknown screens, figures and breakdowns, and periods that are not
    for path, params, code in (
        ("/dashboard/nothing", {}, 404),
        ("/kpis/nothing/records", {}, 404),
        ("/kpis/sales/records", {"dim": "colour", "value": "x"}, 422),
        ("/kpis/sales/records", {"start": "2026-02-01", "end": "2026-01-01"}, 422),
        ("/kpis/sales/records", {"start": "2000-01-01", "end": "2026-01-01"}, 422),
        ("/dashboard/sales", {"start": "0001-01-02", "end": "0001-01-03"}, 422),
    ):
        r = await client.get(f"{CC}{path}", headers=admin, params=params)
        assert r.status_code == code, (path, params, r.text)


@pytest.mark.asyncio
async def test_a_country_typed_two_ways_is_one_and_months_read_in_order(client, db):
    """S-07: the property's country typed in the listing editor is read as one country however
    it was written, and the records of that country open together; anything else is kept as
    typed, and empty is no country. A breakdown by month reads oldest first."""
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    laila = await _register(client, db, "laila@inv.com", "Laila Hassan")
    typed = {"UAE": 100, "United Arab Emirates": 200, " uae ": 400, "Atlantis": 800, "  ": 1600}
    for i, (country, amount) in enumerate(typed.items()):
        prop = _property(db, f"Listing {i}", f"listing-{i}", "active", left=50)
        db("UPDATE properties SET country = :c WHERE id = :p", c=country, p=prop)
        db(
            "INSERT INTO investments (user_id, property_id, units, amount, status, created_at)"
            " VALUES (:u, :p, 1, :a, 'confirmed', now() - make_interval(days => :d))",
            u=laila,
            p=prop,
            a=amount,
            d=5 if i % 2 else 70,
        )
    out = (await client.get(f"{CC}/dashboard/geography", headers=admin, params=WIDE)).json()
    rows = next(t for t in out["tables"] if t["key"] == "sales_property_country")["rows"]
    assert {r["value"]: r["figure"] for r in rows} == {
        "AE": "700.00",
        "Atlantis": "800.00",
        None: "1600.00",
    }
    uae = await _records(client, admin, "sales", WIDE, dim="property_country", value="AE")
    assert (uae["value"], uae["total"]) == ([{"currency": "USD", "value": "700.00"}], 3)
    at = [c["key"] for c in uae["columns"]].index("property_country")
    assert {r[at] for r in uae["rows"]} == {"AE"}
    # the listings by country read the same way
    listed = next(t for t in out["tables"] if t["key"] == "published_country")["rows"]
    assert {r["value"]: r["figure"] for r in listed} == {"AE": 3, "Atlantis": 1, None: 1}
    # months oldest first
    sales = (await client.get(f"{CC}/dashboard/sales", headers=admin, params=WIDE)).json()
    months = [
        r["value"] for r in next(t for t in sales["tables"] if t["key"] == "sales_month")["rows"]
    ]
    assert len(months) == 2 and months == sorted(months)


@pytest.mark.asyncio
async def test_a_plan_is_one_sale_by_the_person_who_started_it(client, db):
    """K-12 / K-13 / K-03 (``sales_rule``): a plan is one sale with the part taken out of it,
    made by the person who started it even after it changed hands, dated when its down payment
    was paid, at the full price (a Pronova discount is the platform's); a purchase is dated when
    it went through; money collected is the principal paid, by whoever held the plan then."""
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    prop = _property(db, "Marina Heights", "marina", "active", left=80)
    sara = await _register(client, db, "sara@inv.com", "Sara Ali")
    lena = await _register(client, db, "lena@inv.com", "Lena Provider")
    nour = await _register(client, db, "nour@inv.com", "Nour Adel")
    bob = await _register(client, db, "bob@inv.com", "Bob Broker")
    db("INSERT INTO broker_referrals (broker_id, client_id) VALUES (:b, :c)", b=bob, c=sara)
    db("UPDATE users SET is_test = true WHERE id = :u", u=lena)
    # Sara reserved a 4-unit plan 40 days ago with a Pronova discount and paid its down payment
    # 3 days ago; Lena (a liquidity provider, a test account) took the whole plan over
    # yesterday; Nour took one unit out of it today
    plan = db(
        "INSERT INTO installment_plans (investor_id, property_id, units_total, unit_price,"
        " down_payment_pct, duration_months, fee_rate, management_fee_rate, status, created_at,"
        " discount_amount, payment_method) VALUES (:s, :p, 4, 100, 25, 3, 4, 1, 'active',"
        " now() - interval '40 days', 5, 'pronova') RETURNING id",
        s=sara,
        p=prop,
    )[0][0]
    db(
        "INSERT INTO installment_payments (plan_id, seq, kind, due_date, base_amount,"
        " fee_amount, total_amount, vest_units, status, paid_at) VALUES"
        " (:p, 0, 'downpayment', current_date - 3, 75, 3, 78, 1, 'paid',"
        " now() - interval '3 days'),"
        " (:p, 1, 'installment', current_date + 27, 225, 9, 234, 2, 'scheduled', NULL)",
        p=plan,
    )
    db(
        "UPDATE installment_plans SET investor_id = :l, holder_since = now() - interval '1 day'"
        " WHERE id = :p",
        l=lena,
        p=plan,
    )
    part = db(
        "INSERT INTO installment_plans (investor_id, property_id, units_total, unit_price,"
        " down_payment_pct, duration_months, fee_rate, management_fee_rate, status,"
        " parent_plan_id, holder_since) VALUES (:n, :p, 1, 100, 25, 3, 4, 1, 'active', :parent,"
        " now()) RETURNING id",
        n=nour,
        p=prop,
        parent=plan,
    )[0][0]
    db(
        "INSERT INTO installment_payments (plan_id, seq, kind, due_date, base_amount,"
        " fee_amount, total_amount, vest_units, status, paid_at) VALUES"
        " (:p, 0, 'downpayment', current_date - 3, 25, 1, 26, 0, 'paid',"
        " now() - interval '3 days')",
        p=part,
    )
    db("UPDATE installment_plans SET units_total = 3 WHERE id = :p", p=plan)
    # Nour's purchase: reserved 35 days ago, confirmed 2 days ago: this month's sale
    db(
        "INSERT INTO investments (user_id, property_id, units, amount, status, created_at,"
        " confirmed_at) VALUES (:u, :p, 3, 300, 'confirmed', now() - interval '35 days',"
        " now() - interval '2 days')",
        u=nour,
        p=prop,
    )
    assert db("SELECT first_investor_id FROM installment_plans WHERE id = :p", p=plan)[0][0] == sara
    month = {"start": (TODAY - dt.timedelta(days=29)).isoformat(), "end": TODAY.isoformat()}
    sales = await _records(client, admin, "sales", month)
    cols = [c["key"] for c in sales["columns"]]
    got = sorted(
        (
            r[cols.index("kind")],
            r[cols.index("name")],
            r[cols.index("units")],
            r[cols.index("amount")],
        )
        for r in sales["rows"]
    )
    assert got == [("plan", "Sara Ali", 4, "400.00"), ("purchase", "Nour Adel", 3, "300.00")]
    out = (await client.get(f"{CC}/dashboard/sales", headers=admin, params=month)).json()
    cards = {c["key"]: c for c in out["cards"]}
    assert cards["sales_count"]["value"] == 2
    # nothing of it in the month the plan was reserved, nor the purchase
    assert cards["sales"]["previous"] == []
    buyers = await _records(client, admin, "sales_buyers", month)
    names = {r[[c["key"] for c in buyers["columns"]].index("name")] for r in buyers["rows"]}
    assert names == {"Sara Ali", "Nour Adel"}
    # the sale stays with the broker who referred Sara
    by_broker = (
        await client.get(f"{CC}/dashboard/concentration", headers=admin, params=month)
    ).json()
    rows = next(t for t in by_broker["tables"] if t["key"] == "broker_sales")["rows"]
    assert {r["label"]: r["figure"] for r in rows} == {"Bob Broker": "400.00", None: "300.00"}
    # money collected: the purchase and the down payment's principal in full, paid by Sara
    paid = await _records(client, admin, "collected", month)
    cols = [c["key"] for c in paid["columns"]]
    got = sorted((r[cols.index("name")], r[cols.index("amount")]) for r in paid["rows"])
    assert got == [("Nour Adel", "300.00"), ("Sara Ali", "25.00"), ("Sara Ali", "75.00")]
    # an installment is the payer's, as its wallet entry says: Lena paid one from her wallet
    # before the hand-over was dated, so it is hers, not the starter's
    paid_by_lena = db(
        "INSERT INTO installment_payments (plan_id, seq, kind, due_date, base_amount,"
        " fee_amount, total_amount, vest_units, status, paid_at) VALUES"
        " (:p, 2, 'installment', current_date - 2, 50, 2, 52, 0, 'paid',"
        " now() - interval '2 days') RETURNING id",
        p=plan,
    )[0][0]
    db(
        "INSERT INTO transactions (user_id, type, amount, description, status, source_type,"
        " source_id) VALUES (:u, 'investment', -50, 'Installment', 'completed',"
        " 'installment_payment', :s)",
        u=lena,
        s=paid_by_lena,
    )
    paid = await _records(client, admin, "collected", month, include_test="true")
    cols = [c["key"] for c in paid["columns"]]
    got = {r[cols.index("amount")]: r[cols.index("name")] for r in paid["rows"]}
    assert (got["50.00"], got["75.00"]) == ("Lena Provider", "Sara Ali")
    db("DELETE FROM transactions WHERE source_id = :s", s=paid_by_lena)
    db("DELETE FROM installment_payments WHERE id = :s", s=paid_by_lena)
    # K-03: Sara bought though Lena holds the plan; Lena took it over, she did not buy it
    bought = await _records(client, admin, "buyers", {}, include_test="true")
    names = {r[[c["key"] for c in bought["columns"]].index("name")] for r in bought["rows"]}
    assert names == {"Sara Ali", "Nour Adel"}


def test_a_change_from_a_negative_figure_reads_the_right_way():
    """Given away is negative: -100 last period, -50 now is 50 more, +50%, not -50%."""
    f = kpis.FIGURES["revenue_given"]
    got = kpis._change(
        f, [{"currency": "USD", "value": "-50.00"}], [{"currency": "USD", "value": "-100.00"}]
    )
    assert got == [{"currency": "USD", "value": "50.00", "pct": "50.00"}]
    assert kpis._change(kpis.FIGURES["sales_count"], 1, 2) == {"value": -1, "pct": "-50.00"}


@pytest.mark.asyncio
async def test_the_top_five_owners_are_owners(client, db):
    """K-22: the platform's own listings are not one of the top five owners: their sales stay
    in the whole, and the share is the owners' part of it."""
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    olga = await _register(client, db, "olga@x.com", "Olga Owner")
    laila = await _register(client, db, "laila@inv.com", "Laila Hassan")
    ours = _property(db, "Platform Tower", "platform", "active", left=50)
    hers = _property(db, "Owner Villa", "villa", "active", owner=olga, left=50)
    for prop, amount in ((ours, 900), (hers, 100)):
        db(
            "INSERT INTO investments (user_id, property_id, units, amount, status)"
            " VALUES (:u, :p, 1, :a, 'confirmed')",
            u=laila,
            p=prop,
            a=amount,
        )
    out = (await client.get(f"{CC}/dashboard/concentration", headers=admin, params=WIDE)).json()
    t = next(t for t in out["tables"] if t["key"] == "top_owner")
    assert t["top_share"] == [{"currency": "USD", "pct": "10.00"}]
    assert {r["value"]: r["figure"] for r in t["rows"]} == {str(olga): "100.00", None: "900.00"}
    rec = await _records(client, admin, "sales", WIDE)
    assert dt.datetime.fromisoformat(rec["at"]).tzinfo is not None  # when it was worked out
