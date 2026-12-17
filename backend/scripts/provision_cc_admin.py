"""Create a Control Center admin with a password the operator types (run on the server).

The password is read from the terminal (never from the command line, a file or the
environment), so it is not kept in the shell history or seen by anyone else; only its hash is
stored. The account is a platform admin: every area of the Control Center, view and act.
It is marked as test data, so it does not count among the platform's users and investors.

If the email already belongs to a platform admin, nothing is changed unless ``--reset`` is
given, which sets a new password and ends that account's open sessions.

Usage:
    python scripts/provision_cc_admin.py <email> ["Full Name"] [--reset]
"""

from __future__ import annotations

import asyncio
import getpass
import sys

from app.core.audit import write_audit
from app.core.db import session_scope
from app.core.security import hash_password
from app.models import UserRole
from app.models.base import AppRole
from app.models.identity import User
from app.services import auth_service

MIN_LENGTH = 12


def _ask_password() -> str | None:
    first = getpass.getpass(f"Password for the account ({MIN_LENGTH}+ characters): ")
    if len(first) < MIN_LENGTH:
        print(f"FAIL: the password must be at least {MIN_LENGTH} characters.")
        return None
    if first != getpass.getpass("The same password again: "):
        print("FAIL: the two passwords are not the same.")
        return None
    return first


async def _run(email: str, full_name: str | None, reset: bool) -> int:
    email = email.strip().lower()
    async with session_scope() as session:
        user = await auth_service.get_user_by_email(session, email)
        if user is not None and await auth_service.has_role(session, user.id, "admin"):
            if not reset:
                print(
                    f"OK: {email} is already a platform admin; nothing changed (--reset to "
                    "set a new password)."
                )
                return 0
        password = _ask_password()
        if password is None:
            return 1
        created = user is None
        if user is None:
            user = User(
                email=email,
                password_hash=hash_password(password),
                full_name=full_name,
                active_role=AppRole.admin,
                email_verified=True,  # created by the operator, who knows the address
                signup_source="staff",
                is_test=True,  # not a customer: kept out of the platform's counts
            )
            session.add(user)
            await session.flush()
            await auth_service._provision_new_user(session, user)
            session.add(UserRole(user_id=user.id, role=AppRole.investor))
        else:
            user.password_hash = hash_password(password)
            await auth_service.revoke_all_refresh(session, user_id=user.id)
        if not await auth_service.has_role(session, user.id, "admin"):
            session.add(UserRole(user_id=user.id, role=AppRole.admin))
        user.active_role = AppRole.admin
        user.must_change_password = False
        await session.flush()
        await write_audit(
            session,
            action="auth.cc_admin_provisioned",
            entity_type="user",
            entity_id=str(user.id),
            after={"email": email, "created": created, "reset": not created},
        )
    print(f"OK: {email} can sign in to the Control Center ({'created' if created else 'updated'}).")
    return 0


def main() -> int:
    args = [a for a in sys.argv[1:] if a != "--reset"]
    if len(args) not in (1, 2):
        print('usage: python scripts/provision_cc_admin.py <email> ["Full Name"] [--reset]')
        return 2
    if not sys.stdin.isatty():
        print("FAIL: run this in a terminal (ssh -t), so the password can be typed.")
        return 2
    return asyncio.run(_run(args[0], args[1] if len(args) == 2 else None, "--reset" in sys.argv))


if __name__ == "__main__":
    sys.exit(main())
