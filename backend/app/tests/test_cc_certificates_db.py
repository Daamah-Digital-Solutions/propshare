"""S-41 / R-20: the certificates register and its watchlist (P3-9)."""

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


def _property(db, title: str, slug: str, test: bool = False) -> object:
    return db(
        "INSERT INTO properties (title, location, property_type, total_value, unit_price, slug,"
        " status, total_units, available_units, is_test) VALUES (:t, 'Dubai', 'residential',"
        " 10000, 100, :s, 'active', 100, 50, :x) RETURNING id",
        t=title,
        s=slug,
        x=test,
    )[0][0]


def _units(db, user, prop, units) -> None:
    db(
        "INSERT INTO ownership_ledger (user_id, property_id, units, unit_price, reason)"
        " VALUES (:u, :p, :n, 100, 'purchase')",
        u=user,
        p=prop,
        n=units,
    )


def _cert(db, n: int, user, prop, units, *, name, status="valid", payment="final", seen=0):
    return db(
        "INSERT INTO investment_certificates (number, verification_code, user_id, property_id,"
        " status, holder_name, holder_ref, property_title, units, ownership, unit_price, value,"
        " signature, payment_status, verification_count, source_type) VALUES (:n, :c, :u, :p,"
        " :st, :h, '****', (SELECT title FROM properties WHERE id = :p), :k, '1%', 100,"
        " :k * 100, 'sig', :pay, :seen, 'investment') RETURNING id",
        n=f"PS-2026-{n:05d}",
        c=f"code-{n}",
        u=user,
        p=prop,
        st=status,
        h=name,
        k=units,
        pay=payment,
        seen=seen,
    )[0][0]


async def _seed(client, db) -> dict:
    laila = await _register(client, db, "laila@inv.com", "Laila Hassan")
    omar = await _register(client, db, "omar@inv.com", "Omar Said")
    nour = await _register(client, db, "nour@inv.com", "Nour Adel")
    sara = await _register(client, db, "sara@inv.com", "Sara Nabil")
    hadi = await _register(client, db, "hadi@inv.com", "Hadi Fares")
    tess = await _register(client, db, "tess@test.com", "Tess Test")
    db("UPDATE users SET is_test = true WHERE id = :u", u=tess)
    marina = _property(db, "Marina Heights", "marina")
    creek = _property(db, "Creek Tower", "creek")
    sample = _property(db, "Sample Villa", "sample", test=True)
    # Laila: up to date (an older certificate superseded)
    _units(db, laila, marina, 10)
    _cert(db, 1, laila, marina, 6, name="Laila Hassan", status="superseded")
    _cert(db, 2, laila, marina, 10, name="Laila Hassan", seen=3)
    # Omar: units, no certificate (an old one revoked)
    _units(db, omar, marina, 4)
    _cert(db, 3, omar, marina, 4, name="Omar Said", status="revoked")
    # Nour: the certificate states 3, she holds 5
    _units(db, nour, creek, 5)
    _cert(db, 4, nour, creek, 3, name="Nour Adel")
    # Sara: a plan is being paid, the certificate says final
    _units(db, sara, marina, 2)
    db(
        "INSERT INTO installment_plans (investor_id, property_id, units_total, unit_price,"
        " down_payment_pct, duration_months, fee_rate, management_fee_rate, status)"
        " VALUES (:o, :p, 4, 100, 25, 3, 4, 1, 'active')",
        o=sara,
        p=marina,
    )
    _cert(db, 5, sara, marina, 2, name="Sara Nabil")
    # Hadi sold everything; his certificate (from before 0047) is still marked valid
    _units(db, hadi, creek, 3)
    _units(db, hadi, creek, -3)
    _cert(db, 6, hadi, creek, 3, name="Hadi Fares", payment=None)
    # test data: a test holder, and a holding in a test listing
    _units(db, tess, marina, 1)
    _units(db, laila, sample, 2)
    return {"laila": laila, "omar": omar, "nour": nour, "marina": marina, "creek": creek}


