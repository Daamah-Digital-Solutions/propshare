"""S-21 / S-22 / S-23: developers, owners and their submissions in the Control Center (P3-6)."""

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


def _property(db, title, slug, status, *, dev=None, project=None, owner=None, test=False, **kw):
    return db(
        "INSERT INTO properties (title, location, property_type, total_value, unit_price, slug,"
        " status, total_units, available_units, developer_id, project_id, owner_id, is_test,"
        " submitted_at, review_outcome, currency)"
        " VALUES (:t, 'Dubai', 'residential', 10000, 100, :s, :st, 100, :left, :d, :p, :o, :x,"
        " :sub, :rev, :cur) RETURNING id",
        t=title,
        s=slug,
        st=status,
        left=kw.get("left", 100),
        d=dev,
        p=project,
        o=owner,
        x=test,
        sub=kw.get("submitted"),
        rev=kw.get("review"),
        cur=kw.get("currency", "USD"),
    )[0][0]


async def _seed(client, db) -> dict:
    dev = db(
        "INSERT INTO saved_developers (slug, name, profile, versions) VALUES ('emaar', 'Emaar',"
        """ '{"name": "Emaar", "rating": "4.6"}', '{}') RETURNING id"""
    )[0][0]
    proj = db(
        "INSERT INTO projects (developer_id, name, value, currency, stage) VALUES (:d,"
        " 'Marina Phase 1', 50000, 'USD', 'under_construction') RETURNING id",
        d=dev,
    )[0][0]
    marina = _property(db, "Marina Heights", "marina", "active", dev=dev, project=proj, left=91)
    _property(db, "Creek Tower", "creek", "funded", dev=dev, left=0, currency="AED")
    _property(db, "Sample Tower", "sample", "active", dev=dev, test=True, left=10)
    laila = await _register(client, db, "laila@inv.com", "Laila Hassan")
    omar = await _register(client, db, "omar@inv.com", "Omar Said")
    db(
        "INSERT INTO investments (user_id, property_id, units, amount, status) VALUES"
        " (:l, :p, 5, 500, 'confirmed'), (:l, :p, 1, 100, 'pending')",
        l=laila,
        p=marina,
    )
    plan = db(
        "INSERT INTO installment_plans (investor_id, property_id, units_total, unit_price,"
        " down_payment_pct, duration_months, fee_rate, management_fee_rate, status)"
        " VALUES (:o, :p, 4, 100, 25, 3, 4, 1, 'active') RETURNING id",
        o=omar,
        p=marina,
    )[0][0]
    for seq, status in ((0, "paid"), (1, "scheduled")):
        db(
            "INSERT INTO installment_payments (plan_id, seq, kind, due_date, base_amount,"
            " fee_amount, total_amount, vest_units, status) VALUES (:p, :s, 'installment',"
            " current_date, 100, 4, 104, 1, :st)",
            p=plan,
            s=seq,
            st=status,
        )
    db(
        "INSERT INTO documents (property_id, title, type, file_url) VALUES"
        " (:p, 'Marina SPV', 'spv', 'https://x/spv.pdf')",
        p=marina,
    )
    # an owner with three submissions in different states
    owner = await _register(client, db, "karim@owner.com", "Karim Nabil")
    db("INSERT INTO user_roles (user_id, role) VALUES (:u, 'owner')", u=owner)
    _property(
        db, "Villa A", "villa-a", "under_review", owner=owner, submitted=dt.datetime.now(dt.UTC)
    )
    now = dt.datetime.now(dt.UTC)
    _property(
        db, "Villa B", "villa-b", "draft", owner=owner, review="changes_requested", submitted=now
    )
    # declined, and one waiting that names the developer: neither is the developer's listing
    _property(
        db, "Villa D", "villa-d", "closed", owner=owner, dev=dev, review="declined", submitted=now
    )
    _property(db, "Villa E", "villa-e", "under_review", owner=owner, dev=dev, submitted=now)
    villa_c = _property(db, "Villa C", "villa-c", "active", owner=owner, left=80)
    db(
        "INSERT INTO documents (property_id, user_id, title, type, file_url) VALUES"
        " (:p, :u, 'Title deed', 'legal', 'https://x/deed.pdf')",
        p=villa_c,
        u=owner,
    )
    return {"dev": dev, "proj": proj, "marina": marina, "owner": owner, "laila": laila}


