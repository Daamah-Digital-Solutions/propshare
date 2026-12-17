"""S-43 / S-44, R-22 / R-23: requests and support, and the exceptions watchlist (P3-10)."""

from __future__ import annotations

import json

import pytest

from app.tests.cc_helpers import staff
from app.tests.test_cc_markets_db import _get, _register


def _ticket(
    db, *, kind="support", user=None, status="open", assigned=None, hours_ago=1,
    resolved_after=None, key=None, action=None, outcome=None, subject="Help",
) -> object:  # fmt: skip
    """A ticket opened ``hours_ago``; ``resolved_after``: hours it took to resolve."""
    return db(
        "INSERT INTO support_tickets (kind, user_id, status, subject, assigned_to, assigned_at,"
        " created_at, resolved_at, context, source, action_taken, outcome, linked_type, linked_id)"
        " VALUES (:k, :u, :s, :subj, CAST(:a AS uuid),"
        " CASE WHEN CAST(:a AS uuid) IS NULL THEN NULL ELSE now() END,"
        " now() - make_interval(hours => CAST(:h AS int)),"
        " CASE WHEN CAST(:r AS int) IS NULL THEN NULL ELSE now()"
        "  - make_interval(hours => CAST(:h AS int)) + make_interval(hours => CAST(:r AS int)) END,"
        " CAST(:ctx AS jsonb), 'system', CAST(:act AS text), CAST(:out AS text),"
        " CASE WHEN CAST(:k AS text) = 'ops_case' THEN 'payment' END,"
        " CASE WHEN CAST(:k AS text) = 'ops_case' THEN gen_random_uuid() END) RETURNING id",
        k=kind,
        u=user,
        s=status,
        subj=subject,
        a=assigned,
        h=hours_ago,
        r=resolved_after,
        ctx=json.dumps({"case_key": key} if key else {}),
        act=action,
        out=outcome,
    )[0][0]


async def _seed(client, db, cs) -> dict:
    laila = await _register(client, db, "laila@inv.com", "Laila Hassan")
    tess = await _register(client, db, "tess@inv.com", "Tess Test")
    db("UPDATE users SET is_test = true WHERE id = :u", u=tess)
    # requests: one open and unassigned, one in progress with customer service, one resolved in
    # 10 hours, one from a test account
    _ticket(db, user=laila, subject="Where is my certificate?")
    _ticket(db, user=laila, status="in_progress", assigned=cs, hours_ago=5)
    _ticket(db, user=laila, status="resolved", hours_ago=30, resolved_after=10)
    _ticket(db, user=tess, subject="Test ticket")
    # exceptions: an unlinked payment (open, with customer service), an overdue installment
    # (open, nobody), a failed payout closed with an outcome, an unknown trigger
    _ticket(db, kind="ops_case", key="payment_unlinked:1", assigned=cs, hours_ago=48,
            subject="Payment received but not applied")  # fmt: skip
    _ticket(db, kind="ops_case", key="installment:2", hours_ago=24, subject="Installment late")
    _ticket(db, kind="ops_case", key="payout_failed:3", status="closed", hours_ago=72,
            resolved_after=6, action="Paid again by hand", outcome="fixed")  # fmt: skip
    _ticket(db, kind="ops_case", key="something_new:4", hours_ago=2)
    return {"laila": laila, "tess": tess}


