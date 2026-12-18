"""Control Center DF-18 / P2-1, P2-2: the eight staff roles and their rights live in the
database; the Control Center opens only to staff with an open account and two-factor sign-in;
rights are the most any role gives; personal, bank and document data are masked unless a role
sees them."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy.exc import IntegrityError

from app.services.control.access import AREAS, BANK, DOCUMENTS, PERSONAL, Staff
from app.tests.cc_helpers import PW, staff


def _ae(v: dict) -> dict:
    """An area's access and download right (approval and preview are checked apart)."""
    return {"access": v["access"], "export": v["export"]}


@pytest.fixture
def cc_keys(monkeypatch, tmp_path):
    """A temporary platform key file: 2FA secrets are encrypted with it."""
    import base64
    import os

    from app.core import crypto
    from app.core.config import get_settings

    path = tmp_path / "platform.keys"
    path.write_text(f"k1:{base64.b64encode(os.urandom(32)).decode()}", encoding="utf-8")
    s = get_settings()
    monkeypatch.setattr(s, "assistant_encryption_keys_file", str(path), raising=False)
    monkeypatch.setattr(s, "assistant_encryption_active_key", "k1", raising=False)
    crypto.reset_cache()
    yield path
    crypto.reset_cache()


def _matrix(db) -> dict:
    return {
        (role, area): (access, export)
        for role, area, access, export in db(
            "SELECT role_key, area, access, can_export FROM staff_role_areas"
        )
    }


def test_the_eight_approved_roles_are_seeded_with_their_rights(db, client):
    roles = db(
        "SELECT key, sees_personal, sees_bank, sees_documents, locked FROM staff_roles"
        " ORDER BY sort"
    )
    assert [r[0] for r in roles] == [
        "platform_admin",
        "executive",
        "finance",
        "compliance",
        "after_sales",
        "customer_service",
        "listings",
        "auditor",
        "technology",
        "rights_review",
    ]
    sees = {r[0]: r[1:4] for r in roles}
    assert sees["executive"] == (False, False, False)  # identity and bank masked
    assert sees["finance"] == (True, True, False)  # the full bank details
    assert sees["customer_service"] == (True, False, False)  # bank and documents masked
    assert sees["compliance"] == (True, False, True)  # documents
    assert [r[0] for r in roles if r[4]] == ["platform_admin"]

    m = _matrix(db)
    assert len(m) == 10 * len(AREAS)
    assert all(m[("platform_admin", a)] == ("act", True) for a in AREAS)
    assert all(
        m[("auditor", a)] == ("view", True) for a in AREAS
    )  # reads everything, acts on nothing
    assert m[("executive", "overview")] == ("view", True)
    assert m[("executive", "parties")] == ("none", False)
    assert m[("finance", "finance")] == ("act", True)
    assert m[("finance", "reports")] == ("none", False)  # its own reports are in its area
    assert m[("customer_service", "support")] == ("act", True)
    assert m[("customer_service", "finance")] == ("none", False)
    assert m[("listings", "properties")] == ("act", True)
    # only the platform admin manages roles
    assert {r for (r, a), (x, _e) in m.items() if a == "staff" and x == "act"} == {"platform_admin"}


def test_the_database_keeps_the_matrix_sound(db, client):
    uid = uuid.uuid4()
    db("INSERT INTO users (id, email, full_name) VALUES (:i, 'x@y.com', 'X')", i=uid)
    # the platform admin comes from the platform admin role, never from this table
    with pytest.raises(IntegrityError):
        db("INSERT INTO staff_members (user_id, role_key) VALUES (:u, 'platform_admin')", u=uid)
    db("INSERT INTO staff_members (user_id, role_key) VALUES (:u, 'finance')", u=uid)
    with pytest.raises(IntegrityError):
        db("INSERT INTO staff_members (user_id, role_key) VALUES (:u, 'finance')", u=uid)
    with pytest.raises(IntegrityError):
        db("INSERT INTO staff_members (user_id, role_key) VALUES (:u, 'nobody')", u=uid)
    with pytest.raises(IntegrityError):
        db("UPDATE staff_role_areas SET access = 'edit' WHERE role_key = 'finance'")
    with pytest.raises(IntegrityError):  # an area the Control Center does not have
        db("INSERT INTO staff_role_areas (role_key, area, access) VALUES ('finance', 'x', 'view')")
    with pytest.raises(IntegrityError):  # a role with people in it is not deleted by accident
        db("DELETE FROM staff_roles WHERE key = 'finance'")
    with pytest.raises(IntegrityError):  # nothing to download from an area it cannot see
        db(
            "UPDATE staff_role_areas SET access = 'none', can_export = true"
            " WHERE role_key = 'finance' AND area = 'finance'"
        )


