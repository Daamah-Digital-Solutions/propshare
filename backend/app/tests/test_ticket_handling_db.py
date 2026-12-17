"""Control Center DF-16 — what a ticket is about and how it was handled.

* staff assign a ticket (who, since when; audited) and record what they did and how it ended;
* every operational case names the record it is about (a payment, a withdrawal, an installment,
  a reconciliation check), and 0062 fills that in for the cases already open;
* three new cases: an installment overdue, a payout that failed or came back, and a payment that
  succeeded but changed nothing (no wallet entry, no purchase, no plan).
"""

from __future__ import annotations

import datetime as dt
import uuid

import pytest
from sqlalchemy.exc import IntegrityError

from app.core.errors import AppError
from app.services import ops_case_service, ticket_service
from app.tests.conftest import _migration
from app.tests.test_admin_property_guards_db import ADMIN_EMAIL, _admin_session, _seed_property


def _user(db, email: str, *, admin: bool = False) -> uuid.UUID:
    uid = db("INSERT INTO users (email, full_name) VALUES (:e, 'T') RETURNING id", e=email)[0][0]
    if admin:
        db("INSERT INTO user_roles (user_id, role) VALUES (:i, 'admin')", i=uid)
    return uid


def _ticket(db, **cols) -> uuid.UUID:
    names = ", ".join(cols)
    values = ", ".join(f"CAST(:{k} AS jsonb)" if k == "context" else f":{k}" for k in cols)
    return db(f"INSERT INTO support_tickets ({names}) VALUES ({values}) RETURNING id", **cols)[0][0]


def _case(db, prefix: str) -> list:
    return db(
        "SELECT linked_type, linked_id, linked_ref, category, priority FROM support_tickets "
        "WHERE kind='ops_case' AND context->>'case_key' LIKE :k ORDER BY created_at",
        k=f"{prefix}%",
    )


@pytest.mark.asyncio
async def test_staff_assign_and_record_how_a_ticket_ended(db, asession):
    admin = _user(db, "desk@x.com", admin=True)
    member = _user(db, "member@x.com")
    tid = _ticket(db, subject="Help", user_id=member)

    await ticket_service.assign(asession, actor_id=admin, ticket_id=tid, assignee_id=admin)
    await asession.commit()
    row = db("SELECT assigned_to, assigned_at FROM support_tickets WHERE id=:t", t=tid)[0]
    assert row[0] == admin and row[1] is not None
    # only staff can hold a ticket
    with pytest.raises(AppError):
        await ticket_service.assign(asession, actor_id=admin, ticket_id=tid, assignee_id=member)
    await asession.rollback()
    await ticket_service.assign(asession, actor_id=admin, ticket_id=tid, assignee_id=None)
    await asession.commit()
    assert db("SELECT assigned_to, assigned_at FROM support_tickets WHERE id=:t", t=tid)[0] == (
        None,
        None,
    )
    assert [
        r[0]
        for r in db(
            "SELECT after->>'assigned_to' FROM audit_log WHERE action='ticket.assigned' "
            "AND entity_id=:t ORDER BY created_at",
            t=str(tid),
        )
    ] == [str(admin), None]

    # the reply that resolves it says what was done and how it ended
    await ticket_service.staff_reply(
        asession,
        actor_id=admin,
        ticket_id=tid,
        body="Refunded to your wallet.",
        new_status="resolved",
        action_taken="  Refunded the double charge to the wallet.  ",
        outcome="refunded",
    )
    await asession.commit()
    assert db("SELECT status, action_taken, outcome FROM support_tickets WHERE id=:t", t=tid) == [
        ("resolved", "Refunded the double charge to the wallet.", "refunded")
    ]
    assert db(
        "SELECT after->>'outcome' FROM audit_log WHERE action='ticket.handled' AND entity_id=:t",
        t=str(tid),
    ) == [("refunded",)]
    # an action of spaces only, or the same outcome again, records nothing new
    await ticket_service.staff_reply(
        asession, actor_id=admin, ticket_id=tid, body="Noted.", internal=True, action_taken="   "
    )
    await ticket_service.record_handling(
        asession, actor_id=admin, ticket_id=tid, action_taken=None, outcome="refunded"
    )
    await asession.commit()
    assert (
        db(
            "SELECT count(*) FROM audit_log WHERE action='ticket.handled' AND entity_id=:t",
            t=str(tid),
        )[0][0]
        == 1
    )
    with pytest.raises(AppError):
        await ticket_service.record_handling(
            asession, actor_id=admin, ticket_id=tid, action_taken=None, outcome="lost"
        )
    await asession.rollback()
    # the database holds the same rules
    for sql in (
        "UPDATE support_tickets SET outcome='lost' WHERE id=:t",
        "UPDATE support_tickets SET assigned_to=:a WHERE id=:t",
    ):
        with pytest.raises(IntegrityError):
            db(sql, t=tid, a=admin)