async def _get(client, headers, path, **params):
    return await client.get(f"/api/v1/cc{path}", headers=headers, params=params)


@pytest.mark.asyncio
async def test_developer_file_shows_projects_listings_units_and_sales(client, db):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    ids = await _seed(client, db)
    # a test account's purchase is no sale, as on the dashboard (K-12)
    tester = await _register(client, db, "tester@x.com", "Test Buyer")
    db("UPDATE users SET is_test = true WHERE id = :u", u=tester)
    db(
        "INSERT INTO investments (user_id, property_id, units, amount, status) VALUES"
        " (:u, :p, 2, 200, 'confirmed')",
        u=tester,
        p=ids["marina"],
    )

    lst = (await _get(client, admin, "/developers")).json()
    row = next(r for r in lst["rows"] if r["id"] == str(ids["dev"]))
    # the test listing is left out
    assert (row["projects"], row["listings"], row["published"]) == (1, 2, 2)

    f = (await _get(client, admin, f"/developers/{ids['dev']}")).json()
    assert f["profile"] == {"rating": "4.6"}  # the shown fields only
    assert [p["name"] for p in f["projects"]] == ["Marina Phase 1"]
    assert [r["title"] for r in f["projects"][0]["listings"]] == ["Marina Heights"]
    assert {r["title"] for r in f["without_project"]} == {"Creek Tower", "Sample Tower"}
    assert f["figures"] == {
        "units_offered": 200,  # published, not test
        "units_for_sale": 91,
        "units_sold": 9,  # 5 bought + a plan of 4 (the pending purchase is not counted)
        "investors": 2,
        "sales": [{"currency": "USD", "value": "900.00"}],  # 500 + the plan's 400
        "collected": [{"currency": "USD", "value": "600.00"}],  # 500 + one installment of 100
    }
    # two currencies, never added together
    assert f["offered"] == [
        {"currency": "AED", "value": "10000.00"},
        {"currency": "USD", "value": "10000.00"},
    ]
    assert [d["title"] for d in f["documents"]] == ["Marina SPV"]
    assert "file_url" not in str(f)
    assert f["settlements"]["managed"] is False

    r = await _get(client, admin, "/developers/00000000-0000-0000-0000-000000000000")
    assert r.status_code == 404
    r = await _get(client, admin, "/developers/nope")
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_owner_file_and_submissions_by_state(client, db):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    ids = await _seed(client, db)

    owners = (await _get(client, admin, "/owners")).json()
    row = next(r for r in owners["rows"] if r["id"] == str(ids["owner"]))
    # waiting = under review (A, E); the declined one is not published
    assert (row["submitted"], row["waiting"], row["published"]) == (5, 2, 1)
    assert row["name"] == "Karim Nabil"

    f = (await _get(client, admin, f"/owners/{ids['owner']}")).json()
    assert {r["title"]: r["state"] for r in f["listings"]} == {
        "Villa A": "waiting_review",
        "Villa B": "changes_requested",
        "Villa C": "listed",
        "Villa D": "declined",
        "Villa E": "waiting_review",
    }
    # the declined one offers nothing
    assert (f["figures"]["units_offered"], f["figures"]["units_for_sale"]) == (100, 80)
    assert f["offered"] == [{"currency": "USD", "value": "10000.00"}]
    assert [d["title"] for d in f["documents"]] == ["Title deed"]
    # an investor is not an owner
    r = await _get(client, admin, f"/owners/{ids['laila']}")
    assert r.status_code == 404

    s = (await _get(client, admin, "/owner-submissions")).json()
    assert s["counts"] == {"review": 2, "changes": 1, "drafts": 0, "decided": 2, "all": 5}
    assert sorted(x["title"] for x in s["rows"]) == ["Villa A", "Villa E"]
    s = (await _get(client, admin, "/owner-submissions", show="all")).json()
    assert len(s["rows"]) == 5
    r = await _get(client, admin, "/owner-submissions", show="nope")
    assert r.status_code == 422


