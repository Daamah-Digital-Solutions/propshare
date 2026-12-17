"""Control Center DF-02 — test data is marked once, on its account or listing, by a person, with
an audit row; a sample listing always is test data; reports can leave test data out."""

from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import select

from app.core.errors import AppError
from app.models import Investment, Property
from app.services import test_data_service as tds
from app.tests.conftest import _migration
from app.tests.test_admin_property_guards_db import ADMIN_EMAIL, _admin_session, _seed_property


def test_which_emails_look_like_test_accounts():
    looks = tds.email_reasons
    assert looks("ahmed.test2@gmail.com") == ["test word in the email"]
    assert looks("QA_team@capimax.com") == ["test word in the email"]
    assert looks("demo@capimax.test") == [
        "test word in the email",
        "test email domain (capimax.test)",
    ]
    assert looks("x@example.com") == ["test email domain (example.com)"]
    # a + in the address alone is not a reason: only when another account shares the inbox
    assert looks("m+2@gmail.com") == []
    assert looks("m+2@gmail.com", shares_inbox=True) == [
        "a second account on the same inbox (plus-addressed)"
    ]
    # real names that merely contain the letters
    for real in ("qasim.ali@gmail.com", "contest@brand.com", "latest@x.io", "attestor@x.io"):
        assert looks(real) == [], real


def _user(db, email: str, *, is_test: bool = False) -> uuid.UUID:
    uid = uuid.uuid4()
    db(
        "INSERT INTO users (id, email, full_name, is_test) VALUES (:i, :e, 'U', :t)",
        i=uid,
        e=email,
        t=is_test,
    )
    return uid


def _held(db, uid, pid, units=1, reason="purchase") -> None:
    db(
        "INSERT INTO ownership_ledger (user_id, property_id, units, unit_price, reason, fee_rate)"
        " VALUES (:u, :p, :n, 100, :r, 1)",
        u=uid,
        p=pid,
        n=units,
        r=reason,
    )


def _invest(db, uid, pid, status="confirmed") -> None:
    db(
        "INSERT INTO investments (id, user_id, property_id, units, amount, status) "
        "VALUES (:i, :u, :p, 1, 100, :s)",
        i=uuid.uuid4(),
        u=uid,
        p=pid,
        s=status,
    )


@pytest.mark.asyncio
async def test_candidates_are_suggested_with_why_and_marking_is_audited(db, asession):
    real_prop = _seed_property(db, title="Real", slug="real-1")
    demo_prop = _seed_property(db, title="Demo", slug="demo-2")
    db("UPDATE properties SET is_test = true WHERE id=:i", i=demo_prop)

    named = _user(db, "sara.test@gmail.com")
    only_demo = _user(db, "omar@gmail.com")
    _held(db, only_demo, demo_prop, 2)
    _held(db, only_demo, demo_prop, -1, "secondary_sale")  # a sale is not a unit held
    # a demo purchase, then real units from a resale (no investments row): a real member
    mixed = _user(db, "laila@gmail.com")
    _held(db, mixed, demo_prop)
    _held(db, mixed, real_prop, 1, "secondary_purchase")
    _user(db, "already.test@gmail.com", is_test=True)
    _user(db, "plain@gmail.com")
    _user(db, "plus+one@gmail.com")  # a + alone: not suggested
    twin = _user(db, "hany+2@gmail.com")
    _user(db, "hany@gmail.com")  # the same inbox

    found = {c["user_id"]: c["reasons"] for c in await tds.user_candidates(asession)}
    assert found == {
        named: ["test word in the email"],
        only_demo: ["every unit it ever held is on a test listing"],
        twin: ["a second account on the same inbox (plus-addressed)"],
    }
    # a demo-looking listing is suggested, never marked, with the real members holding on it
    sold = _seed_property(db, title="Test Tower", slug="tower-q")
    _held(db, mixed, sold)
    _held(db, named, sold)
    suggested = {
        str(p["id"]): (p["reasons"], p["members"]) for p in await tds.property_candidates(asession)
    }
    assert suggested == {sold: (["test word in the title"], 2)}
    cancelled = _user(db, "nour@gmail.com")
    _invest(db, cancelled, demo_prop)
    _invest(db, cancelled, real_prop, status="cancelled")
    _invest(db, mixed, real_prop)

    actor = _user(db, "staff@capimax.com")
    assert await tds.set_user_test(asession, user_id=named, value=True, actor_id=actor) is True
    # the same again changes nothing and writes no second row
    assert await tds.set_user_test(asession, user_id=named, value=True, actor_id=actor) is False
    await asession.commit()
    rows = db(
        "SELECT entity_type, entity_id, actor_id, before, after FROM audit_log "
        "WHERE action='data.test_flag_changed'"
    )
    assert rows == [("user", str(named), actor, {"is_test": False}, {"is_test": True})]
    assert named not in {c["user_id"] for c in await tds.user_candidates(asession)}

    with pytest.raises(AppError):
        await tds.set_user_test(asession, user_id=uuid.uuid4(), value=True, actor_id=actor)

    # reports leave out a marked member's rows and a marked listing's rows
    kept = (
        await asession.execute(
            select(Investment.user_id)
            .where(tds.real_user(Investment.user_id))
            .where(tds.real_property(Investment.property_id))
        )
    ).scalars()
    # the real-listing buys of real members (the marked member and the test listing drop out)
    assert sorted(map(str, kept)) == sorted(map(str, [mixed, cancelled]))


