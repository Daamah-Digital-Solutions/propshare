"""Control Center DF-21 — the admin panel leaves an audit row for every change, export, private
document read and sign-in, and the audit log itself can only grow.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy.exc import DBAPIError

from app.admin_audit import MASK, changes, snapshot
from app.models import KycVerification, Withdrawal
from app.models.payout_methods import PlatformBankAccount, UserBankAccount
from app.services.integrations import storage
from app.tests.test_admin_property_guards_db import ADMIN_EMAIL, PW, _admin_session, _seed_property


def _audit(db, action: str) -> list:
    return db(
        "SELECT entity_id, before, after, actor_id, ip FROM audit_log WHERE action=:a "
        "ORDER BY created_at",
        a=action,
    )


_FORM = {
    "bank_name": "CIB",
    "account_holder": "Capimax PropShare",
    "iban": "EG380019000500000000263180002",
    "account_number": "",
    "swift_bic": "CIBEEGCX",
    "currency": "USD",
    "country": "Egypt",
    "instructions": "Quote your reference.",
    "is_active": "y",
    "sort_order": "0",
}


@pytest.mark.asyncio
async def test_every_change_on_a_raw_screen_is_audited_with_what_changed(client, db):
    await _admin_session(client, db)
    admin = db("SELECT id FROM users WHERE email=:e", e=ADMIN_EMAIL)[0][0]

    r = await client.post("/admin/platform-bank-account/create", data=_FORM)
    assert r.status_code in (200, 302, 303), r.text[:300]
    pk = str(db("SELECT id FROM platform_bank_accounts")[0][0])
    created = _audit(db, "admin.platform-bank-account.created")
    assert len(created) == 1 and created[0][0] == pk and created[0][3] == admin
    after = created[0][2]
    assert after["bank_name"] == "CIB" and after["iban"] == MASK and created[0][4]

    # an edit records only what changed; a changed account number shows as changed, masked
    await client.post(
        f"/admin/platform-bank-account/edit/{pk}",
        data={
            **_FORM,
            "instructions": "Quote WD reference.",
            "iban": "EG000000000000000000000000001",
        },
    )
    (row,) = _audit(db, "admin.platform-bank-account.updated")
    assert row[1] == {"instructions": "Quote your reference.", "iban": MASK}
    assert row[2] == {"instructions": "Quote WD reference.", "iban": MASK}
    # saved again with nothing changed: no row
    await client.post(
        f"/admin/platform-bank-account/edit/{pk}",
        data={
            **_FORM,
            "instructions": "Quote WD reference.",
            "iban": "EG000000000000000000000000001",
        },
    )
    assert len(_audit(db, "admin.platform-bank-account.updated")) == 1

    r = await client.delete(f"/admin/platform-bank-account/delete?pks={pk}")
    assert r.status_code == 200, r.text[:300]
    (gone,) = _audit(db, "admin.platform-bank-account.deleted")
    assert gone[0] == pk and gone[1]["bank_name"] == "CIB" and gone[1]["iban"] == MASK

    # a role granted from the raw screen is audited too
    member = db("INSERT INTO users (email, full_name) VALUES ('m@a.io','M') RETURNING id")[0][0]
    r = await client.post(
        "/admin/user-role/create",
        data={"user": str(member), "user_id": str(member), "role": "broker"},
    )
    assert r.status_code in (200, 302, 303), r.text[r.text.find("invalid") - 400 :][:900]
    assert _audit(db, "admin.user-role.created")[0][2]["role"] == "broker"


@pytest.mark.asyncio
async def test_a_screen_that_audits_itself_is_not_audited_twice(client, db):
    await _admin_session(client, db)
    from app.tests.test_admin_property_guards_db import _form

    pid = _seed_property(db, slug="audit-once")
    r = await client.post(f"/admin/property/edit/{pid}", data={**_form(db, pid), "title": "New"})
    assert r.status_code in (200, 302, 303), r.text[:300]
    assert _audit(db, "admin.property.updated") == []
    assert db("SELECT count(*) FROM audit_log WHERE entity_id=:p", p=pid)[0][0] >= 1


@pytest.mark.asyncio
async def test_exports_reads_and_sign_ins_are_audited(client, db):
    # a refused sign-in (wrong password), then the real one
    await client.post(
        "/api/v1/auth/register", json={"email": ADMIN_EMAIL, "password": PW, "full_name": "A"}
    )
    r = await client.post("/admin/login", data={"username": ADMIN_EMAIL, "password": "nope-nope"})
    assert r.status_code == 400
    assert [r[2]["email"] for r in _audit(db, "admin.sign_in_refused")] == [ADMIN_EMAIL]
    db(
        "INSERT INTO user_roles (user_id, role) SELECT id, 'admin' FROM users WHERE email=:e",
        e=ADMIN_EMAIL,
    )
    r = await client.post("/admin/login", data={"username": ADMIN_EMAIL, "password": PW})
    assert r.status_code in (200, 302, 303)
    admin = db("SELECT id FROM users WHERE email=:e", e=ADMIN_EMAIL)[0][0]
    assert [r[0] for r in _audit(db, "admin.sign_in")] == [str(admin)]

    # an export: who, which screen, format, how many rows
    r = await client.get("/admin/user/export/csv")
    assert r.status_code == 200
    (export,) = _audit(db, "admin.user.exported")
    assert export[2]["format"] == "csv" and export[2]["rows"] == 1 and export[3] == admin

    # a member's private document opened from the panel
    pid = _seed_property(db, slug="audit-doc")
    key = f"documents/{pid}/{uuid.uuid4().hex}.pdf"
    storage.save(key, b"%PDF-1.4 test", "application/pdf")
    doc = db(
        "INSERT INTO documents (property_id, title, type, file_url) "
        "VALUES (:p, 'Deed', 'legal', :k) RETURNING id",
        p=pid,
        k=key,
    )[0][0]
    r = await client.get(f"/admin/owner-document?doc={doc}")
    assert r.status_code == 200, r.text[:200]
    (read,) = _audit(db, "document.viewed")
    assert read[0] == str(doc) and read[2]["property_id"] == pid and read[3] == admin

    await client.get("/admin/logout")
    assert [r[0] for r in _audit(db, "admin.sign_out")] == [str(admin)]


@pytest.mark.asyncio
async def test_the_audit_log_can_only_grow(client, db):
    db("INSERT INTO audit_log (action, entity_type) VALUES ('x', 'y')")
    # TRUNCATE too (0068), unless the transaction says wiping the trail is meant
    for sql in ("UPDATE audit_log SET action='z'", "DELETE FROM audit_log", "TRUNCATE audit_log"):
        with pytest.raises(DBAPIError, match="append-only"):
            db(sql)
    assert db("SELECT action FROM audit_log") == [("x",)]


@pytest.mark.asyncio
async def test_every_setting_change_is_audited(client, db):
    await _admin_session(client, db)
    db(
        "INSERT INTO platform_settings (key, value) VALUES ('platform_fee_pct', '2.0') "
        "ON CONFLICT (key) DO UPDATE SET value = '2.0'"
    )
    form = {"key": "platform_fee_pct", "value": "2.5", "description": ""}
    r = await client.post("/admin/platform-setting/edit/platform_fee_pct", data=form)
    assert r.status_code in (200, 302, 303), r.text[:300]
    await client.post("/admin/platform-setting/edit/platform_fee_pct", data=form)  # same value
    rows = _audit(db, "settings.changed")
    assert [(r[0], r[1], r[2]) for r in rows] == [
        ("platform_fee_pct", {"value": "2.0"}, {"value": "2.5"})
    ]


@pytest.mark.asyncio
async def test_too_many_refused_sign_ins_turn_an_address_away(client, db):
    await client.post(
        "/api/v1/auth/register", json={"email": ADMIN_EMAIL, "password": PW, "full_name": "A"}
    )
    db(
        "INSERT INTO user_roles (user_id, role) SELECT id, 'admin' FROM users WHERE email=:e",
        e=ADMIN_EMAIL,
    )
    long_email = "x" * 5000
    r = await client.post("/admin/login", data={"username": long_email, "password": "nope"})
    assert r.status_code == 400
    ((_, _, after, _, ip),) = _audit(db, "admin.sign_in_refused")
    assert len(after["email"]) == 254
    for _ in range(19):
        db(
            "INSERT INTO audit_log (action, entity_type, ip) "
            "VALUES ('admin.sign_in_refused', 'user', :ip)",
            ip=ip,
        )
    # even the right password is not checked now, and nothing more is written
    r = await client.post("/admin/login", data={"username": ADMIN_EMAIL, "password": PW})
    assert r.status_code == 400
    assert len(_audit(db, "admin.sign_in_refused")) == 20 and _audit(db, "admin.sign_in") == []


def test_secrets_never_reach_the_audit():
    account = UserBankAccount(
        user_id=uuid.uuid4(), account_holder="M", bank_name="CIB", iban="EG1", account_number="9"
    )
    before = snapshot(account)
    assert before[0]["iban"] == MASK and before[0]["account_number"] == MASK
    assert "EG1" not in str(before[0])
    account.iban = "EG2"
    old, new = changes(before, snapshot(account))
    assert old == {"iban": MASK} and new == {"iban": MASK}

    # government ids and identity documents are masked; a JSON key that looks secret too
    kyc = KycVerification(user_id=uuid.uuid4(), id_number="A123", selfie_url="s3://k/self.jpg")
    shown = snapshot(kyc)[0]
    assert shown["id_number"] == MASK and shown["selfie_url"] == MASK
    w = Withdrawal(
        user_id=uuid.uuid4(),
        amount=1,
        method="bank",
        provider="manual",
        destination={"bank_name": "CIB", "iban": "EG1", "account_number": "9"},
    )
    assert snapshot(w)[0]["destination"] == {
        "bank_name": "CIB",
        "iban": MASK,
        "account_number": MASK,
    }

    # a change past the first 2000 characters of a long text still counts
    a = PlatformBankAccount(bank_name="B", account_holder="H", instructions="x" * 3000)
    first = snapshot(a)
    a.instructions = "x" * 2999 + "y"
    old, new = changes(first, snapshot(a))
    assert list(new) == ["instructions"] and len(new["instructions"]) <= 2001
