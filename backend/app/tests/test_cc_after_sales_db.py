"""S-42 / R-21: after-sales in one place, counted by state, period, party and property (P3-10)."""

from __future__ import annotations

import datetime as dt

import pytest

from app.tests.cc_helpers import staff
from app.tests.test_cc_markets_db import _get, _property, _register


def _plan(db, who, prop) -> object:
    return db(
        "INSERT INTO installment_plans (investor_id, property_id, units_total, unit_price,"
        " down_payment_pct, duration_months, fee_rate, management_fee_rate, status)"
        " VALUES (:o, :p, 4, 100, 25, 3, 4, 1, 'active') RETURNING id",
        o=who,
        p=prop,
    )[0][0]


def _due(db, plan, seq: int, due: dt.date, status: str) -> None:
    db(
        "INSERT INTO installment_payments (plan_id, seq, kind, due_date, base_amount,"
        " fee_amount, total_amount, vest_units, status) VALUES (:p, :s, 'installment', :d, 100,"
        " 4, 104, 1, :st)",
        p=plan,
        s=seq,
        d=due,
        st=status,
    )


async def _seed(client, db) -> dict:
    laila = await _register(client, db, "laila@inv.com", "Laila Hassan")
    omar = await _register(client, db, "omar@inv.com", "Omar Said")
    tess = await _register(client, db, "tess@inv.com", "Tess Test")
    db("UPDATE users SET is_test = true WHERE id = :u", u=tess)
    marina = _property(db, "Marina Heights", "marina")
    creek = _property(db, "Creek Tower", "creek")
    today = dt.date.today()
    # Laila's plan on Marina: one paid, one past due (the job never marked it), one later
    plan = _plan(db, laila, marina)
    _due(db, plan, 0, today - dt.timedelta(days=40), "paid")
    _due(db, plan, 1, today - dt.timedelta(days=5), "scheduled")
    _due(db, plan, 2, today + dt.timedelta(days=25), "scheduled")
    # Tess (a test account) has a plan on Creek, left out unless asked for
    _due(db, _plan(db, tess, creek), 0, today - dt.timedelta(days=3), "scheduled")
    # a unit transfer Laila -> Omar, delivered; one cancelled
    for ref, status in (("TR-1", "delivered"), ("TR-2", "cancelled")):
        db(
            "INSERT INTO transfers (reference, sender_id, recipient_id, recipient_email, asset,"
            " property_id, units, amount, deliver_on, status, idempotency_key) VALUES (:r, :s,"
            " :o, 'omar@inv.com', 'units', :p, 2, 200, current_date, :st, :r)",
            r=ref,
            s=laila,
            o=omar,
            p=marina,
            st=status,
        )
    # an estate claim filed by Omar about Laila
    db(
        "INSERT INTO estate_claims (reference, status, reason, claimant_name, claimant_email,"
        " claimant_country, holder_name, claimant_user_id, subject_user_id) VALUES ('EC-1',"
        " 'submitted', 'death', 'Omar Said', 'omar@inv.com', 'EG', 'Laila Hassan', :o, :l)",
        o=omar,
        l=laila,
    )
    db("UPDATE wallets SET balance = 50 WHERE user_id = :u", u=laila)
    return {"laila": laila, "omar": omar, "tess": tess, "marina": marina, "creek": creek}


