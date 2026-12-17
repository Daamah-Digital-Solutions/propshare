"""S-09: the Control Center's one search box (P2-5)."""

from __future__ import annotations

import pytest

from app.tests.cc_helpers import staff


def _seed(db, member_id) -> dict:
    """One of each thing the box finds, all belonging to ``member_id``."""
    ids = {}
    ids["property"] = db(
        "INSERT INTO properties (title, location, property_type, total_value, unit_price, slug,"
        " city) VALUES ('Marina Heights', 'Dubai Marina', 'residential', 1000000, 100,"
        " 'marina-heights', 'Dubai') RETURNING id"
    )[0][0]
    ids["withdrawal"] = db(
        "INSERT INTO withdrawals (user_id, amount, method, provider, reference, status)"
        " VALUES (:u, 120, 'bank', 'manual', 'WD-7Q2K9', 'pending_review') RETURNING id",
        u=member_id,
    )[0][0]
    ids["payment"] = db(
        "INSERT INTO payments (user_id, provider, amount, provider_payment_id, raw_payload)"
        " VALUES (:u, 'bank_transfer', 300, NULL, '{\"reference\": \"INV-55_A%\"}') RETURNING id",
        u=member_id,
    )[0][0]
    ids["transfer"] = db(
        "INSERT INTO transfers (reference, sender_id, recipient_email, recipient_name, asset,"
        " amount, deliver_on, idempotency_key) VALUES ('TR-ABCDE12345', :u, 'omar@gift.com',"
        " 'Omar Said', 'balance', 50, current_date, 'k1') RETURNING id",
        u=member_id,
    )[0][0]
    ids["certificate"] = db(
        "INSERT INTO investment_certificates (number, verification_code, user_id, property_id,"
        " holder_name, holder_ref, property_title, units, ownership, unit_price, value,"
        " signature) VALUES ('CPX-2026-000123', 'VQX7-K2M9', :u, :p, 'Laila Hassan',"
        " 'Investor ID ****1a2b', 'Marina Heights', 3, '0.3%', 100, 300, 'sig')"
        " RETURNING id",
        u=member_id,
        p=ids["property"],
    )[0][0]
    ids["ticket"] = db(
        "INSERT INTO support_tickets (user_id, subject) VALUES (:u, 'Refund for WD-7Q2K9')"
        " RETURNING id, ticket_no",
        u=member_id,
    )[0]
    return ids


async def _find(client, headers, q: str) -> dict:
    r = await client.get("/api/v1/cc/search", headers=headers, params={"q": q})
    assert r.status_code == 200, r.text
    return {g["type"]: g for g in r.json()["groups"]}


@pytest.mark.asyncio
async def test_each_role_finds_only_what_its_areas_open(client, db):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    cs, _ = await staff(client, db, "cs@x.com", roles=("customer_service",))
    fin, _ = await staff(client, db, "fin@x.com", roles=("finance",))
    exe, _ = await staff(client, db, "exe@x.com", roles=("executive",))
    r = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "laila@family.com",
            "password": "Passw0rd!23",
            "full_name": "Laila Hassan",
            "phone": "+971501234567",
        },
    )
    assert r.status_code == 201, r.text
    member = db("SELECT id FROM users WHERE email='laila@family.com'")[0][0]
    ids = _seed(db, member)
    ticket_id, ticket_no = ids["ticket"]

    # by reference: each kind, for the platform admin
    assert (await _find(client, admin, "wd-7q2"))["withdrawal"]["items"][0]["id"] == str(
        ids["withdrawal"]
    )
    assert (await _find(client, admin, "TR-ABCDE"))["transfer"]["items"][0]["title"].startswith(
        "TR-ABCDE12345"
    )
    assert (await _find(client, admin, "cpx-2026-000123"))["certificate"]["items"][0]["id"] == str(
        ids["certificate"]
    )
    assert "certificate" in await _find(client, admin, "VQX7-K2M9")
    assert (await _find(client, admin, ticket_no))["ticket"]["items"][0]["id"] == str(ticket_id)
    assert (await _find(client, admin, "marina"))["property"]["items"][0]["title"] == (
        "Marina Heights"
    )
    found = await _find(client, admin, "INV-55")
    assert found["payment"]["items"][0]["id"] == str(ids["payment"])
    # what is typed is taken literally: % and _ are not wildcards
    assert "payment" in await _find(client, admin, "55_A%")
    assert "payment" not in await _find(client, admin, "55%A")
    # by id, any kind
    assert list(await _find(client, admin, str(ids["transfer"]))) == ["transfer"]
    # a role that sees personal data finds a transfer by its recipient, a ticket by its subject
    assert (await _find(client, admin, "omar@gift"))["transfer"]["items"][0]["id"] == str(
        ids["transfer"]
    )
    assert "transfer" in await _find(client, admin, "Omar Said")
    t = (await _find(client, admin, "refund for"))["ticket"]["items"][0]
    assert t["title"] == f"{ticket_no} · Refund for WD-7Q2K9"

    # a ticket mentioning WD-7Q2K9 and the withdrawal itself, each in its own group
    both = await _find(client, admin, "WD-7Q2K9")
    assert set(both) == {"withdrawal", "ticket"}

    # customer service: accounts (it sees personal data) and tickets; no money, no transfers
    seen = await _find(client, cs, "laila")
    assert list(seen) == ["account"]
    assert seen["account"]["items"][0]["title"] == "Laila Hassan · laila@family.com"
    assert "account" in await _find(client, cs, "+97150123")
    assert set(await _find(client, cs, "WD-7Q2K9")) == {"ticket"}

    # finance: the withdrawal, with the member's name shown (it sees personal data)
    w = (await _find(client, fin, "WD-7Q2K9"))["withdrawal"]["items"][0]
    assert w["detail"] == "Laila Hassan · laila@family.com" and w["account_id"] == str(member)
    assert set(await _find(client, fin, "TR-ABCDE")) == set()

    # the executive opens no area the box searches
    r = await client.get("/api/v1/cc/search", headers=exe, params={"q": "laila"})
    assert r.json()["groups"] == []
    # too short: nothing is searched
    assert (await client.get("/api/v1/cc/search", headers=admin, params={"q": "l"})).json()[
        "groups"
    ] == []