@pytest.mark.asyncio
async def test_a_sample_listing_always_is_test_data(db, asession):
    pid = uuid.UUID(_seed_property(db, title="Sample", slug="sample-x"))
    prop = await asession.get(Property, pid)
    assert prop.is_test is False
    prop.content = {"sample": True}
    await asession.commit()
    assert db("SELECT is_test FROM properties WHERE id=:i", i=pid) == [(True,)]

    with pytest.raises(AppError) as err:
        await tds.set_property_test(asession, property_id=pid, value=False, actor_id=None)
    assert err.value.code == "SAMPLE_LISTING"
    await asession.rollback()

    # sample turned off: the flag stays until a person clears it
    prop = await asession.get(Property, pid)
    prop.content = {"sample": False}
    await asession.commit()
    assert db("SELECT is_test FROM properties WHERE id=:i", i=pid) == [(True,)]
    assert await tds.set_property_test(asession, property_id=pid, value=False, actor_id=None)
    await asession.commit()
    assert db("SELECT is_test FROM properties WHERE id=:i", i=pid) == [(False,)]
    # a string "true" is not a sample listing (only the JSON true the editor writes)
    prop = await asession.get(Property, pid)
    prop.content = {"sample": "true"}
    await asession.commit()
    assert db("SELECT is_test FROM properties WHERE id=:i", i=pid) == [(False,)]


def test_the_migration_marks_only_the_sample_listings(db, _sync_engine, client):
    sample = _seed_property(db, title="S", slug="s-1")
    as_text = _seed_property(db, title="T", slug="s-2")
    # a demo- listing takes money: it is only suggested on the page, never marked here
    demo = _seed_property(db, title="D", slug="demo-tower")
    real = _seed_property(db, title="R", slug="tower-demo")
    for pid, content in ((sample, {"sample": True}), (as_text, {"sample": "true"})):
        db(
            "UPDATE properties SET content = CAST(:c AS jsonb) WHERE id=:i",
            c=json.dumps(content),
            i=pid,
        )
    db(
        "ALTER TABLE properties DISABLE TRIGGER update_properties_updated_at; "
        "UPDATE properties SET is_test = false, updated_at = '2026-01-01T00:00:00Z'; "
        "ALTER TABLE properties ENABLE TRIGGER update_properties_updated_at"
    )
    with _sync_engine.begin() as conn:
        _migration("0065").backfill(conn)
    rows = dict(db("SELECT id::text, is_test FROM properties"))
    assert rows == {sample: True, as_text: False, demo: False, real: False}
    # updated_at untouched; and no account is marked by the migration
    assert db("SELECT count(*) FROM properties WHERE updated_at <> '2026-01-01T00:00:00Z'") == [
        (0,)
    ]
    assert db("SELECT count(*) FROM users WHERE is_test") == [(0,)]


