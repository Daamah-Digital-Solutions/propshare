"""S-55: the audit log in the Control Center, and AC-22 (every balance change is in it)."""

from __future__ import annotations

import csv
import io
import json
import pathlib
import re
import uuid

import pytest

from app.services import manual_deposit_service
from app.services.control import audit_view
from app.tests.cc_helpers import staff

IBAN = "AE070331234567890123456"


def _log(db, *, actor, action, entity_type, entity_id=None, before=None, after=None, at=None):
    import json

    db(
        "INSERT INTO audit_log (actor_id, action, entity_type, entity_id, before, after, ip,"
        " created_at) VALUES (:a, :ac, :t, :i, CAST(:b AS jsonb), CAST(:af AS jsonb), '10.1.2.3',"
        " COALESCE(CAST(:at AS timestamptz), now()))",
        a=actor,
        ac=action,
        t=entity_type,
        i=entity_id,
        b=None if before is None else json.dumps(before),
        af=None if after is None else json.dumps(after),
        at=at,
    )


@pytest.mark.asyncio
async def test_the_log_is_searched_and_shown_per_rights(client, db):
    audit_view._facets = None  # the filter lists are kept a few minutes
    fin, fin_id = await staff(client, db, "fin@x.com", roles=("finance",))
    comp, _ = await staff(client, db, "comp@x.com", roles=("compliance",))
    aud, _ = await staff(client, db, "aud@x.com", roles=("auditor",))
    cs, _ = await staff(client, db, "cs@x.com", roles=("customer_service",))
    db("SET LOCAL capimax.audit_truncate = 'allowed'; TRUNCATE audit_log")
    _log(
        db,
        actor=fin_id,
        action="payout_method.added",
        entity_type="payout_method",
        entity_id="pm-1",
        after={
            "iban": IBAN,
            "holder_name": "Laila Hassan",
            "amount": "5",
            "nested": [{"email": "l@h.com"}],
        },
        at="2026-11-01T10:00:00Z",
    )
    _log(
        db,
        actor=None,
        action="payout_method.removed",
        entity_type="payout_method",
        entity_id="pm-1",
        at="2026-11-03T10:00:00Z",
    )
    _log(
        db,
        actor=fin_id,
        action="withdrawal.marked_paid",
        entity_type="withdrawal",
        entity_id="w-1",
        at="2026-11-05T23:59:00Z",
    )

    # no audit area, no log
    r = await client.get("/api/v1/cc/audit", headers=cs)
    assert r.status_code == 403 and r.json()["error"]["details"] == {
        "area": "audit",
        "needs": "view",
    }
    # finance has no audit area either
    assert (await client.get("/api/v1/cc/audit", headers=fin)).status_code == 403

    page = (await client.get("/api/v1/cc/audit", headers=comp)).json()
    assert page["total"] == 3
    assert [r["action"] for r in page["rows"]] == [
        "withdrawal.marked_paid",
        "payout_method.removed",
        "payout_method.added",
    ]
    assert page["rows"][0]["actor_email"] == "fin@x.com"  # compliance sees personal data
    assert page["rows"][1]["actor_email"] is None  # the platform itself

    async def actions(**params) -> list[str]:
        r = await client.get("/api/v1/cc/audit", headers=comp, params=params)
        assert r.status_code == 200, r.text
        return [x["action"] for x in r.json()["rows"]]

    assert await actions(actor="FIN@") == ["withdrawal.marked_paid", "payout_method.added"]
    assert await actions(actor=str(fin_id)) == ["withdrawal.marked_paid", "payout_method.added"]
    assert await actions(action="payout_method") == ["payout_method.removed", "payout_method.added"]
    assert await actions(action="payout_method.added") == ["payout_method.added"]
    assert await actions(action="payout") == []  # a prefix is a whole word part, not letters
    assert await actions(entity_type="withdrawal", entity_id="w-1") == ["withdrawal.marked_paid"]
    # the end day is included whole; the start day from its first moment
    assert await actions(**{"from": "2026-11-03", "to": "2026-11-05"}) == [
        "withdrawal.marked_paid",
        "payout_method.removed",
    ]
    assert await actions(money="true") == ["withdrawal.marked_paid"]
    bad = await client.get("/api/v1/cc/audit", headers=comp, params={"from": "2026-13-01"})
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "CC_BAD_FILTER"
    bad = await client.get(
        "/api/v1/cc/audit", headers=comp, params={"from": "2026-11-05", "to": "2026-11-01"}
    )
    assert bad.status_code == 422
    two = (
        await client.get("/api/v1/cc/audit", headers=comp, params={"limit": 2, "offset": 2})
    ).json()
    assert two["total"] == 3 and [r["action"] for r in two["rows"]] == ["payout_method.added"]

    facets = (await client.get("/api/v1/cc/audit/facets", headers=comp)).json()
    assert facets["entity_types"] == ["payout_method", "withdrawal"]

    # one entry, before and after: the bank number hidden from compliance, whole for the auditor
    eid = page["rows"][2]["id"]
    one = (await client.get(f"/api/v1/cc/audit/{eid}", headers=comp)).json()
    assert one["after"]["iban"] == "••••3456"
    assert one["after"]["holder_name"] == "Laila Hassan" and one["after"]["amount"] == "5"
    assert one["after"]["nested"] == [{"email": "l@h.com"}]
    assert one["before"] is None and one["ip"] == "10.1.2.3"
    full = (await client.get(f"/api/v1/cc/audit/{eid}", headers=aud)).json()
    assert full["after"]["iban"] == IBAN
    for missing in (str(uuid.uuid4()), "not-an-id"):
        r = await client.get(f"/api/v1/cc/audit/{missing}", headers=comp)
        assert r.status_code == 404 and r.json()["error"]["code"] == "CC_NOT_FOUND"


