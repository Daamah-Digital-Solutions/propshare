"""S-10: the investor list and its four counts (P3-1, K-01 … K-04)."""

from __future__ import annotations

import csv
import io

import pytest

from app.tests.cc_helpers import staff

SEGMENTS = ("registered", "verified", "bought", "holding")


async def _register(client, db, email: str, **extra) -> object:
    r = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "Passw0rd!23", "full_name": email.split("@")[0]},
    )
    assert r.status_code == 201, r.text
    uid = db("SELECT id FROM users WHERE email = :e", e=email)[0][0]
    sets = ", ".join(f"{k} = :{k}" for k in extra)
    if sets:
        db(f"UPDATE users SET {sets} WHERE id = :u", u=uid, **extra)
    return uid


def _property(db) -> object:
    return db(
        "INSERT INTO properties (title, location, property_type, total_value, unit_price, slug)"
        " VALUES ('Marina Heights', 'Dubai', 'residential', 1000000, 100, 'marina-heights')"
        " RETURNING id"
    )[0][0]


def _bought(db, uid, pid, status="confirmed", units=5) -> None:
    db(
        "INSERT INTO investments (user_id, property_id, units, amount, status)"
        " VALUES (:u, :p, :n, :a, :s)",
        u=uid,
        p=pid,
        n=units,
        a=units * 100,
        s=status,
    )


def _units(db, uid, pid, units: int) -> None:
    db(
        "INSERT INTO ownership_ledger (user_id, property_id, units, unit_price, reason)"
        " VALUES (:u, :p, :n, 100, 'purchase')",
        u=uid,
        p=pid,
        n=units,
    )


def _plan(
    db, uid, pid, status: str, *, parent=None, taken_over: bool = False, started_by=None
) -> object:
    """A plan ``uid`` holds; ``started_by``: the person who started it, when not ``uid``."""
    return db(
        "INSERT INTO installment_plans (investor_id, property_id, units_total, unit_price,"
        " down_payment_pct, duration_months, fee_rate, management_fee_rate, status,"
        " parent_plan_id, holder_since, first_investor_id)"
        " VALUES (:u, :p, 4, 100, 20, 12, 4, 1, :s, :parent,"
        " CASE WHEN :taken THEN now() END, :first) RETURNING id",
        u=uid,
        p=pid,
        s=status,
        parent=parent,
        taken=taken_over,
        first=started_by,
    )[0][0]


def _kyc(db, uid, status: str) -> None:
    """Registration opens a pending check; this moves it on."""
    db("UPDATE kyc_verifications SET status = :s WHERE user_id = :u", u=uid, s=status)


async def _seed(client, db) -> dict:
    """Seven investors, each in a known place on the four counts, and one broker."""
    pid = _property(db)
    ids = {}
    ids["new"] = await _register(client, db, "new@inv.com", country_of_residence="AE")
    ids["verified"] = await _register(
        client, db, "verified@inv.com", country_of_residence="EG", signup_source="google"
    )
    _kyc(db, ids["verified"], "verified")
    ids["holder"] = await _register(client, db, "holder@inv.com", country_of_residence="AE")
    _kyc(db, ids["holder"], "verified")
    _bought(db, ids["holder"], pid)
    _units(db, ids["holder"], pid, 5)
    ids["planner"] = await _register(client, db, "planner@inv.com")
    _kyc(db, ids["planner"], "submitted")
    started = _plan(db, ids["planner"], pid, "active")
    _plan(db, ids["planner"], pid, "cancelled")
    ids["sold"] = await _register(client, db, "sold@inv.com")  # bought, sold it all
    _bought(db, ids["sold"], pid, status="completed", units=3)
    _units(db, ids["sold"], pid, 3)
    _units(db, ids["sold"], pid, -3)
    ids["unpaid"] = await _register(client, db, "unpaid@inv.com")  # never went through
    _bought(db, ids["unpaid"], pid, status="pending")
    _bought(db, ids["unpaid"], pid, status="expired")
    _plan(db, ids["unpaid"], pid, "cancelled")
    ids["test"] = await _register(client, db, "team@inv.com", is_test=True)
    _kyc(db, ids["test"], "verified")
    _bought(db, ids["test"], pid)
    _units(db, ids["test"], pid, 5)
    # bought with reinvested returns only: no purchase row, a ledger line (data dictionary)
    ids["reinvestor"] = await _register(client, db, "reinvestor@inv.com", phone="+971 50 123 4567")
    db(
        "INSERT INTO ownership_ledger (user_id, property_id, units, unit_price, reason)"
        " VALUES (:u, :p, 2, 100, 'reinvest')",
        u=ids["reinvestor"],
        p=pid,
    )
    # took a part of another's plan, and took a whole plan over: neither is a purchase
    ids["part"] = await _register(client, db, "part@inv.com")
    _plan(db, ids["part"], pid, "active", parent=started)
    ids["taker"] = await _register(client, db, "taker@inv.com")
    _plan(db, ids["taker"], pid, "active", taken_over=True, started_by=ids["planner"])
    # a closed account that bought: left out unless asked for
    ids["closed"] = await _register(client, db, "gone@inv.com")
    _bought(db, ids["closed"], pid)
    db("UPDATE users SET closed_at = now() WHERE id = :u", u=ids["closed"])
    ids["broker"] = await _register(client, db, "broker@inv.com")
    for client_key in ("holder", "new"):
        db(
            "INSERT INTO broker_referrals (broker_id, client_id) VALUES (:b, :c)",
            b=ids["broker"],
            c=ids[client_key],
        )
    return ids