@pytest.mark.asyncio
async def test_the_admin_page_and_actions_mark_and_unmark(client, db):
    await _admin_session(client, db)
    admin = db("SELECT id FROM users WHERE email=:e", e=ADMIN_EMAIL)[0][0]
    suspect = _user(db, "o'brien.test@gmail.com")
    pid = _seed_property(db, title="Tower", slug="tower-t")

    page = await client.get("/admin/test-data")
    assert page.status_code == 200
    assert "o&#39;brien.test@gmail.com" in page.text and "test word in the email" in page.text
    assert "o'brien" not in page.text  # escaped everywhere, nothing inside a script

    r = await client.post(
        "/admin/test-data", data={"kind": "user", "id": str(suspect), "value": "1"}
    )
    assert r.status_code == 303
    assert db("SELECT is_test FROM users WHERE id=:i", i=suspect) == [(True,)]
    bad = await client.post("/admin/test-data", data={"kind": "user", "id": "x", "value": "1"})
    assert bad.status_code == 400 and "Not a valid id." in bad.text

    # the list actions on Properties
    r = await client.get(f"/admin/property/action/mark-test?pks={pid}")
    assert r.status_code in (302, 303)
    assert db("SELECT is_test FROM properties WHERE id=:i", i=pid) == [(True,)]
    page = await client.get("/admin/test-data")
    assert "Tower" in page.text
    await client.get(f"/admin/property/action/unmark-test?pks={pid}")
    assert db("SELECT is_test FROM properties WHERE id=:i", i=pid) == [(False,)]
    await client.get(f"/admin/user/action/unmark-test?pks={suspect}")
    assert db("SELECT is_test FROM users WHERE id=:i", i=suspect) == [(False,)]

    rows = db(
        "SELECT entity_type, actor_id, after FROM audit_log "
        "WHERE action='data.test_flag_changed' ORDER BY created_at"
    )
    assert rows == [
        ("user", admin, {"is_test": True}),
        ("property", admin, {"is_test": True}),
        ("property", admin, {"is_test": False}),
        ("user", admin, {"is_test": False}),
    ]
    # the flag cannot be typed into the raw user form
    form = await client.get(f"/admin/user/edit/{suspect}")
    assert 'name="is_test"' not in form.text


@pytest.mark.asyncio
async def test_every_admin_list_with_a_filter_opens(client, db):
    """sqladmin needs filter objects: a bare column in column_filters breaks the list page."""
    await _admin_session(client, db)
    for url in (
        "/admin/user/list",
        "/admin/user/list?is_test=true",
        "/admin/property/list?is_test=false",
        "/admin/broker-commission/list?status=paid",
        "/admin/support-ticket/list?kind=ops_case&status=open&outcome=fixed",
        "/admin/support-ticket/list?category=payments&linked_type=payment",
    ):
        r = await client.get(url)
        assert r.status_code == 200, (url, r.text[:300])


@pytest.mark.asyncio
async def test_an_owner_cannot_make_a_listing_a_sample(db, asession):
    from app.services import property_service

    owner = _user(db, "owner@gmail.com")
    data = {
        "title": "Owner Villa",
        "location": "Cairo",
        "property_type": "residential",
        "total_value": 100000,
        "unit_price": 100,
        "content": {"sample": True, "highlights": ["sea view"]},
    }
    prop = await property_service.create(asession, owner_id=owner, data=data)
    await asession.commit()
    assert prop.content == {"highlights": ["sea view"]} and prop.is_test is False
    # staff made it a sample: the owner's next save keeps that, and cannot turn it off
    prop.content = {"highlights": ["sea view"], "sample": True}
    await asession.commit()
    await property_service.update(
        asession,
        owner_id=owner,
        prop_id=prop.id,
        data={"content": {"highlights": ["garden"], "sample": False}},
    )
    await asession.commit()
    assert db("SELECT content, is_test FROM properties WHERE id=:i", i=prop.id) == [
        ({"highlights": ["garden"], "sample": True}, True)
    ]
