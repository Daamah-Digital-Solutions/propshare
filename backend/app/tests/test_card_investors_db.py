"""Client (2026-12-03, as on Capimax BRX): a listing's funding and investors.

* What the platform counts: the units sold from the listing (purchases that went through plus
  started installment plans) over all its units, and the different people behind them. A resale
  between investors is not counted, so it never inflates the figures.
* What the admin enters on the Listing Editor: funding and investors from sales outside the
  platform, both optional (blank = 0).
* The card and the property page show the larger of the two, recomputed on every read, so a
  purchase moves them at once."""

from __future__ import annotations

import uuid

import pytest

from app.tests.test_developer_profile_db import _prop
from app.tests.test_listing_editor_ux_db import CREATE_FORM, _admin_session, _create


def _user(db) -> str:
    uid = str(uuid.uuid4())
    db(
        "INSERT INTO users (id, email, full_name) VALUES (:i, :e, 'Investor')",
        i=uid,
        e=f"c-{uid[:8]}@x.com",
    )
    return uid


def _bought(db, uid: str, pid: str, units: int, status: str = "confirmed") -> None:
    db(
        "INSERT INTO investments (user_id, property_id, units, amount, status) "
        "VALUES (:u, :p, :n, :a, :s)",
        u=uid,
        p=pid,
        n=units,
        a=units * 100,
        s=status,
    )


def _plan(db, uid: str, pid: str, units: int, status: str = "active") -> None:
    db(
        "INSERT INTO installment_plans (investor_id, property_id, units_total, unit_price, "
        "down_payment_pct, duration_months, fee_rate, management_fee_rate, status) "
        "VALUES (:u, :p, :n, 100, 20, 12, 4, 1, :s)",
        u=uid,
        p=pid,
        n=units,
        s=status,
    )


async def _shown(client, pid: str) -> tuple[dict, dict]:
    items = (await client.get("/api/v1/properties")).json()["items"]
    card = next(i for i in items if i["id"] == pid)
    detail = (await client.get(f"/api/v1/properties/{pid}")).json()
    return card, detail


@pytest.mark.asyncio
async def test_the_platform_counts_units_sold_from_the_listing_and_the_people_behind_them(
    client, db
):
    pid = _prop(db, title="Count Tower")  # 1000 units
    twice, payer, done, waiting = _user(db), _user(db), _user(db), _user(db)
    _bought(db, twice, pid, 3)
    _bought(db, twice, pid, 2)  # bought again: still one investor
    _plan(db, payer, pid, 10)  # an installment plan running: its units are sold
    _plan(db, done, pid, 5, status="completed")
    _bought(db, waiting, pid, 50, status="pending")  # not paid: not counted
    _plan(db, waiting, pid, 40, status="expired")  # never started: not counted
    # a resale between investors moves units, it does not sell more of the listing
    buyer = _user(db)
    db(
        "INSERT INTO ownership_ledger (user_id, property_id, units, unit_price, reason) "
        "VALUES (:u, :p, 2, 100, 'secondary_purchase')",
        u=buyer,
        p=pid,
    )
    db("UPDATE properties SET investors_count = 99 WHERE id = :p", p=pid)  # the old running count

    card, detail = await _shown(client, pid)
    for shown in (card, detail):
        assert shown["investors_count"] == 3
        assert shown["funded_pct"] == pytest.approx(2.0)  # 20 of 1000 units

    # a new purchase shows on the very next read, nothing to refresh by hand
    _bought(db, _user(db), pid, 1)
    card, detail = await _shown(client, pid)
    assert card["investors_count"] == 4 and detail["investors_count"] == 4
    assert card["funded_pct"] == pytest.approx(2.1)


@pytest.mark.asyncio
async def test_a_new_listing_reads_a_fraction_of_a_percent_not_zero(client, db):
    pid = _prop(db, title="Big Tower")
    db("UPDATE properties SET total_units = 25000, available_units = 24999 WHERE id = :p", p=pid)
    _bought(db, _user(db), pid, 1)
    card, _ = await _shown(client, pid)
    assert card["funded_pct"] == pytest.approx(0.004)  # the site writes <0.01%; 10 units: 0.04%


@pytest.mark.asyncio
async def test_the_larger_of_the_entered_and_the_counted_figures_is_shown(client, db):
    pid = _prop(db, title="Mixed Tower")
    db(
        "UPDATE properties SET entered_funded_pct = 35, entered_investors = 12 WHERE id = :p",
        p=pid,
    )
    _bought(db, _user(db), pid, 100)  # 10% on the platform, 1 investor
    card, detail = await _shown(client, pid)
    for shown in (card, detail):
        assert shown["funded_pct"] == pytest.approx(35.0)
        assert shown["investors_count"] == 12

    # the platform overtakes what was entered: its own figures show, live
    for _ in range(13):
        _bought(db, _user(db), pid, 30)
    card, detail = await _shown(client, pid)
    assert card["funded_pct"] == pytest.approx(49.0) and card["investors_count"] == 14
    assert detail["funded_pct"] == pytest.approx(49.0) and detail["investors_count"] == 14


@pytest.mark.asyncio
async def test_the_listing_editor_takes_both_figures_optionally(client, db):
    await _admin_session(client, db)
    pid = await _create(client, db)  # 32,000 units
    ed = f"/admin/listing/{pid}"
    page = (await client.get(ed)).text
    assert "Already funded outside the platform (%)" in page
    assert "Investors outside the platform" in page
    assert "Sold on the platform now: 0%. Investors see 0%." in page

    # created with the boxes blank: 0
    assert db("SELECT entered_funded_pct, entered_investors FROM properties WHERE id=:i", i=pid)[
        0
    ] == (0, 0)

    form = {**CREATE_FORM, "entered_funded_pct": "35.5", "entered_investors": "12"}
    r = await client.post(ed, data={"action": "save_core", **form})
    assert r.status_code == 200 and "Listing details saved" in r.text
    assert db("SELECT entered_funded_pct, entered_investors FROM properties WHERE id=:i", i=pid)[
        0
    ] == (35.5, 12)
    assert "Investors see 35.5%." in r.text and "Investors see 12." in r.text
    assert 'value="35.5"' in r.text and 'value="12"' in r.text

    # they stay entered once investors hold units (they are not part of the offering lock)
    _bought(db, _user(db), pid, 320)  # 1% on the platform
    form["entered_investors"] = "15"
    r = await client.post(ed, data={"action": "save_core", **form})
    assert r.status_code == 200 and "Listing details saved" in r.text
    assert "Sold on the platform now: 1%. Investors see 35.5%." in r.text

    # out of range: a sentence naming the field, nothing saved
    r = await client.post(ed, data={"action": "save_core", **form, "entered_funded_pct": "120"})
    assert r.status_code == 400
    assert "Already funded outside the platform (%): must be between 0 and 100" in r.text
    r = await client.post(ed, data={"action": "save_core", **form, "entered_investors": "2.5"})
    assert (
        r.status_code == 400 and "Investors outside the platform: must be a whole number" in r.text
    )
    assert db("SELECT entered_investors FROM properties WHERE id=:i", i=pid)[0][0] == 15

    # emptied again: back to 0 and to the platform's own figures
    r = await client.post(
        ed, data={"action": "save_core", **form, "entered_funded_pct": "", "entered_investors": ""}
    )
    assert r.status_code == 200
    assert db("SELECT entered_funded_pct, entered_investors FROM properties WHERE id=:i", i=pid)[
        0
    ] == (0, 0)