@pytest.mark.asyncio
async def test_requests_show_who_asked_who_has_it_and_how_long(client, db):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    cs_h, cs = await staff(client, db, "cs@x.com", roles=("customer_service",))
    await _seed(client, db, cs)

    r = (await _get(client, admin, "/support/requests")).json()
    assert r["counts"] == {"open": 1, "in_progress": 1, "resolved": 1}  # the test one left out
    assert r["open_now"] == 2 and r["open_unassigned"] == 1
    assert r["resolved"] == 1 and r["avg_hours_to_resolve"] == 10.0
    done = next(x for x in r["rows"] if x["state"] == "resolved")
    assert done["hours"] == 10.0 and not done["open"]
    mine = next(x for x in r["rows"] if x["state"] == "in_progress")
    assert mine["assignee"]["id"] == str(cs) and mine["hours"] >= 5 and mine["open"]
    assert mine["requester"]["name"] == "Laila Hassan"
    assert mine["file_url"] == f"/control-center/support/tickets/{mine['id']}"
    assert [a["id"] for a in r["assignees"]] == [str(cs)]

    t = (await _get(client, admin, "/support/requests", include_test="true")).json()
    assert t["counts"]["open"] == 2 and "Test ticket" in str(t)
    assert (await _get(client, admin, "/support/requests", state="open_any")).json()["total"] == 2
    assert (await _get(client, admin, "/support/requests", assignee="none")).json()["total"] == 2
    assert (await _get(client, cs_h, "/support/requests", assignee="me")).json()["total"] == 1
    for bad in ({"state": "lost"}, {"assignee": "x"}, {"start": "2026-02-01", "end": "2026-01-01"}):
        assert (await _get(client, admin, "/support/requests", **bad)).status_code == 422, bad
    # a period before anything was opened
    old = (await _get(client, admin, "/support/requests", end="2020-01-01")).json()
    assert old["total"] == 0 and old["counts"] == {}

    csv = await _get(client, admin, "/support/requests/export.csv", state="resolved")
    assert csv.status_code == 200
    assert "Laila Hassan" in csv.text and "10.0" in csv.text and "Test ticket" not in csv.text
    assert db("SELECT count(*) FROM audit_log WHERE action = 'cc.export'")[0][0] == 1


@pytest.mark.asyncio
async def test_exceptions_by_type_with_action_outcome_and_age(client, db):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    _, cs = await staff(client, db, "cs@x.com", roles=("customer_service",))
    await _seed(client, db, cs)

    r = (await _get(client, admin, "/support/exceptions")).json()
    assert r["scope"] == "all" and r["total"] == 4
    assert r["types"]["payment_unlinked"] == {"open": 1, "all": 1}
    assert r["types"]["installment"] == {"open": 1, "all": 1}
    assert r["types"]["payout_failed"] == {"open": 0, "all": 1}
    assert r["types"]["other"] == {"open": 1, "all": 1}
    assert r["open_now"] == 3 and r["open_unassigned"] == 2
    failed = next(x for x in r["rows"] if x["type"] == "payout_failed")
    assert failed["action_taken"] == "Paid again by hand" and failed["outcome"] == "fixed"
    assert failed["hours"] == 6.0 and not failed["open"]
    assert failed["linked"]["type"] == "payment"
    late = next(x for x in r["rows"] if x["type"] == "installment")
    assert late["hours"] >= 24 and late["open"] and late["assignee"] is None

    one = (await _get(client, admin, "/support/exceptions", type="installment")).json()
    assert one["total"] == 1 and one["counts"] == {"open": 1}
    other = (await _get(client, admin, "/support/exceptions", type="other")).json()
    assert other["total"] == 1
    assert (await _get(client, admin, "/support/exceptions", type="nope")).status_code == 422
    closed = (await _get(client, admin, "/support/exceptions", state="closed")).json()
    assert closed["total"] == 1

    csv = await _get(client, admin, "/support/exceptions/export.csv")
    assert csv.status_code == 200
    assert "Confirmed payment not applied to a purchase" in csv.text
    assert "Paid again by hand" in csv.text and "scope=all" in csv.text