@pytest.mark.asyncio
async def test_without_personal_data_a_person_cannot_be_looked_up(client, db):
    """A role with the parties area but not personal data (none is seeded, so one is made) gets
    no hit on a name, an email or a phone: a hit would confirm the person is on the platform.
    By id it still finds the account, shown masked."""
    db(
        "INSERT INTO staff_roles (key, name, name_ar, sort)"
        " VALUES ('reader', 'Reader', 'قارئ', 99);"
        " INSERT INTO staff_role_areas (role_key, area, access) VALUES"
        " ('reader', 'parties', 'view'), ('reader', 'after_sales', 'view'),"
        " ('reader', 'finance', 'view'), ('reader', 'support', 'view')"
    )
    reader, _ = await staff(client, db, "reader@x.com", roles=("reader",))
    await client.post(
        "/api/v1/auth/register",
        json={"email": "laila@family.com", "password": "Passw0rd!23", "full_name": "Laila Hassan"},
    )
    member = db("SELECT id FROM users WHERE email='laila@family.com'")[0][0]
    ids = _seed(db, member)
    ticket_id, ticket_no = ids["ticket"]

    # names, emails, ticket subjects, part of a member's own transfer reference: no hit
    for q in ("laila", "family.com", "Hassan", "omar@gift.com", "Omar Said", "Refund", "INV-55"):
        assert await _find(client, reader, q) == {}, q
    acct = (await _find(client, reader, str(member)))["account"]["items"][0]
    assert acct["title"] == "L••• H••• · l•••@family.com"
    # references still work, the person in them masked
    w = (await _find(client, reader, "WD-7Q2K9"))["withdrawal"]["items"][0]
    assert w["detail"] == "L••• H••• · l•••@family.com"
    c = (await _find(client, reader, "CPX-2026"))["certificate"]["items"][0]
    assert c["detail"] == "Marina Heights · L••• H•••"
    # a ticket by its number, without its subject; a transfer payment by its whole reference
    t = (await _find(client, reader, ticket_no))["ticket"]["items"][0]
    assert (t["id"], t["title"]) == (str(ticket_id), ticket_no)
    assert (await _find(client, reader, "INV-55_A%"))["payment"]["items"][0]["id"] == str(
        ids["payment"]
    )
    # not an id: no account is looked up by text at all
    assert await _find(client, reader, "00000000-0000") == {}


@pytest.mark.asyncio
async def test_a_group_says_when_there_are_more(client, db):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    for i in range(10):
        db(
            "INSERT INTO properties (title, location, property_type, total_value, unit_price,"
            " slug) VALUES (:t, 'X', 'residential', 1000, 10, :s)",
            t=f"Palm Villa {i}",
            s=f"palm-villa-{i}",
        )
    g = (await _find(client, admin, "palm villa"))["property"]
    assert len(g["items"]) == 8 and g["more"] is True and g["label"] == "Properties"