@pytest.mark.asyncio
async def test_a_role_without_personal_or_bank_data_sees_them_hidden_everywhere(client, db):
    """No seeded role has the audit area without personal data, so one is made: it sees the
    log and downloads it, and every name, email, bank number and document number in it is
    hidden, by its key or by what the value looks like, on screen and in the file alike."""
    db(
        "INSERT INTO staff_roles (key, name, name_ar, sort)"
        " VALUES ('reader', 'Reader', 'قارئ', 99);"
        " INSERT INTO staff_role_areas (role_key, area, access, can_export)"
        " VALUES ('reader', 'audit', 'view', true)"
    )
    reader, _ = await staff(client, db, "reader@x.com", roles=("reader",))
    _, fin_id = await staff(client, db, "fin@x.com", roles=("finance",))
    db("SET LOCAL capimax.audit_truncate = 'allowed'; TRUNCATE audit_log")
    after = {
        "email": "l@h.com",
        "iban": IBAN,
        "to": "omar@gift.com",
        "name": "Laila Hassan",
        "bank_name": "Emirates NBD",
        "passport_no": "P1234567",
        "beneficiary": {"full_name": "Omar Said", "share": 50},
        "memo": "x@y.co",
        "account": "AE07 0331 2345 6789 0123 456",
        "amount": "250.00",
        "count": 3,
        "on": "2026-11-05",
        "query": {"q": "laila"},
    }
    _log(
        db,
        actor=fin_id,
        action="payout_method.added",
        entity_type="t",
        entity_id="=HYPERLINK(1)",
        after=after,
    )
    _log(db, actor=fin_id, action="payoutXmethod.added", entity_type="t")

    rows = (
        await client.get("/api/v1/cc/audit", headers=reader, params={"action": "payout_method"})
    ).json()["rows"]
    assert [r["action"] for r in rows] == ["payout_method.added"]  # the "_" is not a wildcard
    row = rows[0]
    assert row["actor_email"] == "f•••@x.com" and row["ip"] == "1•••"
    expected = {
        "email": "l•••@h.com",
        "iban": "••••3456",
        "to": "o•••@gift.com",
        "name": "L••• H•••",
        "bank_name": "Emirates NBD",
        "passport_no": "••••4567",
        "beneficiary": {"full_name": "O••• S•••", "share": 50},
        "memo": "x•••@y.co",
        "account": "••••3456",
        "amount": "250.00",
        "count": 3,
        "on": "2026-11-05",
        "query": {"q": "l•••"},
    }
    one = (await client.get(f"/api/v1/cc/audit/{row['id']}", headers=reader)).json()
    assert one["after"] == expected

    # who: whole email only, not its letters (a hit would confirm a hidden email)
    async def count(actor: str) -> int:
        r = await client.get("/api/v1/cc/audit", headers=reader, params={"actor": actor})
        return r.json()["total"]

    assert await count("fin@") == 0 and await count("FIN@x.com") == 2

    # the file: the same hiding, and no cell a spreadsheet would run as a formula
    r = await client.get(
        "/api/v1/cc/audit/export.csv", headers=reader, params={"action": "payout_method"}
    )
    assert r.status_code == 200, r.text
    body = r.content.decode("utf-8-sig")
    for secret in ("l@h.com", IBAN, "omar@gift.com", "Laila Hassan", "P1234567", "fin@x.com"):
        assert secret not in body, secret
    data = list(csv.reader(io.StringIO(body)))[8]
    assert data[1] == "f•••@x.com" and data[4] == "'=HYPERLINK(1)"
    assert json.loads(data[7]) == expected