async def _counts(client, headers, **params) -> dict:
    r = await client.get("/api/v1/cc/investors/counts", headers=headers, params=params)
    assert r.status_code == 200, r.text
    return {c["segment"]: c["value"] for c in r.json()["counts"]}


async def _list(client, headers, segment: str, **params) -> dict:
    r = await client.get(
        "/api/v1/cc/investors", headers=headers, params={"segment": segment, **params}
    )
    assert r.status_code == 200, r.text
    return r.json()


@pytest.mark.asyncio
async def test_each_count_is_its_list_under_every_filter(client, db):
    admin, admin_id = await staff(client, db, "admin@x.com", admin=True)
    _, fin_id = await staff(client, db, "fin@x.com", roles=("finance",))
    ids = await _seed(client, db)

    counts = await _counts(client, admin)
    lists = {s: await _list(client, admin, s, limit=200) for s in SEGMENTS}
    for s in SEGMENTS:
        assert counts[s] == lists[s]["total"] == len(lists[s]["rows"]), s

    named = {str(v): k for k, v in ids.items()}
    named |= {str(admin_id): "admin (staff)", str(fin_id): "finance (staff)"}

    def who(segment: str) -> set[str]:
        return {named[r["id"]] for r in lists[segment]["rows"]}

    # staff (the admin, a Control Center role) are not investors; closed and test accounts out
    assert who("registered") == {
        "new", "verified", "holder", "planner", "sold", "unpaid", "broker", "reinvestor",
        "part", "taker",
    }  # fmt: skip
    assert who("verified") == {"verified", "holder"}
    assert who("bought") == {"holder", "planner", "sold", "reinvestor"}
    assert who("holding") == {"holder", "reinvestor"}

    # every filter narrows the count and its list alike
    broker = str(ids["broker"])
    for params in (
        {"country": "ae"},
        {"country": "none"},
        {"source": "google"},
        {"kyc": "verified"},
        {"kyc": "none"},
        {"broker": broker},
        {"include_test": "true"},
        {"include_closed": "true"},
        {"q": "inv.com"},
    ):
        c = await _counts(client, admin, **params)
        for s in SEGMENTS:
            assert c[s] == (await _list(client, admin, s, **params))["total"], (params, s)
    assert (await _counts(client, admin, country="AE"))["registered"] == 2
    assert (await _counts(client, admin, broker=broker)) == {
        "registered": 2,
        "verified": 1,
        "bought": 1,
        "holding": 1,
    }
    with_test = await _counts(client, admin, include_test="true")
    assert with_test["holding"] == counts["holding"] + 1
    with_closed = await _counts(client, admin, include_closed="true")
    assert with_closed["registered"] == counts["registered"] + 1
    assert with_closed["bought"] == counts["bought"] + 1
    # the filter lists hold no test or closed account's values
    f = (await client.get("/api/v1/cc/investors/facets", headers=admin)).json()
    assert f["countries"] == ["AE", "EG"]

    row = next(r for r in lists["holding"]["rows"] if r["id"] == str(ids["holder"]))
    assert row["broker"]["email"] == "broker@inv.com" and row["kyc"] == "verified"
    assert row["bought"] and row["holding"] and row["country"] == "AE"

    r = await client.get("/api/v1/cc/investors/counts", headers=admin, params={"kyc": "maybe"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "CC_BAD_FILTER"
    r = await client.get("/api/v1/cc/investors", headers=admin, params={"segment": "rich"})
    assert r.status_code == 422


@pytest.mark.asyncio
async def test_the_download_is_the_list_hidden_as_on_screen_and_logged(client, db):
    """A role with the parties area and downloads but not personal data (none is seeded, so
    one is made): it sees and downloads the list masked, and finds a person by id only."""
    db(
        "INSERT INTO staff_roles (key, name, name_ar, sort)"
        " VALUES ('reader', 'Reader', 'قارئ', 99);"
        " INSERT INTO staff_role_areas (role_key, area, access, can_export)"
        " VALUES ('reader', 'parties', 'view', true)"
    )
    reader, reader_id = await staff(client, db, "reader@x.com", roles=("reader",))
    exe, _ = await staff(client, db, "exe@x.com", roles=("executive",))
    ids = await _seed(client, db)

    rows = (await _list(client, reader, "holding"))["rows"]
    holder = next(r for r in rows if r["id"] == str(ids["holder"]))
    assert holder["email"] == "h•••@inv.com" and holder["broker"]["email"] == "b•••@inv.com"
    for path in ("/investors", "/investors/counts", "/investors/export.csv"):
        r = await client.get(f"/api/v1/cc{path}", headers=reader, params={"q": "holder"})
        assert r.status_code == 422, path  # a hit would confirm a hidden person
    # phone kept to its last digits; a broker in the filter list hidden, told apart by its id
    rein = (await _list(client, reader, "registered", q=str(ids["reinvestor"])))["rows"][0]
    assert rein["phone"] != "+971 50 123 4567" and "123" not in rein["phone"][:-3]
    f = (await client.get("/api/v1/cc/investors/facets", headers=reader)).json()
    assert f["brokers"] == [{"id": str(ids["broker"]), "name": "b•••", "email": "b•••@inv.com"}]
    by_id = await _list(client, reader, "registered", q=str(ids["holder"]))
    assert [r["id"] for r in by_id["rows"]] == [str(ids["holder"])]

    r = await client.get(
        "/api/v1/cc/investors/export.csv",
        headers=reader,
        params={"segment": "bought", "country": "AE"},
    )
    assert r.status_code == 200, r.text
    assert r.headers["content-disposition"].startswith('attachment; filename="investors-')
    lines = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"))))
    assert lines[0][1].startswith("Investors who bought (K-03): ")
    assert lines[1] == ["Filters", "list=bought; country=AE"]
    assert lines[4] == ["Rows", "1"]
    assert lines[8][:3] == [str(ids["holder"]), "h•••", "h•••@inv.com"]
    # the screen's words: the check, how they signed up, and the broker told apart by its id
    assert lines[8][5:8] == ["Verified", "Email", f"b••• · b•••@inv.com ({str(ids['broker'])[:8]})"]
    assert "holder@inv.com" not in r.content.decode("utf-8-sig")
    logged = db("SELECT actor_id, entity_type, after FROM audit_log WHERE action = 'cc.export'")
    assert logged == [
        (reader_id, "user", {"list": "investors", "filters": "list=bought; country=AE", "rows": 1})
    ]

    # no download right, no area: refused
    db("UPDATE staff_role_areas SET can_export = false WHERE role_key = 'reader'")
    r = await client.get("/api/v1/cc/investors/export.csv", headers=reader)
    assert r.status_code == 403 and r.json()["error"]["details"]["needs"] == "export"
    for path in ("/investors", "/investors/counts", "/investors/facets"):
        r = await client.get(f"/api/v1/cc{path}", headers=exe)
        assert r.status_code == 403, path


@pytest.mark.asyncio
async def test_the_filters_offer_what_is_in_use(client, db):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    ids = await _seed(client, db)
    f = (await client.get("/api/v1/cc/investors/facets", headers=admin)).json()
    assert f["countries"] == ["AE", "EG"] and f["sources"] == ["email", "google"]
    assert [b["id"] for b in f["brokers"]] == [str(ids["broker"])]
    assert f["kyc"] == ["verified", "submitted", "rejected", "pending", "none"]