@pytest.mark.asyncio
async def test_the_sweep_opens_the_new_cases_linked_to_their_record(db, asession):
    member = _user(db, "late@x.com")
    pid = _seed_property(db, slug="late-plan", units=100)
    # an active plan of 10 units (taken off sale): one installment 10 days late, one paid,
    # one due tomorrow
    db("UPDATE properties SET available_units = 90 WHERE id=:p", p=pid)
    plan = db(
        "INSERT INTO installment_plans (investor_id, property_id, units_total, unit_price, "
        "down_payment_pct, duration_months, fee_rate, management_fee_rate) "
        "VALUES (:u, :p, 10, 100, 20, 12, 0, 0) RETURNING id",
        u=member,
        p=pid,
    )[0][0]
    today = dt.date.today()
    late = None
    # one 10 days late, one paid, one due tomorrow, one late but before the look-back window
    for seq, due, status in (
        (1, today - dt.timedelta(days=10), "scheduled"),
        (2, today - dt.timedelta(days=40), "paid"),
        (3, today + dt.timedelta(days=1), "scheduled"),
        (4, today - dt.timedelta(days=ops_case_service.LOOKBACK_DAYS + 30), "scheduled"),
    ):
        pay = db(
            "INSERT INTO installment_payments (plan_id, seq, kind, due_date, base_amount, "
            "fee_amount, total_amount, vest_units, status) "
            "VALUES (:p, :s, 'installment', :d, 80, 0, 80, 1, :st) RETURNING id",
            p=plan,
            s=seq,
            d=due,
            st=status,
        )[0][0]
        late = late or pay
    # payouts: failed by the provider; marked failed by the team (their own decision); failed
    # by the provider long ago; paid
    staff = _user(db, "payout-desk@x.com", admin=True)
    wd = {}
    for name, status, reviewer, days in (
        ("auto", "failed", None, 1),
        ("by_staff", "failed", staff, 1),
        ("old", "failed", None, ops_case_service.LOOKBACK_DAYS + 5),
        ("paid", "completed", None, 1),
    ):
        wd[name] = db(
            "INSERT INTO withdrawals (user_id, amount, method, provider, destination, status, "
            "failure_reason, reviewed_by, updated_at) VALUES (:u, 50, 'bank', 'stripe', "
            "'{}'::jsonb, :s, 'IBAN closed', :r, now() - make_interval(days => :d)) RETURNING id",
            u=member,
            s=status,
            r=reviewer,
            d=days,
        )[0][0]

    def paid(purpose="deposit", minutes=180, **links):
        cols = "".join(f", {k}" for k in links)
        vals = "".join(f", :{k}" for k in links)
        return db(
            "INSERT INTO payments (user_id, provider, amount, currency, status, purpose, "
            f"created_at{cols}) VALUES (:u, 'stripe', 25, 'USD', 'succeeded', :purpose, "
            f"now() - make_interval(mins => :m){vals}) RETURNING id",
            u=member,
            purpose=purpose,
            m=minutes,
            **links,
        )[0][0]

    # succeeded payments: one that changed nothing, one credited, one too recent to judge,
    # one that bought units, one whose plan is running, one whose plan was dropped unrefunded
    lost, credited, fresh = paid(), paid(), paid(minutes=10)
    db(
        "INSERT INTO transactions (user_id, type, amount, status, reference_id, source_type, "
        "source_id) VALUES (:u, 'deposit', 25, 'completed', :p, 'payment', :p)",
        u=member,
        p=credited,
    )
    db("UPDATE wallets SET balance = balance + 25 WHERE user_id=:u", u=member)
    bought = db(
        "INSERT INTO investments (user_id, property_id, units, amount, status) "
        "VALUES (:u, :p, 0, 25, 'confirmed') RETURNING id",
        u=member,
        p=pid,
    )[0][0]
    paid("investment", related_investment_id=bought)
    paid("installment", related_plan_id=plan)
    dropped = db(
        "INSERT INTO installment_plans (investor_id, property_id, units_total, unit_price, "
        "down_payment_pct, duration_months, fee_rate, management_fee_rate, status) "
        "VALUES (:u, :p, 1, 100, 20, 12, 0, 0, 'cancelled') RETURNING id",
        u=member,
        p=pid,
    )[0][0]
    unrefunded = paid("installment", related_plan_id=dropped)

    await ops_case_service.sweep(asession)
    await asession.commit()
    assert _case(db, "installment:") == [
        ("installment_payment", late, None, "installments", "normal")
    ]
    assert _case(db, "payout_failed:") == [
        ("withdrawal", wd["auto"], None, "withdrawals", "normal")
    ]
    # opened in one transaction: same time, no order between them
    assert {r[1] for r in _case(db, "payment_unlinked:")} == {lost, unrefunded}
    assert {r[0] for r in _case(db, "payment_unlinked:")} == {"payment"}
    # one case each, ever: closed, it is not opened again
    db("UPDATE support_tickets SET status='closed' WHERE kind='ops_case'")
    again = await ops_case_service.sweep(asession)
    await asession.commit()
    assert again["opened"] == 0
    assert [len(_case(db, k)) for k in ("installment:", "payout_failed:", "payment_unlinked:")] == [
        1,
        1,
        2,
    ]
    _ = fresh