@pytest.fixture
def mfa_required(monkeypatch):
    """CC_REQUIRE_MFA on: the Control Center asks for a two-factor session too."""
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "cc_require_mfa", True)


@pytest.mark.asyncio
async def test_staff_open_it_with_their_password_by_default(client, db):
    """Owner 2026-12-19: CC_REQUIRE_MFA is off by default, so a staff member or a platform
    admin with no two-factor sign-in opens the center; a member with no staff role still does
    not, nor a closed account."""
    member, _ = await staff(client, db, "member@x.com", mfa=False, mfa_session=False)
    r = await client.get("/api/v1/cc/me", headers=member)
    assert r.status_code == 403 and r.json()["error"]["code"] == "CC_FORBIDDEN"

    fin, _ = await staff(client, db, "fin@x.com", roles=("finance",), mfa=False, mfa_session=False)
    me = (await client.get("/api/v1/cc/me", headers=fin)).json()
    assert [r["key"] for r in me["roles"]] == ["finance"] and me["two_factor"] is False

    admin, admin_id = await staff(client, db, "admin@x.com", admin=True, mfa_session=False)
    me = (await client.get("/api/v1/cc/me", headers=admin)).json()
    assert [r["key"] for r in me["roles"]] == ["platform_admin"] and me["two_factor"] is True

    # the site sends staff to the center after sign-in and does not ask them for a country
    a = (await client.get("/api/v1/auth/me", headers=admin)).json()
    assert a["staff"] is True and a["residence_prompt"] is False
    m = (await client.get("/api/v1/auth/me", headers=member)).json()
    assert m["staff"] is False and m["residence_prompt"] is True

    db("UPDATE users SET closed_at = now() WHERE id = :i", i=admin_id)
    r = await client.get("/api/v1/cc/me", headers=admin)
    assert r.status_code == 403 and r.json()["error"]["code"] == "ACCOUNT_CLOSED"