@pytest.mark.asyncio
async def test_after_sales_counts_each_kind_by_state_party_and_property(client, db):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    ids = await _seed(client, db)

    inst = (await _get(client, admin, "/after-sales", kind="installments")).json()
    # past due and not paid reads as overdue, whether or not the job marked it
    assert inst["counts"] == {"paid": 1, "overdue": 1, "scheduled": 1}
    assert inst["total"] == len(inst["rows"]) == 3
    assert {r["party"]["name"] for r in inst["rows"]} == {"Laila Hassan"}
    late = (await _get(client, admin, "/after-sales", kind="installments", state="overdue")).json()
    assert [(r["state"], r["amount"], r["property"]) for r in late["rows"]] == [
        ("overdue", "104.00", "Marina Heights")
    ]
    # the period reads the due date: only the payment due later
    later = dt.date.today() + dt.timedelta(days=20)
    ahead = (
        await _get(client, admin, "/after-sales", kind="installments", start=later.isoformat())
    ).json()
    assert ahead["counts"] == {"scheduled": 1}
    # test data on request
    t = (await _get(client, admin, "/after-sales", kind="installments", include_test="true")).json()
    assert t["counts"]["overdue"] == 2

    tr = (await _get(client, admin, "/after-sales", kind="transfers")).json()
    assert tr["counts"] == {"delivered": 1, "cancelled": 1}
    # a party filter finds the record from either side
    omar = (
        await _get(client, admin, "/after-sales", kind="transfers", party=str(ids["omar"]))
    ).json()
    assert omar["total"] == 2 and omar["rows"][0]["other"]["name"] == "Omar Said"
    none = (
        await _get(client, admin, "/after-sales", kind="transfers", property=str(ids["creek"]))
    ).json()
    assert none["total"] == 0

    cl = (await _get(client, admin, "/after-sales", kind="claims")).json()
    assert [(r["ref"], r["state"], r["party"]["name"]) for r in cl["rows"]] == [
        ("EC-1", "submitted", "Omar Said")
    ]
    bal = (await _get(client, admin, "/after-sales", kind="balances")).json()
    assert bal["dated"] is False and bal["counts"]["positive"] == 1

    s = (await _get(client, admin, "/after-sales/summary")).json()["kinds"]
    assert (s["installments"], s["transfers"], s["claims"], s["gifts"]) == (3, 2, 1, 0)
    assert set(s) == {
        "installments", "returns", "certificates", "transfers", "balances", "gifts", "family",
        "beneficiaries", "claims",
    }  # fmt: skip

    for bad in ({"kind": "x"}, {"party": "nope"}, {"start": "2026-02-01", "end": "2026-01-01"}):
        assert (await _get(client, admin, "/after-sales", **bad)).status_code == 422, bad

    csv = await _get(client, admin, "/after-sales/export.csv", kind="installments")
    assert csv.status_code == 200, csv.text
    text = csv.content.decode("utf-8-sig")
    assert "Laila Hassan" in text and "overdue" in text and "Tess Test" not in text
    assert db("SELECT count(*) FROM audit_log WHERE action = 'cc.export'")[0][0] == 1


@pytest.mark.asyncio
async def test_after_sales_needs_the_area_and_hides_people(client, db):
    await staff(client, db, "admin@x.com", admin=True)
    await _seed(client, db)
    db("INSERT INTO staff_roles (key, name, name_ar, sort) VALUES ('as', 'After', 'بعد', 99)")
    db("INSERT INTO staff_role_areas (role_key, area, access) VALUES ('as', 'after_sales', 'view')")
    reader, _ = await staff(client, db, "reader@x.com", roles=("as",))
    r = (await _get(client, reader, "/after-sales", kind="transfers")).json()
    assert r["total"] == 2 and "Laila" not in str(r) and "omar@" not in str(r)
    assert (await _get(client, reader, "/after-sales/export.csv")).status_code == 403
    fin, _ = await staff(client, db, "fin@x.com", roles=("finance",))
    for path in ("/after-sales", "/after-sales/summary", "/after-sales/export.csv"):
        assert (await _get(client, fin, path)).status_code == 403, path


@pytest.mark.asyncio
async def test_a_plan_not_started_is_not_late_and_a_test_recipient_is_test_data(client, db):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    ids = await _seed(client, db)
    # a plan waiting for its first payment: its down payment is not late, whatever its date
    waiting = _plan(db, ids["omar"], ids["creek"])
    db("UPDATE installment_plans SET status = 'pending_payment' WHERE id = :p", p=waiting)
    _due(db, waiting, 0, dt.date.today() - dt.timedelta(days=3), "scheduled")
    inst = await _get(client, admin, "/after-sales", kind="installments", party=ids["omar"])
    assert inst.json()["counts"] == {"scheduled": 1}
    # the overdue one comes first on "All"
    rows = (await _get(client, admin, "/after-sales", kind="installments")).json()["rows"]
    assert rows[0]["state"] == "overdue"
    # a transfer from a real account to a test account is test data
    db(
        "INSERT INTO transfers (reference, sender_id, recipient_id, recipient_email, asset,"
        " property_id, units, amount, deliver_on, status, idempotency_key) VALUES ('TR-9', :s,"
        " :o, 'tess@inv.com', 'units', :p, 1, 100, current_date, 'delivered', 'TR-9')",
        s=ids["laila"],
        o=ids["tess"],
        p=ids["marina"],
    )
    tr = (await _get(client, admin, "/after-sales", kind="transfers")).json()
    assert "TR-9" not in str(tr) and tr["total"] == 2
    tr = (await _get(client, admin, "/after-sales", kind="transfers", include_test="true")).json()
    assert "TR-9" in str(tr)
