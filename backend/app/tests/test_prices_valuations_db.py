"""Control Center DF-13 — when a unit price takes effect, and a property's valuation history.

* every price row says when it applies: when it was recorded (0060 backfill and the app alike);
* a valuation card (``content.valuation``) whose value, report date or valuer differs from the
  property's last history row adds a row, whichever path wrote it: the Listing Editor (with who
  saved it), an owner's submission or the raw admin form (``content_edit``). Its report is the
  valuation document uploaded since the last row (for the first row: the only one), else none;
* 0060 turns each listing's current valuation card into its first row, dated when it was valued.
"""

from __future__ import annotations

import datetime as dt
import decimal
import json
import uuid

import pytest
from sqlalchemy.exc import IntegrityError

from app.models import Property
from app.services import listing_service, price_service
from app.tests.conftest import _migration
from app.tests.test_admin_property_guards_db import _admin_session, _form, _seed_property


def _doc(db, pid, title="Valuation report", kind="valuation", ago_days=0) -> uuid.UUID:
    doc_id = uuid.uuid4()
    db(
        "INSERT INTO documents (id, property_id, title, type, file_url, created_at) "
        "VALUES (:i, :p, :t, :k, 'x.pdf', now() - make_interval(days => :d))",
        i=doc_id,
        p=pid,
        t=title,
        k=kind,
        d=ago_days,
    )
    return doc_id


def _card(value=None, date=None, provider=None, **extra) -> dict:
    card = {"value": value, "reportDate": date, "provider": provider, **extra}
    return {"valuation": {k: v for k, v in card.items() if v is not None}}


def _rows(db, pid) -> list:
    return db(
        "SELECT value, valued_on, report_date_text, provider, document_id, source, created_by "
        "FROM property_valuations WHERE property_id=:p ORDER BY created_at, id",
        p=pid,
    )


async def _save(asession, pid, content: dict, actor=None) -> None:
    prop = await asession.get(Property, uuid.UUID(pid))
    await listing_service.apply_content(
        asession, prop=prop, new_content=content, section="valuation", actor_id=actor
    )
    await asession.commit()


@pytest.mark.asyncio
async def test_a_price_applies_from_when_it_was_recorded(db, asession):
    pid = _seed_property(db, slug="val-price")
    # an older row, as 0060 finds it: then backfilled
    db(
        "INSERT INTO property_prices (property_id, previous_price, price, created_at) "
        "VALUES (:p, 90, 100, now() - interval '40 days')",
        p=pid,
    )
    db(_migration("0060").PRICES_BACKFILL)
    # a price recorded by the app now
    await price_service.record_price(
        asession, property_id=uuid.UUID(pid), price="110", confirm_large=True
    )
    await asession.commit()
    rows = db(
        "SELECT price, created_at, effective_from FROM property_prices WHERE property_id=:p "
        "ORDER BY created_at",
        p=pid,
    )
    assert [r[0] for r in rows] == [decimal.Decimal("100.00"), decimal.Decimal("110.00")]
    assert all(r[2] == r[1] for r in rows)


@pytest.mark.asyncio
async def test_each_changed_valuation_card_adds_a_row(db, asession):
    pid = _seed_property(db, slug="val-editor")
    actor = db(
        "INSERT INTO users (email, full_name) VALUES ('valuer-staff@x.com', 'Staff') RETURNING id"
    )[0][0]
    _doc(db, pid, "Older report", ago_days=30)
    _doc(db, pid, "Old report", ago_days=20)
    _doc(db, pid, "Title deed", kind="legal")

    # the first row: two valuation reports and nothing tells which: none linked
    await _save(asession, pid, _card("2500000", "2026-03-15", "Knight Frank"), actor)
    assert _rows(db, pid) == [
        (
            decimal.Decimal("2500000.00"),
            dt.date(2026, 3, 15),
            "2026-03-15",
            "Knight Frank",
            None,
            "listing_editor",
            actor,
        )
    ]
    # saved again unchanged (the value written another way, the summary edited): nothing added
    await _save(asession, pid, _card("2500000.0", "2026-03-15", "Knight Frank", summary="x"))
    assert len(_rows(db, pid)) == 1
    # the card saved before its report is uploaded: no report (not an old one)
    await _save(asession, pid, _card("2600000", "03/04/2026", "CBRE"), actor)
    rows = _rows(db, pid)
    assert len(rows) == 2 and rows[1][1] is None and rows[1][2] == "03/04/2026"
    assert rows[1][4] is None
    # the report uploaded, then the next valuation: linked to it
    new_report = _doc(db, pid, "New report")
    await _save(asession, pid, _card("2700000", "2026-06-30", "CBRE"), actor)
    assert _rows(db, pid)[2][4] == new_report
    # the card emptied, or a value that is not one: nothing added; filled again with the same
    # valuation as the last row: nothing added
    for card in (_card(None, "2026-05-01", "CBRE"), _card("-5"), _card("1e20")):
        await _save(asession, pid, card, actor)
    await _save(asession, pid, _card("2700000", "2026-06-30", "CBRE"), actor)
    assert len(_rows(db, pid)) == 3