@pytest.mark.asyncio
async def test_owner_names_are_masked_and_the_area_is_needed(client, db):
    db("INSERT INTO staff_roles (key, name, name_ar, sort) VALUES ('pr', 'Reader', 'قارئ', 99)")
    db("INSERT INTO staff_role_areas (role_key, area, access) VALUES ('pr', 'properties', 'view')")
    reader, _ = await staff(client, db, "reader@x.com", roles=("pr",))
    cs, _ = await staff(client, db, "cs@x.com", roles=("customer_service",))
    ids = await _seed(client, db)

    owners = (await _get(client, reader, "/owners")).json()
    row = next(r for r in owners["rows"] if r["id"] == str(ids["owner"]))
    assert (row["name"], row["email"]) == ("K••• N•••", "k•••@owner.com")
    s = (await _get(client, reader, "/owner-submissions", show="all")).json()
    assert "karim@owner.com" not in str(s) and "Karim" not in str(s)
    for path in ("/developers", "/owners", "/owner-submissions", f"/owners/{ids['owner']}"):
        r = await _get(client, cs, path)
        assert r.status_code == 403, path


@pytest.mark.asyncio
async def test_a_submission_is_reviewed_and_decided_in_the_control_center(client, db):
    """R6: the Owner Submissions page of the old admin panel, in the Control Center."""
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    ids = await _seed(client, db)
    pid = {
        t: str(i)
        for t, i in db("SELECT title, id FROM properties WHERE owner_id = :o", o=ids["owner"])
    }

    async def decide(headers, title, action, note=None):
        return await client.post(
            f"/api/v1/cc/owner-submissions/{pid[title]}/decision",
            headers=headers,
            json={"action": action, "note": note},
        )

    s = (await _get(client, admin, f"/owner-submissions/{pid['Villa A']}")).json()
    assert (s["state"], s["can_decide"], s["owner"]["name"]) == (
        "waiting_review",
        True,
        "Karim Nabil",
    )

    # a role that reads properties sees it, masked, and cannot decide
    db("INSERT INTO staff_roles (key, name, name_ar, sort) VALUES ('pr', 'Reader', 'قارئ', 99)")
    db("INSERT INTO staff_role_areas (role_key, area, access) VALUES ('pr', 'properties', 'view')")
    reader, _ = await staff(client, db, "reader@x.com", roles=("pr",))
    seen = (await _get(client, reader, f"/owner-submissions/{pid['Villa A']}")).json()
    assert seen["can_decide"] is False and "Karim" not in str(seen)
    assert (
        await decide(reader, "Villa A", "request_changes", "Upload the deed")
    ).status_code == 403

    # a message is needed to send back or decline
    r = await decide(admin, "Villa A", "request_changes")
    assert r.status_code == 422 and r.json()["error"]["code"] == "NOTE_REQUIRED"
    r = await decide(admin, "Villa A", "request_changes", "Please upload the title deed.")
    assert r.status_code == 200, r.text
    d = r.json()
    assert (d["state"], d["can_decide"]) == ("changes_requested", True)
    last = d["history"][-1]
    assert (last["action"], last["note"], last["by"]) == (
        "property.request_changes",
        "Please upload the title deed.",
        "admin@x.com",
    )
    notice = db(
        "SELECT message FROM notifications WHERE user_id = :o AND type = 'property'"
        " ORDER BY created_at DESC LIMIT 1",
        o=ids["owner"],
    )
    assert notice and "Please upload the title deed." in notice[0][0]  # the owner is told

    r = await decide(admin, "Villa E", "decline", "Not a fit for the platform.")
    assert r.status_code == 200 and r.json()["state"] == "declined"
    assert r.json()["can_decide"] is False
    again = await decide(admin, "Villa E", "approve")
    assert again.status_code == 409 and again.json()["error"]["code"] == "ALREADY_DECIDED"

    # approving goes through the publish checklist: an incomplete listing stays waiting
    db("UPDATE properties SET status = 'under_review' WHERE id = :p", p=pid["Villa A"])
    r = await decide(admin, "Villa A", "approve")
    assert r.status_code == 409 and r.json()["error"]["code"] == "PUBLISH_BLOCKED"
    assert r.json()["error"]["details"]["blockers"]  # the missing facts, one per line
    assert (
        db("SELECT status FROM properties WHERE id = :p", p=pid["Villa A"])[0][0] == "under_review"
    )

    assert (await decide(admin, "Villa A", "publish")).status_code == 422
    assert (await _get(client, admin, "/owner-submissions/nope")).status_code == 404
    marina = await _get(client, admin, f"/owner-submissions/{ids['marina']}")
    assert marina.status_code == 404  # a developer's listing is not an owner submission