@pytest.mark.asyncio
async def test_customer_service_sees_its_own_exceptions_and_finance_sees_all(client, db):
    await staff(client, db, "admin@x.com", admin=True)
    cs_h, cs = await staff(client, db, "cs@x.com", roles=("customer_service",))
    await _seed(client, db, cs)

    mine = (await _get(client, cs_h, "/support/exceptions")).json()
    assert mine["scope"] == "assigned to me" and mine["total"] == 1
    assert mine["rows"][0]["type"] == "payment_unlinked"
    assert mine["types"]["installment"] == {"open": 0, "all": 0}
    # customer service sees the requester's name (it talks to the customer)
    reqs = (await _get(client, cs_h, "/support/requests")).json()
    assert "Laila Hassan" in str(reqs)

    fin_h, _ = await staff(client, db, "fin@x.com", roles=("finance",))
    allx = (await _get(client, fin_h, "/support/exceptions")).json()
    assert allx["scope"] == "all" and allx["total"] == 4
    # finance does not open the customers' requests
    assert (await _get(client, fin_h, "/support/requests")).status_code == 403

    db("INSERT INTO staff_roles (key, name, name_ar, sort) VALUES ('ro', 'Ro', 'قراءة', 99)")
    db("INSERT INTO staff_role_areas (role_key, area, access) VALUES ('ro', 'parties', 'view')")
    ro, _ = await staff(client, db, "ro@x.com", roles=("ro",))
    for path in ("/support/requests", "/support/exceptions", "/support/exceptions/export.csv"):
        assert (await _get(client, ro, path)).status_code == 403, path
    # the refused download leaves a trace, kept although the request failed
    kept = db(
        "SELECT entity_id, actor_id IS NOT NULL FROM audit_log WHERE action = 'cc.export_refused'"
    )
    assert [tuple(r) for r in kept] == [("support", True)]


@pytest.mark.asyncio
async def test_a_reopened_request_runs_again_and_a_case_without_a_key_is_other(client, db):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    laila = await _register(client, db, "laila@inv.com", "Laila Hassan")
    # resolved after 2 hours, then reopened: open, not resolved, and its time runs on
    _ticket(db, user=laila, status="open", hours_ago=30, resolved_after=2)
    # a customer's ticket keeps the record it is about in context.refs
    db(
        "INSERT INTO support_tickets (kind, user_id, status, subject, context, source)"
        " VALUES ('support', :u, 'open', 'My payment',"
        ' CAST(\'{"refs": {"payment_id": "5e0c5a8e-0000-4000-8000-000000000001"}}\' AS jsonb),'
        " 'assistant')",
        u=laila,
    )
    r = (await _get(client, admin, "/support/requests")).json()
    assert r["resolved"] == 0 and r["avg_hours_to_resolve"] is None and r["open_now"] == 2
    reopened = next(x for x in r["rows"] if x["subject"] == "Help")
    assert reopened["open"] and reopened["hours"] >= 30
    paid = next(x for x in r["rows"] if x["subject"] == "My payment")
    assert paid["linked"] == {
        "type": "payment",
        "id": "5e0c5a8e-0000-4000-8000-000000000001",
        "ref": None,
    }
    # a case opened by hand, with no case key, is counted and listed under "other"
    _ticket(db, kind="ops_case", hours_ago=3, subject="Made by hand")
    x = (await _get(client, admin, "/support/exceptions")).json()
    assert x["types"]["other"] == {"open": 1, "all": 1}
    other = (await _get(client, admin, "/support/exceptions", type="other")).json()
    assert other["total"] == 1 and other["rows"][0]["subject"] == "Made by hand"


@pytest.mark.asyncio
async def test_reopening_a_ticket_clears_its_resolution(client, db):
    from app.core.db import session_scope
    from app.services import ticket_service

    laila = await _register(client, db, "laila@inv.com", "Laila Hassan")
    tid = _ticket(db, user=laila, status="open")
    async with session_scope() as s:
        await ticket_service.set_status(s, actor_id=None, ticket_id=tid, status="resolved")
    assert db("SELECT resolved_at IS NOT NULL FROM support_tickets WHERE id = :t", t=tid) == [
        (True,)
    ]
    async with session_scope() as s:
        await ticket_service.user_reply(s, user_id=laila, ticket_id=tid, body="Still waiting")
    assert db("SELECT status, resolved_at FROM support_tickets WHERE id = :t", t=tid) == [
        ("open", None)
    ]