@pytest.mark.asyncio
async def test_who_may_open_the_control_center(client, db, mfa_required):
    assert (await client.get("/api/v1/cc/me")).status_code == 401

    member, _ = await staff(client, db, "member@x.com")
    r = await client.get("/api/v1/cc/me", headers=member)
    assert r.status_code == 403 and r.json()["error"]["code"] == "CC_FORBIDDEN"

    no_mfa, _ = await staff(client, db, "nomfa@x.com", roles=("finance",), mfa=False)
    r = await client.get("/api/v1/cc/me", headers=no_mfa)
    assert r.status_code == 403 and r.json()["error"]["code"] == "CC_MFA_REQUIRED"

    closed, closed_id = await staff(client, db, "closed@x.com", roles=("finance",))
    db("UPDATE users SET closed_at = now() WHERE id = :i", i=closed_id)
    r = await client.get("/api/v1/cc/me", headers=closed)
    assert r.status_code == 403 and r.json()["error"]["code"] == "ACCOUNT_CLOSED"

    # 2FA on for the account, but this session never passed the second step
    no_step, _ = await staff(client, db, "nostep@x.com", roles=("finance",), mfa_session=False)
    r = await client.get("/api/v1/cc/me", headers=no_step)
    assert r.status_code == 403 and r.json()["error"]["code"] == "CC_MFA_SESSION"

    admin, admin_id = await staff(client, db, "admin@x.com", admin=True)
    me = (await client.get("/api/v1/cc/me", headers=admin)).json()
    assert [r["key"] for r in me["roles"]] == ["platform_admin"]
    assert all(_ae(v) == {"access": "act", "export": True} for v in me["areas"].values())
    assert all(v["approve"] and v["preview"] and v["limit"] is None for v in me["areas"].values())
    assert me["sees"] == [BANK, DOCUMENTS, PERSONAL]
    # its rights are fixed in code: an edited row cannot lock the admins out
    db(
        "UPDATE staff_role_areas SET access = 'none', can_export = false"
        " WHERE role_key = 'platform_admin'"
    )
    db("UPDATE staff_roles SET sees_bank = false WHERE key = 'platform_admin'")
    me = (await client.get("/api/v1/cc/me", headers=admin)).json()
    assert all(_ae(v) == {"access": "act", "export": True} for v in me["areas"].values())
    assert me["sees"] == [BANK, DOCUMENTS, PERSONAL]
    # two-factor sign-in turned off: the next request is refused, the token notwithstanding
    db("DELETE FROM user_mfa WHERE user_id = :u", u=admin_id)
    r = await client.get("/api/v1/cc/me", headers=admin)
    assert r.json()["error"]["code"] == "CC_MFA_REQUIRED"
    # a closed platform admin is refused too
    from app.tests.cc_helpers import mfa_on

    mfa_on(db, admin_id)
    db("UPDATE users SET closed_at = now() WHERE id = :i", i=admin_id)
    r = await client.get("/api/v1/cc/me", headers=admin)
    assert r.json()["error"]["code"] == "ACCOUNT_CLOSED"


@pytest.mark.asyncio
async def test_rights_are_the_most_any_role_gives_and_read_fresh(client, db):
    h, uid = await staff(client, db, "two@x.com", roles=("customer_service", "finance"))
    me = (await client.get("/api/v1/cc/me", headers=h)).json()
    assert [r["key"] for r in me["roles"]] == ["customer_service", "finance"]
    areas = me["areas"]
    assert _ae(areas["support"]) == {"access": "act", "export": True}
    assert _ae(areas["finance"]) == {"access": "act", "export": True}
    assert _ae(areas["parties"]) == {"access": "view", "export": False}
    assert _ae(areas["audit"]) == {"access": "none", "export": False}
    assert me["sees"] == [BANK, PERSONAL]

    # a role taken away counts from the next request (nothing cached in the token)
    db("DELETE FROM staff_members WHERE user_id = :u AND role_key = 'finance'", u=uid)
    me = (await client.get("/api/v1/cc/me", headers=h)).json()
    assert me["areas"]["finance"]["access"] == "none" and me["sees"] == [PERSONAL]
    # a changed matrix too
    db(
        "UPDATE staff_role_areas SET access = 'view', can_export = false"
        " WHERE role_key = 'customer_service' AND area = 'support'"
    )
    me = (await client.get("/api/v1/cc/me", headers=h)).json()
    assert _ae(me["areas"]["support"]) == {"access": "view", "export": False}


def test_values_are_masked_unless_a_role_sees_their_kind():
    s = Staff(
        user_id=uuid.uuid4(),
        email="s@x.com",
        roles=("customer_service",),
        areas={"parties": "view", "support": "act"},
        exports=frozenset({"support", "finance"}),
        sees=frozenset({PERSONAL}),
    )
    assert s.show("EG380019000500000000263180002", BANK) == "••••0002"
    assert s.show("EG38 0019 0005 0000 0000 2631 8000 2", BANK) == "••••0002"
    assert s.show("A1234567", DOCUMENTS) == "••••4567"
    # a short value never shows more than half of itself
    assert s.show("123456", BANK) == "••••456" and s.show("12", BANK) == "••••2"
    assert s.show("1", BANK) == "••••"
    assert s.show("sara@gmail.com", PERSONAL, "email") == "sara@gmail.com"
    assert s.show(None, BANK) is None and s.show("plain", None) == "plain"
    assert s.can_view("parties") and not s.can_act("parties") and s.can_act("support")
    assert not s.can_export("finance")  # a download right on an area it cannot see is none
    exec_ = Staff(uuid.uuid4(), "e@x.com", ("executive",), {"overview": "view"})
    assert exec_.show("sara@gmail.com", PERSONAL, "email") == "s•••@gmail.com"
    assert exec_.show("Sara Ali", PERSONAL) == "S••• A•••"
    assert exec_.show("+201001234567", PERSONAL, "phone") == "•••567"
    with pytest.raises(Exception) as err:
        exec_.require("finance")
    assert getattr(err.value, "code", "") == "CC_FORBIDDEN"


