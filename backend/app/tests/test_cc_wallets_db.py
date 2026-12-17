"""S-39 / S-40: the wallets list and a wallet's statement, AC-17 (P4-3)."""

from __future__ import annotations

import datetime as dt

import pytest

from app.tests.cc_helpers import staff
from app.tests.test_cc_markets_db import _get, _register


def _withdrawal(db, uid, amount, status) -> object:
    return db(
        "INSERT INTO withdrawals (user_id, amount, method, provider, status)"
        " VALUES (:u, :a, 'bank', 'manual', :s) RETURNING id",
        u=uid,
        a=amount,
        s=status,
    )[0][0]


def _entry(db, uid, amount, days_ago, *, source="payment", kind="deposit", source_id=None):
    """A wallet entry; a deposit's source is a real payment row made here."""
    if source == "payment" and source_id is None:
        source_id = db(
            "INSERT INTO payments (user_id, provider, amount, currency, status, purpose)"
            " VALUES (:u, 'stripe', :a, 'USD', 'succeeded', 'deposit') RETURNING id",
            u=uid,
            a=amount,
        )[0][0]
    db(
        "INSERT INTO transactions (user_id, type, amount, status, source_type, source_id,"
        " created_at) VALUES (:u, CAST(:k AS transaction_type), :a, 'completed', :s, :sid,"
        " now() - make_interval(days => CAST(:d AS int)))",
        u=uid,
        k=kind,
        a=amount,
        s=source,
        sid=source_id,
        d=days_ago,
    )


async def _seed(client, db) -> dict:
    ids = {}
    for key, email, name in (
        ("laila", "laila@inv.com", "Laila Hassan"),
        ("omar", "omar@inv.com", "Omar Said"),
        ("sara", "sara@inv.com", "Sara Ali"),
        ("tess", "tess@inv.com", "Tess Test"),
    ):
        ids[key] = await _register(client, db, email, name)
    db("UPDATE users SET is_test = true WHERE id = :u", u=ids["tess"])
    # Laila: 500 in 40 days ago, 200 paid out 5 days ago -> 300, as her wallet says
    _entry(db, ids["laila"], 500, 40)
    paid = _withdrawal(db, ids["laila"], 200, "completed")
    _entry(db, ids["laila"], -200, 5, source="withdrawal", kind="withdrawal", source_id=paid)
    db("UPDATE wallets SET balance = 300 WHERE user_id = :u", u=ids["laila"])
    # Omar: the wallet says 100, the ledger 90, and one entry names no source
    _entry(db, ids["omar"], 90, 3, source=None)
    db("UPDATE wallets SET balance = 100 WHERE user_id = :u", u=ids["omar"])
    # Sara: 50 in, 50 held for a withdrawal still under review
    _entry(db, ids["sara"], 50, 10)
    held = _withdrawal(db, ids["sara"], 50, "pending_review")
    _entry(db, ids["sara"], -50, 2, source="withdrawal", kind="withdrawal", source_id=held)
    db("UPDATE wallets SET balance = 0, pending_balance = 50 WHERE user_id = :u", u=ids["sara"])
    db("UPDATE wallets SET balance = 9 WHERE user_id = :u", u=ids["tess"])
    _entry(db, ids["tess"], 9, 1)
    return ids


@pytest.mark.asyncio
async def test_the_wallets_list_checks_each_wallet_against_its_ledger(client, db):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    ids = await _seed(client, db)

    r = (await _get(client, admin, "/wallets")).json()
    # Laila, Omar, Sara + the admin's own wallet; Tess (test) left out
    assert r["wallets"] == 4
    assert (r["available"], r["held"]) == ("400.00", "50.00")
    assert r["lists"] == {"balance": 2, "held": 1, "mismatch": 1, "unknown_source": 1}
    by = {x["id"]: x for x in r["rows"]}
    assert by[str(ids["laila"])]["difference"] == "0.00"
    omar = by[str(ids["omar"])]
    assert (omar["ledger"], omar["difference"], omar["unknown_entries"]) == ("90.00", "10.00", 1)
    sara = by[str(ids["sara"])]
    assert (sara["held"], sara["in_flight"], sara["held_difference"]) == ("50.00", "50.00", "0.00")
    assert r["rows"][0]["id"] == str(ids["laila"])  # largest first

    mism = (await _get(client, admin, "/wallets", has="mismatch")).json()
    assert [x["id"] for x in mism["rows"]] == [str(ids["omar"])]
    t = (await _get(client, admin, "/wallets", include_test="true")).json()
    assert t["wallets"] == 5
    assert (await _get(client, admin, "/wallets", has="rich")).status_code == 422

    csv = await _get(client, admin, "/wallets/export.csv", has="unknown_source")
    assert csv.status_code == 200 and "Omar Said" in csv.text and "Laila" not in csv.text


@pytest.mark.asyncio
async def test_a_wallet_statement_opens_moves_and_closes_on_the_balance(client, db):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    ids = await _seed(client, db)

    today = dt.datetime.now(dt.UTC).date()
    start = (today - dt.timedelta(days=20)).isoformat()
    end = (today - dt.timedelta(days=1)).isoformat()
    s = (await _get(client, admin, f"/wallets/{ids['laila']}", start=start, end=end)).json()
    # AC-17: 500 before the period, -200 in it, nothing after: 300 = the wallet
    assert (s["opening"], s["money_out"], s["closing"]) == ("500.00", "-200.00", "300.00")
    assert s["ties_to_wallet"] is True and s["difference"] == "0.00"
    assert [e["source_type"] for e in s["entries"]] == ["withdrawal"]
    assert s["entries"][0]["running"] == "300.00"

    whole = (await _get(client, admin, f"/wallets/{ids['laila']}")).json()
    assert whole["opening"] == "0.00" and len(whole["entries"]) == 2

    o = (await _get(client, admin, f"/wallets/{ids['omar']}")).json()
    assert o["ties_to_wallet"] is False and o["difference"] == "10.00"
    assert o["unknown_entries"] == 1

    bad = await _get(client, admin, f"/wallets/{ids['laila']}", start=end, end=start)
    assert bad.status_code == 422
    assert (await _get(client, admin, "/wallets/not-an-id")).status_code == 404
    # the last date there is: refused, not a server error
    last = await _get(client, admin, f"/wallets/{ids['laila']}", end="9999-12-31")
    assert last.status_code == 422


@pytest.mark.asyncio
async def test_wallets_need_finance_and_hide_names_from_a_role_that_does_not_see_them(client, db):
    await staff(client, db, "admin@x.com", admin=True)
    ids = await _seed(client, db)
    db("INSERT INTO staff_roles (key, name, name_ar, sort) VALUES ('fv', 'Fv', 'مالية', 99)")
    db("INSERT INTO staff_role_areas (role_key, area, access) VALUES ('fv', 'finance', 'view')")
    fv, _ = await staff(client, db, "fv@x.com", roles=("fv",))
    r = (await _get(client, fv, "/wallets")).json()
    assert "Laila" not in str(r) and r["wallets"] == 5  # fv's own wallet is in it too
    s = (await _get(client, fv, f"/wallets/{ids['laila']}")).json()
    assert "Laila" not in str(s["party"])
    assert (await _get(client, fv, "/wallets/export.csv")).status_code == 403

    cs, _ = await staff(client, db, "cs@x.com", roles=("customer_service",))
    assert (await _get(client, cs, "/wallets")).status_code == 403
    assert (await _get(client, cs, f"/wallets/{ids['laila']}")).status_code == 403