@pytest.mark.asyncio
async def test_a_ticket_file_is_read_answered_and_closed_in_the_control_center(client, db):
    """R6: the old admin panel's ticket page and reply form, in the Control Center."""
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    cs_h, cs = await staff(client, db, "cs@x.com", roles=("customer_service",))
    await _seed(client, db, cs)
    tid = str(db("SELECT id FROM support_tickets WHERE subject = 'Where is my certificate?'")[0][0])
    db(
        "INSERT INTO support_ticket_messages (ticket_id, author_type, body) VALUES"
        " (:t, 'user', 'I paid last week and see no certificate.')",
        t=tid,
    )

    async def post(h, what, **body):
        return await client.post(f"/api/v1/cc/support/tickets/{tid}/{what}", headers=h, json=body)

    f = (await _get(client, cs_h, f"/support/tickets/{tid}")).json()
    assert (f["state"], f["requester"]["name"], f["subject"]) == (
        "open",
        "Laila Hassan",
        "Where is my certificate?",
    )
    assert [m["body"] for m in f["messages"]] == ["I paid last week and see no certificate."]
    assert f["can"] == {"reply": True, "status": True, "take": True, "release": False}

    r = await post(cs_h, "release")
    assert r.status_code == 409  # not with them
    taken = (await post(cs_h, "take")).json()
    assert taken["mine"] and taken["assignee"]["id"] == str(cs)
    assert taken["can"]["release"] and not taken["can"]["take"]

    def told() -> int:  # the customer's notices about this ticket
        return db(
            "SELECT count(*) FROM notifications n JOIN support_tickets t ON t.user_id = n.user_id"
            " WHERE t.id = :t AND n.type = 'support_ticket'",
            t=tid,
        )[0][0]

    assert (await post(cs_h, "reply", body="   ")).status_code == 422
    before = told()
    note = (await post(cs_h, "reply", body="Checking with finance.", internal=True)).json()
    assert note["state"] == "open" and note["messages"][-1]["internal"] is True
    assert told() == before  # an internal note stays with the team
    ans = (await post(cs_h, "reply", body="Your certificate is issued now.")).json()
    assert ans["state"] == "waiting_user"  # answered: waiting for the customer
    assert told() == before + 1  # the customer is told of the answer
    assert ans["messages"][-1]["author"]["id"] == str(cs)
    done = (
        await post(
            cs_h,
            "reply",
            body="Closing this one.",
            status="resolved",
            action_taken="Issued the certificate",
            outcome="fixed",
        )
    ).json()
    assert (done["state"], done["outcome"], done["action_taken"]) == (
        "resolved",
        "fixed",
        "Issued the certificate",
    )
    assert done["resolved_at"] and not done["open"]
    actions = [h["action"] for h in done["history"]]
    assert "ticket.assigned" in actions and actions.count("ticket.replied") == 3
    assert (await post(cs_h, "status", status="lost")).status_code == 422
    again = (await post(cs_h, "status", status="open")).json()
    assert again["state"] == "open" and again["resolved_at"] is None

    # an exception: customer service opens only the ones it holds, and handles them on the list
    mine = str(
        db("SELECT id FROM support_tickets WHERE context->>'case_key' = 'payment_unlinked:1'")[0][0]
    )
    other = str(
        db("SELECT id FROM support_tickets WHERE context->>'case_key' = 'installment:2'")[0][0]
    )
    c = (await _get(client, cs_h, f"/support/tickets/{mine}")).json()
    assert c["kind"] == "ops_case" and c["can"]["reply"] is False
    r = await client.post(
        f"/api/v1/cc/support/tickets/{mine}/reply", headers=cs_h, json={"body": "x"}
    )
    assert r.status_code == 403
    assert (await _get(client, cs_h, f"/support/tickets/{other}")).status_code == 404
    assert (await _get(client, admin, f"/support/tickets/{other}")).status_code == 200
    assert (await _get(client, admin, "/support/tickets/nope")).status_code == 404

    # a role without the support area does not open a customer's request
    db("INSERT INTO staff_roles (key, name, name_ar, sort) VALUES ('fv', 'Fv', 'مالية', 99)")
    db("INSERT INTO staff_role_areas (role_key, area, access) VALUES ('fv', 'finance', 'view')")
    fv, _ = await staff(client, db, "fv@x.com", roles=("fv",))
    assert (await _get(client, fv, f"/support/tickets/{tid}")).status_code == 403
