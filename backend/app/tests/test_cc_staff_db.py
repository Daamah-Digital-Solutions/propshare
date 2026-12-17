"""S-54: staff roles and rights in the Control Center (P2-6)."""

from __future__ import annotations

import pytest

from app.tests.cc_helpers import staff


def _ae(v: dict) -> dict:
    """An area's access and download right (approval and preview are checked apart)."""
    return {"access": v["access"], "export": v["export"]}


def _audit(db, action: str) -> list:
    return db(
        "SELECT actor_id, entity_type, entity_id, before, after FROM audit_log"
        " WHERE action = :a ORDER BY created_at",
        a=action,
    )


@pytest.mark.asyncio
async def test_who_sees_the_roles_and_who_may_change_them(client, db):
    admin, admin_id = await staff(client, db, "admin@x.com", admin=True)
    aud, _ = await staff(client, db, "aud@x.com", roles=("auditor",))
    fin, _ = await staff(client, db, "fin@x.com", roles=("finance",))

    roles = (await client.get("/api/v1/cc/staff/roles", headers=admin)).json()
    assert [r["key"] for r in roles][:3] == ["platform_admin", "executive", "finance"]
    assert len(roles) == 10  # the eight approved + technology and rights review (0076)
    by_key = {r["key"]: r for r in roles}
    assert by_key["platform_admin"]["locked"] is True and by_key["platform_admin"]["members"] == 1
    assert by_key["finance"]["members"] == 1 and by_key["finance"]["sees"] == ["bank", "personal"]
    assert _ae(by_key["finance"]["areas"]["finance"]) == {"access": "act", "export": True}
    assert _ae(by_key["finance"]["areas"]["reports"]) == {"access": "none", "export": False}

    members = (await client.get("/api/v1/cc/staff/members", headers=admin)).json()
    first = members[0]
    assert first["role_key"] == "platform_admin" and first["from_admin_panel"] is True
    assert first["user_id"] == str(admin_id) and first["grant_id"] is None
    assert {(m["email"], m["role_key"]) for m in members[1:]} == {
        ("aud@x.com", "auditor"),
        ("fin@x.com", "finance"),
    }

    # the auditor sees it all, and changes nothing
    assert (await client.get("/api/v1/cc/staff/roles", headers=aud)).status_code == 200
    r = await client.post(
        "/api/v1/cc/staff/members", headers=aud, json={"email": "fin@x.com", "role_key": "listings"}
    )
    assert r.status_code == 403 and r.json()["error"]["details"] == {
        "area": "staff",
        "needs": "act",
    }
    r = await client.patch(
        "/api/v1/cc/staff/roles/finance", headers=aud, json={"sees": ["personal"]}
    )
    assert r.status_code == 403
    # finance does not open the area at all
    assert (await client.get("/api/v1/cc/staff/members", headers=fin)).status_code == 403


@pytest.mark.asyncio
async def test_a_role_is_given_and_taken_back_with_a_trace(client, db):
    admin, admin_id = await staff(client, db, "admin@x.com", admin=True)
    for email in ("sara@x.com", "gone@x.com"):
        r = await client.post(
            "/api/v1/auth/register",
            json={"email": email, "password": "Passw0rd!23", "full_name": "S"},
        )
        assert r.status_code == 201
    sara = db("SELECT id FROM users WHERE email='sara@x.com'")[0][0]
    db("UPDATE users SET closed_at = now() WHERE email = 'gone@x.com'")

    async def give(email: str, role: str):
        return await client.post(
            "/api/v1/cc/staff/members", headers=admin, json={"email": email, "role_key": role}
        )

    r = await give("  SARA@x.com ", "customer_service")
    assert r.status_code == 201, r.text
    grant_id = r.json()["grant_id"]
    assert db("SELECT role_key, granted_by FROM staff_members WHERE user_id = :u", u=sara) == [
        ("customer_service", admin_id)
    ]
    ((actor, etype, eid, before, after),) = _audit(db, "staff.role_granted")
    assert (actor, etype, eid, before) == (admin_id, "staff_member", grant_id, None)
    assert after == {"user_id": str(sara), "email": "sara@x.com", "role": "customer_service"}

    for email, role, code, status in (
        ("sara@x.com", "customer_service", "CC_ALREADY_GRANTED", 409),
        ("nobody@x.com", "finance", "CC_NOT_FOUND", 404),
        ("gone@x.com", "finance", "CC_ACCOUNT_CLOSED", 409),
        ("sara@x.com", "platform_admin", "CC_ROLE_LOCKED", 409),
        ("sara@x.com", "janitor", "CC_NOT_FOUND", 404),
    ):
        r = await give(email, role)
        assert (r.status_code, r.json()["error"]["code"]) == (status, code), (email, role)
    assert len(_audit(db, "staff.role_granted")) == 1  # a refused grant leaves no trace

    # the same grant, its id written another way: logged under the one id
    r = await client.delete(f"/api/v1/cc/staff/members/{grant_id.replace('-', '')}", headers=admin)
    assert r.status_code == 204
    assert db("SELECT count(*) FROM staff_members WHERE user_id = :u", u=sara)[0][0] == 0
    ((actor, _t, eid, before, after),) = _audit(db, "staff.role_revoked")
    assert (actor, eid, after) == (admin_id, grant_id, None)
    assert before == {"user_id": str(sara), "email": "sara@x.com", "role": "customer_service"}
    for missing in (grant_id, "not-an-id"):
        r = await client.delete(f"/api/v1/cc/staff/members/{missing}", headers=admin)
        assert r.status_code == 404


