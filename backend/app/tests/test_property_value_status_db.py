"""Control Center DF-12 — a property's currency, approved value and construction status.

* every property is USD;
* the approved value is empty until the team approves one in the property form, which records
  who and when; until then the listing's total value stands in, marked as not approved;
* the construction status of older listings comes from their model and milestones (0059); a new
  listing starts Ready or Planned from its model, then the team keeps it.
"""

from __future__ import annotations

import decimal
import uuid

import pytest
from sqlalchemy.exc import IntegrityError

from app.models import Property
from app.services import property_service
from app.tests.conftest import _migration
from app.tests.test_admin_property_guards_db import _admin_session, _form, _seed_property


def _milestones(db, pid, *statuses) -> None:
    for i, status in enumerate(statuses):
        db(
            "INSERT INTO property_milestones (property_id, title, status, sort_index) "
            "VALUES (:p, :t, CAST(:s AS milestone_status), :i)",
            p=pid,
            t=f"Step {i}",
            s=status,
            i=i,
        )


def _status(db, pid) -> str:
    return db("SELECT construction_status FROM properties WHERE id=:i", i=pid)[0][0]


@pytest.mark.asyncio
async def test_the_backfill_reads_the_model_and_the_milestones(db, asession, _sync_engine):
    ready = _seed_property(db, slug="st-ready")
    bare = _seed_property(db, slug="st-bare")
    started = _seed_property(db, slug="st-started")
    done = _seed_property(db, slug="st-done")
    db(
        "UPDATE properties SET model='installment' WHERE id IN (:a, :b, :c)",
        a=bare,
        b=started,
        c=done,
    )
    _milestones(db, started, "completed", "in_progress", "planned")
    _milestones(db, done, "completed", "completed")
    db("UPDATE properties SET construction_status='planned'")
    stamped = dict(db("SELECT id, updated_at FROM properties"))
    with _sync_engine.begin() as conn:
        _migration("0059").backfill(conn)
    # a backfill is not an edit: every listing keeps its own updated_at
    assert dict(db("SELECT id, updated_at FROM properties")) == stamped
    assert [_status(db, p) for p in (ready, bare, started, done)] == [
        "ready",
        "planned",
        "under_construction",
        "completed",
    ]
    assert db("SELECT currency FROM properties WHERE id=:i", i=ready)[0][0] == "USD"


@pytest.mark.asyncio
async def test_a_new_listing_starts_from_its_model(db, asession):
    def new(model: str) -> Property:
        return Property(
            title=f"New {model}",
            slug=f"new-{model}-{uuid.uuid4().hex[:6]}",
            location="Dubai",
            property_type="apartment",
            model=model,
            total_value=1000,
            unit_price=10,
        )

    ready, offplan = new("ready-income"), new("installment")
    asession.add_all([ready, offplan])
    await asession.commit()
    assert _status(db, ready.id) == "ready" and _status(db, offplan.id) == "planned"

    # the team moves it on; another edit keeps what the team set
    offplan.construction_status = "under_construction"
    await asession.commit()
    offplan.title = "Renamed"
    await asession.commit()
    assert _status(db, offplan.id) == "under_construction"
    # moved to a ready model: ready; and back to off-plan: planned
    offplan.model = "ready-portfolio"
    await asession.commit()
    assert _status(db, offplan.id) == "ready"
    offplan.model = "construction-portfolio"
    await asession.commit()
    assert _status(db, offplan.id) == "planned"
    # between two models of the same kind: unchanged
    offplan.construction_status = "completed"
    await asession.commit()
    offplan.model = "installment"
    await asession.commit()
    assert _status(db, offplan.id) == "completed"


@pytest.mark.asyncio
async def test_the_team_approves_a_value_and_who_and_when_are_kept(client, db, asession):
    await _admin_session(client, db)
    pid = _seed_property(db, slug="st-approve")
    admin_id = db("SELECT id FROM users WHERE email='guard-admin@x.com'")[0][0]
    prop = await asession.get(Property, uuid.UUID(pid))
    assert property_service.approved_value(prop) == (decimal.Decimal("10000"), False)

    r = await client.post(
        f"/admin/property/edit/{pid}",
        data=_form(db, pid, approved_value="12500.50", construction_status="completed"),
    )
    assert r.status_code in (200, 302, 303), r.text[:300]
    value, at, by, status = db(
        "SELECT approved_value, approved_value_at, approved_value_by, construction_status "
        "FROM properties WHERE id=:i",
        i=pid,
    )[0]
    assert value == decimal.Decimal("12500.50") and at is not None and by == admin_id
    assert status == "completed"
    after = db(
        "SELECT after FROM audit_log WHERE action='property.admin_edit' AND entity_id=:i "
        "ORDER BY created_at DESC LIMIT 1",
        i=pid,
    )[0][0]
    assert after["approved_value"] == "12500.50"
    asession.expire_all()
    prop = await asession.get(Property, uuid.UUID(pid))
    assert property_service.approved_value(prop) == (decimal.Decimal("12500.50"), True)

    # saved again with the same value: the approval time does not move
    r = await client.post(
        f"/admin/property/edit/{pid}", data=_form(db, pid, approved_value="12500.5", title="T2")
    )
    assert r.status_code in (200, 302, 303)
    assert db("SELECT approved_value_at FROM properties WHERE id=:i", i=pid)[0][0] == at

    # zero or not a number is refused, nothing changed; empty clears the approval
    for bad in ("0", "NaN", "Infinity", "1e20"):
        r = await client.post(
            f"/admin/property/edit/{pid}", data=_form(db, pid, approved_value=bad)
        )
        assert r.status_code == 400 and "more than zero" in r.text, (bad, r.text[:200])
        assert db("SELECT approved_value FROM properties WHERE id=:i", i=pid)[0][0] == (
            decimal.Decimal("12500.50")
        )
    r = await client.post(f"/admin/property/edit/{pid}", data=_form(db, pid, approved_value=""))
    assert r.status_code in (200, 302, 303)
    assert db(
        "SELECT approved_value, approved_value_at, approved_value_by FROM properties WHERE id=:i",
        i=pid,
    )[0] == (None, None, None)


@pytest.mark.asyncio
async def test_the_database_refuses_what_does_not_add_up(db, asession):
    pid = _seed_property(db, slug="st-checks")
    for sql in (
        "UPDATE properties SET currency='usd' WHERE id=:i",
        "UPDATE properties SET approved_value=5 WHERE id=:i",  # no approval time
        "UPDATE properties SET approved_value=0, approved_value_at=now() WHERE id=:i",
        "UPDATE properties SET construction_status='demolished' WHERE id=:i",
    ):
        with pytest.raises(IntegrityError):
            db(sql, i=pid)


@pytest.mark.asyncio
async def test_a_model_change_and_a_stage_chosen_in_one_save(client, db, asession):
    """The team moves a ready listing to off-plan and picks its stage in the same save: the
    stage they picked stands. Moving it without picking: it starts again at Planned."""
    await _admin_session(client, db)
    pid = _seed_property(db, slug="st-both")  # a raw insert: the column default, planned
    db("UPDATE properties SET construction_status='ready' WHERE id=:i", i=pid)
    r = await client.post(
        f"/admin/property/edit/{pid}",
        data=_form(db, pid, model="installment", construction_status="under_construction"),
    )
    assert r.status_code in (200, 302, 303), r.text[:300]
    assert _status(db, pid) == "under_construction"
    r = await client.post(f"/admin/property/edit/{pid}", data=_form(db, pid, model="ready-income"))
    assert r.status_code in (200, 302, 303), r.text[:300]
    assert _status(db, pid) == "ready"