def test_the_areas_in_code_and_in_the_migration_are_the_same():
    from app.tests.conftest import _migration

    # 0066 made the areas; 0076 added the records' three (costs, tech, rights)
    assert _migration("0066").AREAS + _migration("0076").NEW_AREAS == AREAS
    assert _migration("0076").AREAS == AREAS


@pytest.mark.asyncio
async def test_only_a_session_that_passed_the_second_step_opens_it(
    client, db, cc_keys, monkeypatch, mfa_required
):
    """The real sign-in path: a session opened before two-factor sign-in was turned on keeps
    refreshing but never opens the Control Center; one signed in with the code does, and keeps
    doing so after a refresh."""
    from app.core import totp
    from app.tests.test_two_factor_db import Clock, _enable, _password_login

    clock = Clock(monkeypatch)
    r = await client.post(
        "/api/v1/auth/register", json={"email": "fin@x.com", "password": PW, "full_name": "F"}
    )
    tok = r.json()["access_token"]
    uid = db("SELECT id FROM users WHERE email='fin@x.com'")[0][0]
    db("INSERT INTO staff_members (user_id, role_key) VALUES (:u, 'finance')", u=uid)
    old_cookie = dict(client.cookies)  # the session from before 2FA
    secret, _codes = await _enable(client, tok, clock)

    # the old session refreshes, and is still refused
    client.cookies.clear()
    client.cookies.update(old_cookie)
    refreshed = await client.post("/api/v1/auth/refresh")
    assert refreshed.status_code == 200, refreshed.text
    r = await client.get("/api/v1/cc/me", headers=_bearer(refreshed.json()["access_token"]))
    assert r.json()["error"]["code"] == "CC_MFA_SESSION"

    # signing in with the code opens it
    first = (await _password_login(client, "fin@x.com")).json()
    clock.tick()
    r = await client.post(
        "/api/v1/auth/login/mfa",
        json={"mfa_token": first["mfa_token"], "code": totp.code_at(secret, clock.t)},
    )
    assert r.status_code == 200, r.text
    me = await client.get("/api/v1/cc/me", headers=_bearer(r.json()["access_token"]))
    assert me.status_code == 200 and me.json()["areas"]["finance"]["access"] == "act"
    # and a refresh of that session keeps it open
    again = await client.post("/api/v1/auth/refresh")
    assert again.status_code == 200
    me = await client.get("/api/v1/cc/me", headers=_bearer(again.json()["access_token"]))
    assert me.status_code == 200
    assert (
        db("SELECT count(*) FROM refresh_tokens WHERE user_id = :u AND mfa_at IS NOT NULL", u=uid)[
            0
        ][0]
        == 2
    )

    # two-factor sign-in reset by support and turned on again: the old session, though it
    # passed the code before, keeps refreshing but no longer opens it
    db("DELETE FROM user_mfa WHERE user_id = :u", u=uid)
    clock.tick()
    await _enable(client, again.json()["access_token"], clock)
    old = await client.post("/api/v1/auth/refresh")
    assert old.status_code == 200
    r = await client.get("/api/v1/cc/me", headers=_bearer(old.json()["access_token"]))
    assert r.json()["error"]["code"] == "CC_MFA_SESSION"


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}