@pytest.mark.asyncio
async def test_a_roles_rights_change_at_once_and_are_logged(client, db):
    admin, admin_id = await staff(client, db, "admin@x.com", admin=True)
    fin, _ = await staff(client, db, "fin@x.com", roles=("finance",))

    r = await client.patch(
        "/api/v1/cc/staff/roles/finance",
        headers=admin,
        json={
            "areas": {
                "reports": {"access": "view", "export": True},
                "finance": {"access": "act", "export": True},  # as it is: not a change
            },
            "sees": ["personal"],
        },
    )
    assert r.status_code == 200 and r.json() == {"changed": True}
    me = (await client.get("/api/v1/cc/me", headers=fin)).json()  # the next request
    assert _ae(me["areas"]["reports"]) == {"access": "view", "export": True}
    assert me["sees"] == ["personal"]
    ((actor, etype, eid, before, after),) = _audit(db, "staff.role_rights_changed")
    assert (actor, etype, eid) == (admin_id, "staff_role", "finance")
    closed = {"approve": False, "preview": False}  # not asked for: as they were
    assert before == {
        "reports": {"access": "none", "export": False, **closed},
        "sees": ["bank", "personal"],
    }
    assert after == {"reports": {"access": "view", "export": True, **closed}, "sees": ["personal"]}

    # the same again: nothing changes, nothing is logged
    r = await client.patch(
        "/api/v1/cc/staff/roles/finance", headers=admin, json={"sees": ["personal", "personal"]}
    )
    assert r.json() == {"changed": False}
    assert len(_audit(db, "staff.role_rights_changed")) == 1

    async def refused(key: str, body: dict) -> tuple[int, str]:
        r = await client.patch(f"/api/v1/cc/staff/roles/{key}", headers=admin, json=body)
        return r.status_code, r.json()["error"]["code"]

    assert await refused("platform_admin", {"sees": []}) == (409, "CC_ROLE_LOCKED")
    assert await refused("finance", {"areas": {"moon": {"access": "view"}}}) == (
        422,
        "CC_BAD_RIGHTS",
    )
    assert (await refused("finance", {"areas": {"audit": {"access": "all"}}}))[1] == "CC_BAD_RIGHTS"
    assert await refused("finance", {"areas": {"audit": {"access": "none", "export": True}}}) == (
        422,
        "CC_BAD_RIGHTS",
    )
    assert await refused("finance", {"sees": ["thoughts"]}) == (422, "CC_BAD_RIGHTS")
    assert await refused("janitor", {"sees": []}) == (404, "CC_NOT_FOUND")
    assert len(_audit(db, "staff.role_rights_changed")) == 1


@pytest.mark.asyncio
async def test_no_role_but_the_platform_admin_can_change_roles(client, db):
    """Giving and changing roles is the platform admin's alone: no other role can be given act
    on Roles and rights, so none can widen its own rights or hand itself another role."""
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    r = await client.patch(
        "/api/v1/cc/staff/roles/auditor",
        headers=admin,
        json={"areas": {"staff": {"access": "act", "export": False}}},
    )
    assert (r.status_code, r.json()["error"]["code"]) == (422, "CC_BAD_RIGHTS")
    with pytest.raises(Exception, match="staff_role_areas_staff_act"):
        db(
            "UPDATE staff_role_areas SET access = 'act'"
            " WHERE role_key = 'auditor' AND area = 'staff'"
        )
    # viewing it stays possible
    r = await client.patch(
        "/api/v1/cc/staff/roles/finance",
        headers=admin,
        json={"areas": {"staff": {"access": "view", "export": False}}},
    )
    assert r.json() == {"changed": True}