@pytest.mark.asyncio
async def test_the_register_counts_and_the_watchlist_finds_what_needs_a_look(client, db):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    ids = await _seed(client, db)

    r = (await _get(client, admin, "/certificates")).json()
    assert r["counts"] == {"valid": 4, "superseded": 1, "revoked": 1, "all": 6}
    assert r["valid_by_payment"] == {"final": 3, "provisional": 0, "unknown": 1}
    assert r["total"] == len(r["rows"]) == 4 and r["verified_once_or_more"] == 1
    first = next(x for x in r["rows"] if x["number"] == "PS-2026-00002")
    assert (first["holder"]["name"], first["units"], first["verifications"]) == (
        "Laila Hassan",
        10,
        3,
    )
    assert "code-2" not in str(r)  # the secret verification code never leaves
    # the properties a filter can name: with a certificate or a unit held, no test listing
    assert [p["title"] for p in r["properties"]] == ["Creek Tower", "Marina Heights"]
    one = await _get(client, admin, "/certificates", state="all", property=str(ids["creek"]))
    assert one.json()["total"] == 2
    unknown = (await _get(client, admin, "/certificates", payment="unknown")).json()
    assert [x["number"] for x in unknown["rows"]] == ["PS-2026-00006"]
    for bad in ({"state": "lost"}, {"payment": "maybe"}, {"property": "nope"}):
        assert (await _get(client, admin, "/certificates", **bad)).status_code == 422, bad

    w = (await _get(client, admin, "/certificates/watchlist")).json()
    assert w["counts"] == {"missing": 1, "outdated": 2, "no_units": 1}
    assert [(x["holder"]["name"], x["units_held"]) for x in w["rows"]] == [("Omar Said", 4)]
    out = (await _get(client, admin, "/certificates/watchlist", kind="outdated")).json()
    assert sorted((x["holder"]["name"], x["why"]) for x in out["rows"]) == [
        ("Nour Adel", ["units"]),
        ("Sara Nabil", ["payment"]),
    ]
    gone = (await _get(client, admin, "/certificates/watchlist", kind="no_units")).json()
    assert gone["rows"][0]["certificate"]["number"] == "PS-2026-00006"
    # the watchlist follows the property filter too
    wc = (
        await _get(
            client, admin, "/certificates/watchlist", kind="outdated", property=str(ids["creek"])
        )
    ).json()
    assert wc["counts"] == {"missing": 0, "outdated": 1, "no_units": 1}
    # white space around a name is not a change (Python's strip() on the certificate)
    db("UPDATE users SET full_name = :n WHERE id = :u", n="Nour Adel\t", u=ids["nour"])
    out = (await _get(client, admin, "/certificates/watchlist", kind="outdated")).json()
    assert ("Nour Adel\t", ["units"]) in [(x["holder"]["name"], x["why"]) for x in out["rows"]]
    # a name changed since: the certificate states the old one
    db("UPDATE users SET full_name = 'Laila H. Hassan' WHERE id = :u", u=ids["laila"])
    out = (await _get(client, admin, "/certificates/watchlist", kind="outdated")).json()
    assert ("Laila H. Hassan", ["name"]) in [(x["holder"]["name"], x["why"]) for x in out["rows"]]
    # test data on request: Tess, and Laila's sample listing
    t = (await _get(client, admin, "/certificates/watchlist", include_test="true")).json()
    assert t["counts"]["missing"] == 3
    assert (await _get(client, admin, "/certificates/watchlist", kind="x")).status_code == 422

    csv = await _get(client, admin, "/certificates/export.csv")
    assert csv.status_code == 200, csv.text
    text = csv.content.decode("utf-8-sig")
    for word in (
        "PS-2026-00001",
        "PS-2026-00003",
        "Units held, no valid certificate",
        "final or provisional changed",
    ):
        assert word in text, word
    assert "code-" not in text
    logged = db("SELECT after ->> 'list' FROM audit_log WHERE action = 'cc.export'")
    assert [x for (x,) in logged] == ["certificates"]


@pytest.mark.asyncio
async def test_certificates_hide_holders_and_need_the_area(client, db):
    await staff(client, db, "admin@x.com", admin=True)
    await _seed(client, db)
    db("INSERT INTO staff_roles (key, name, name_ar, sort) VALUES ('as', 'After', 'بعد', 99)")
    db("INSERT INTO staff_role_areas (role_key, area, access) VALUES ('as', 'after_sales', 'view')")
    reader, _ = await staff(client, db, "reader@x.com", roles=("as",))
    r = (await _get(client, reader, "/certificates", state="all")).json()
    assert r["total"] == 6 and "Laila" not in str(r) and "laila@" not in str(r)
    w = (await _get(client, reader, "/certificates/watchlist")).json()
    assert "Omar" not in str(w)
    assert (await _get(client, reader, "/certificates/export.csv")).status_code == 403
    props, _ = await staff(client, db, "fin@x.com", roles=("finance",))
    for path in ("/certificates", "/certificates/watchlist", "/certificates/export.csv"):
        assert (await _get(client, props, path)).status_code == 403, path