@pytest.mark.asyncio
async def test_the_migration_links_the_cases_already_open(db, asession):
    pay, wd = uuid.uuid4(), uuid.uuid4()
    cases = {
        "payment": _ticket(db, kind="ops_case", context=f'{{"payment_id": "{pay}"}}'),
        "withdrawal": _ticket(db, kind="ops_case", context=f'{{"withdrawal_id": "{wd}"}}'),
        "check": _ticket(db, kind="ops_case", context='{"check": "wallet_balance"}'),
        "garbage": _ticket(db, kind="ops_case", context='{"payment_id": "not-an-id"}'),
        "member": _ticket(db, context='{"refs": {"payment_id": "x"}}'),
    }
    db("UPDATE support_tickets SET linked_type=NULL, linked_id=NULL, linked_ref=NULL")
    for sql in _migration("0062").BACKFILL:
        db(sql)
    got = {
        name: db("SELECT linked_type, linked_id, linked_ref FROM support_tickets WHERE id=:t", t=t)[
            0
        ]
        for name, t in cases.items()
    }
    assert got == {
        "payment": ("payment", pay, None),
        "withdrawal": ("withdrawal", wd, None),
        "check": ("reconciliation_check", None, "wallet_balance"),
        "garbage": (None, None, None),
        "member": (None, None, None),
    }
    # the app reads a context the same way
    assert ops_case_service.link_of({"payment_id": str(pay)}) == ("payment", pay, None)
    assert ops_case_service.link_of({"check": "c"}) == ("reconciliation_check", None, "c")
    assert ops_case_service.link_of({"payment_id": "nope"}) == (None, None, None)


@pytest.mark.asyncio
async def test_the_admin_desk_assigns_and_records_the_outcome(client, db):
    await _admin_session(client, db)
    admin = db("SELECT id FROM users WHERE email=:e", e=ADMIN_EMAIL)[0][0]
    wd = db(
        "INSERT INTO withdrawals (user_id, amount, method, provider, destination, status) "
        "VALUES (:u, 50, 'bank', 'manual', '{}'::jsonb, 'failed') RETURNING id",
        u=admin,
    )[0][0]
    tid = _ticket(
        db,
        kind="ops_case",
        subject="Payout failed",
        linked_type="withdrawal",
        linked_id=wd,
        context="{}",
    )
    r = await client.get(f"/admin/support-ticket/action/ticket-take?pks={tid}")
    assert r.status_code in (200, 302)
    assert db("SELECT assigned_to FROM support_tickets WHERE id=:t", t=tid)[0][0] == admin
    page = await client.get(f"/admin/support-ticket/details/{tid}")
    assert page.status_code == 200 and f"/admin/withdrawal/details/{wd}" in page.text
    form = await client.get(f"/admin/support-ticket/reply/{tid}")
    assert 'name="outcome"' in form.text and 'value="no_action_needed"' in form.text
    r = await client.post(
        f"/admin/support-ticket/reply/{tid}",
        data={
            "body": "Paid again by hand.",
            "internal": "1",
            "status": "resolved",
            "action_taken": "Sent the payout again to the new IBAN.",
            "outcome": "fixed",
        },
    )
    assert r.status_code in (200, 303), r.text[:300]
    assert db("SELECT status, outcome, action_taken FROM support_tickets WHERE id=:t", t=tid) == [
        ("resolved", "fixed", "Sent the payout again to the new IBAN.")
    ]
    # an unknown outcome is refused on the form, nothing saved
    r = await client.post(
        f"/admin/support-ticket/reply/{tid}", data={"body": "x", "outcome": "lost"}
    )
    assert r.status_code == 400 and "Unknown outcome" in r.text
    assert db("SELECT count(*) FROM support_ticket_messages WHERE ticket_id=:t", t=tid)[0][0] == 1
    await client.get(f"/admin/support-ticket/action/ticket-release?pks={tid}")
    assert db("SELECT assigned_to, assigned_at FROM support_tickets WHERE id=:t", t=tid) == [
        (None, None)
    ]