@pytest.mark.asyncio
async def test_other_paths_that_write_the_card_add_a_row_too(client, db, asession):
    await _admin_session(client, db)
    pid = _seed_property(db, slug="val-raw")
    content = json.dumps(_card(1800000, "15 March 2026", "JLL"))
    r = await client.post(
        f"/admin/property/edit/{pid}", data={**_form(db, pid), "content": content}
    )
    assert r.status_code in (200, 302, 303), r.text[:300]
    assert _rows(db, pid) == [
        (
            decimal.Decimal("1800000.00"),
            dt.date(2026, 3, 15),
            "15 March 2026",
            "JLL",
            None,
            "content_edit",
            None,
        )
    ]
    # a new listing created with a valuation card has it from its first save
    prop = Property(
        title="Valued from the start",
        slug=f"valued-{uuid.uuid4().hex[:6]}",
        location="Dubai",
        property_type="apartment",
        model="installment",
        total_value=1000,
        unit_price=10,
        content=_card("950000", provider="Savills"),
    )
    asession.add(prop)
    await asession.commit()
    assert [r[3] for r in _rows(db, prop.id)] == ["Savills"]


@pytest.mark.asyncio
async def test_the_migration_turns_each_card_into_a_first_row(db, asession, _sync_engine):
    mig = _migration("0060")
    for text in ("2026-03-15", "15 March 2026", "March 15, 2026", "15 Mar 2026", "Q1 2026", ""):
        assert mig.report_date(text) == listing_service.valuation_date(text), text

    one_doc = _seed_property(db, slug="val-mig-a")
    two_docs = _seed_property(db, slug="val-mig-b")
    no_value = _seed_property(db, slug="val-mig-c")
    odd = [_seed_property(db, slug=f"val-mig-odd{i}") for i in range(4)]
    doc = _doc(db, one_doc)
    _doc(db, two_docs, "A")
    _doc(db, two_docs, "B")
    cards = [
        (one_doc, _card(2500000, "15 March 2026", " Knight Frank ", recordedOn="2026-03-20")),
        (two_docs, _card("900000", "Q1 2026")),
        (no_value, _card(None, "2026-01-01", "Nobody")),
        # never stop the migration: too big for the column, not a number, written with commas
        (odd[0], _card("1e30")),
        (odd[1], _card("12345678901234567")),
        (odd[2], _card("1,200,000")),
        (odd[3], _card("NaN")),
    ]
    for pid, card in cards:
        db(
            "UPDATE properties SET content = CAST(:c AS jsonb) WHERE id=:i",
            c=json.dumps(card),
            i=pid,
        )
    db("DELETE FROM property_valuations")
    with _sync_engine.begin() as conn:
        mig.backfill(conn)
    assert _rows(db, one_doc) == [
        (
            decimal.Decimal("2500000.00"),
            dt.date(2026, 3, 15),
            "15 March 2026",
            "Knight Frank",
            doc,
            "listing",
            None,
        )
    ]
    # dated when it was valued (the card's recordedOn)
    stamped = db("SELECT created_at FROM property_valuations WHERE property_id=:p", p=one_doc)
    assert stamped[0][0].astimezone(dt.UTC).date() == dt.date(2026, 3, 20)
    b = _rows(db, two_docs)
    assert len(b) == 1 and b[0][1] is None and b[0][2] == "Q1 2026" and b[0][4] is None
    assert _rows(db, no_value) == []
    assert all(_rows(db, p) == [] for p in odd)


@pytest.mark.asyncio
async def test_a_valuation_must_be_a_real_value(db, asession):
    pid = _seed_property(db, slug="val-check")
    for sql in (
        "INSERT INTO property_valuations (property_id, value, source) VALUES (:p, 0, 'listing')",
        "INSERT INTO property_valuations (property_id, value, source) VALUES (:p, 5, 'guess')",
    ):
        with pytest.raises(IntegrityError):
            db(sql, p=pid)