@pytest.mark.asyncio
async def test_no_audit_area_opens_none_of_it(client, db):
    cs, _ = await staff(client, db, "cs@x.com", roles=("customer_service",))
    _log(db, actor=None, action="x.y", entity_type="t")
    eid = db("SELECT id FROM audit_log WHERE action = 'x.y'")[0][0]
    for path in ("/audit", "/audit/facets", f"/audit/{eid}", "/audit/export.csv"):
        r = await client.get(f"/api/v1/cc{path}", headers=cs)
        assert r.status_code == 403 and r.json()["error"]["code"] == "CC_FORBIDDEN", path


@pytest.mark.asyncio
async def test_a_download_needs_the_right_and_is_itself_logged(client, db):
    comp, _ = await staff(client, db, "comp@x.com", roles=("compliance",))
    aud, aud_id = await staff(client, db, "aud@x.com", roles=("auditor",))
    db("SET LOCAL capimax.audit_truncate = 'allowed'; TRUNCATE audit_log")
    _log(
        db,
        actor=None,
        action="payout_method.added",
        entity_type="payout_method",
        after={"iban": IBAN},
    )
    _log(db, actor=None, action="withdrawal.marked_paid", entity_type="withdrawal")

    r = await client.get("/api/v1/cc/audit/export.csv", headers=comp)  # view only, no download
    assert r.status_code == 403 and r.json()["error"]["details"]["needs"] == "export"
    assert db("SELECT count(*) FROM audit_log WHERE action = 'cc.export'")[0][0] == 0

    r = await client.get(
        "/api/v1/cc/audit/export.csv", headers=aud, params={"action": "payout_method"}
    )
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert 'filename="audit-log-' in r.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"))))
    assert rows[0] == ["Capimax PropShare", "Audit log"]
    assert rows[1] == ["Filters", "action = payout_method"]
    assert rows[3] == ["Extracted by", "aud@x.com"] and rows[4] == ["Rows", "1"]
    assert rows[5] == ["Currency", "USD"]
    assert rows[7][0] == "When (UTC)" and rows[8][2] == "payout_method.added"
    assert IBAN in rows[8][7]  # the auditor sees it whole

    logged = db("SELECT actor_id, entity_type, after FROM audit_log WHERE action = 'cc.export'")
    assert len(logged) == 1 and logged[0][0] == aud_id and logged[0][1] == "audit_log"
    assert logged[0][2] == {"list": "audit", "filters": "action = payout_method", "rows": 1}


@pytest.mark.asyncio
async def test_every_balance_change_is_in_the_log_with_who_before_and_after(client, db, asession):
    """AC-22. No code but wallet_service changes a balance, and wallet_service writes each
    change to the log with the balance before and after; a staff member's confirmation shows
    in the Control Center with who did it."""
    root = pathlib.Path(__file__).resolve().parents[1]
    writes = re.compile(
        r"\.(balance|pending_balance)\s*[+-]?=(?!=)|update\(Wallet\)|UPDATE\s+wallets", re.I
    )
    offenders = [
        f"{p.relative_to(root)}:{n}"
        for p in root.rglob("*.py")
        if "tests" not in p.parts and p.name != "wallet_service.py"
        for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
        if writes.search(line)
    ]
    assert offenders == []

    aud, _ = await staff(client, db, "aud@x.com", roles=("auditor",))
    _, fin_id = await staff(client, db, "fin@x.com", roles=("finance",))
    reg = await client.post(
        "/api/v1/auth/register",
        json={"email": "member@x.com", "password": "Passw0rd!23", "full_name": "Member"},
    )
    assert reg.status_code == 201, reg.text
    member = uuid.UUID(str(db("SELECT id FROM users WHERE email='member@x.com'")[0][0]))
    claim = await manual_deposit_service.create_bank_claim(
        asession,
        user_id=member,
        amount=250,
        platform_account_id=None,
        reference="ref-1",
        sender_name=None,
        idempotency_key=None,
    )
    await manual_deposit_service.admin_confirm(asession, payment_id=claim.id, actor_id=fin_id)
    await asession.commit()

    rows = (await client.get("/api/v1/cc/audit", headers=aud, params={"money": "true"})).json()[
        "rows"
    ]
    by_action = {x["action"]: x for x in rows}
    assert {"wallet.credit", "deposit.bank_claim.confirmed"} <= set(by_action)
    credit = by_action["wallet.credit"]
    assert credit["actor_email"] == "fin@x.com" and credit["created_at"]
    one = (await client.get(f"/api/v1/cc/audit/{credit['id']}", headers=aud)).json()
    assert one["before"] == {"balance": "0.00"}
    assert one["after"]["balance"] == "250.00" and one["after"]["amount"] == "250.00"
