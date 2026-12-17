"""Control Center test helpers: a signed-in staff member with roles and two-factor sign-in."""

from __future__ import annotations

import datetime as dt
import uuid

from app.core.security import create_access_token

PW = "Passw0rd!23"


def mfa_on(db, user_id) -> None:
    """Two-factor sign-in marked on (what ``mfa_service.is_enabled`` reads)."""
    db(
        "INSERT INTO user_mfa (user_id, secret_enc, enabled_at) VALUES (:u, :s, now())"
        " ON CONFLICT (user_id) DO UPDATE SET secret_enc = :s, enabled_at = now()",
        u=user_id,
        s=b"test-secret",
    )


async def staff(
    client,
    db,
    email: str,
    *,
    roles=(),
    admin: bool = False,
    mfa: bool = True,
    mfa_session: bool = True,
) -> tuple[dict, uuid.UUID]:
    """Register ``email``, give it staff ``roles`` (and the platform admin role), and return
    (auth headers, user id). ``mfa``: two-factor sign-in on for the account; ``mfa_session``:
    the token is one of a session that passed the second step (the real sign-in path is in
    ``test_cc_access_db``)."""
    r = await client.post(
        "/api/v1/auth/register", json={"email": email, "password": PW, "full_name": "Staff"}
    )
    assert r.status_code == 201, r.text
    uid = db("SELECT id FROM users WHERE email=:e", e=email)[0][0]
    if admin:
        db("INSERT INTO user_roles (user_id, role) VALUES (:u, 'admin')", u=uid)
    for role in roles:
        db("INSERT INTO staff_members (user_id, role_key) VALUES (:u, :r)", u=uid, r=role)
    if mfa:
        mfa_on(db, uid)
    token = r.json()["access_token"]
    if mfa_session:
        token = create_access_token(
            user_id=str(uid), roles=["investor"], active_role=None, mfa_at=dt.datetime.now(dt.UTC)
        )
    return {"Authorization": f"Bearer {token}"}, uid
