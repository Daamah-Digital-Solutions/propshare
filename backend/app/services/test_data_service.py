"""Control Center DF-02 — test data, marked once at its source.

An account (``users.is_test``) or a listing (``properties.is_test``) is marked by staff; every
record that belongs to one is test data with it. Reports leave test data out through
``real_user`` / ``real_property`` (or both, for a row with a member and a property), so the
mark is set in one place and never copied.

Which accounts are test accounts is decided by the owner (client answer Q-12: no list is sent,
the team proposes from the data). ``user_candidates`` proposes, with its reasons; nothing is
marked without a person doing it.
"""

from __future__ import annotations

import re
import uuid
from typing import Any

from sqlalchemy import exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import ColumnElement

from app.core.audit import write_audit
from app.core.errors import AppError
from app.models import OwnershipLedger, Property
from app.models.identity import User

# an email that looks like a test account: a word in its name, or a throw-away / reserved domain
_TEST_WORD = re.compile(
    r"(?:^|[._+\-0-9])(?:test|tests|testing|demo|qa|dummy|fake|sandbox)(?:$|[._+\-0-9])"
)
_TEST_DOMAINS = {
    "example.com",
    "example.org",
    "example.net",
    "test.com",
    "mailinator.com",
    "yopmail.com",
    "guerrillamail.com",
    "10minutemail.com",
    "tempmail.com",
    "sharklasers.com",
}
_TEST_TLDS = (".test", ".example", ".invalid", ".localhost", ".local")


def real_user(user_id_column: Any) -> ColumnElement[bool]:
    """True for a row whose member is not a test account (a missing member counts as real)."""
    return ~exists().where(User.id == user_id_column, User.is_test.is_(True))


def real_property(property_id_column: Any) -> ColumnElement[bool]:
    """True for a row whose property is not a test listing (a missing property counts as real)."""
    return ~exists().where(Property.id == property_id_column, Property.is_test.is_(True))


def email_reasons(email: str, *, shares_inbox: bool = False) -> list[str]:
    """Why an email looks like a test account's (empty: it does not). ``shares_inbox``: another
    account has the same address without its ``+`` part."""
    email = (email or "").strip().lower()
    local, _, domain = email.partition("@")
    reasons: list[str] = []
    if _TEST_WORD.search(local):
        reasons.append("test word in the email")
    if domain in _TEST_DOMAINS or domain.endswith(_TEST_TLDS):
        reasons.append(f"test email domain ({domain})")
    if shares_inbox:
        reasons.append("a second account on the same inbox (plus-addressed)")
    return reasons


def _inbox(email: str) -> str:
    local, _, domain = (email or "").strip().lower().partition("@")
    return f"{local.split('+', 1)[0]}@{domain}"


async def user_candidates(session: AsyncSession) -> list[dict[str, Any]]:
    """Accounts not marked yet that look like test accounts, each with its reasons: the email,
    or every unit it ever held was on a test listing."""
    users = (
        await session.execute(
            select(User.id, User.email, User.full_name, User.created_at, User.is_test).order_by(
                User.created_at
            )
        )
    ).all()
    inboxes: dict[str, int] = {}
    for row in users:
        inboxes[_inbox(row.email)] = inboxes.get(_inbox(row.email), 0) + 1
    only_test = await _only_test_holders(session)
    out = []
    for uid, email, name, created, is_test in users:
        if is_test:
            continue
        shared = "+" in (email or "") and inboxes[_inbox(email)] > 1
        reasons = email_reasons(email, shares_inbox=shared)
        if uid in only_test:
            reasons.append("every unit it ever held is on a test listing")
        if reasons:
            out.append(
                {
                    "user_id": uid,
                    "email": email,
                    "name": name,
                    "created_at": created,
                    "reasons": reasons,
                }
            )
    return out


async def _only_test_holders(session: AsyncSession) -> set[uuid.UUID]:
    """Members whose every unit received, from any source (purchase, resale, gift, plan,
    family), was on a test listing."""
    return set(
        (
            await session.execute(
                select(OwnershipLedger.user_id)
                .join(Property, Property.id == OwnershipLedger.property_id)
                .where(OwnershipLedger.units > 0)
                .group_by(OwnershipLedger.user_id)
                .having(func.bool_and(Property.is_test))
            )
        ).scalars()
    )


async def property_candidates(session: AsyncSession) -> list[dict[str, Any]]:
    """Listings not marked yet that look like demos (a ``demo-`` web address, or test / demo in
    the title), with how many real members hold units on them: those listings take money, so
    a person decides."""
    holders = (
        select(func.count(func.distinct(OwnershipLedger.user_id)))
        .join(User, User.id == OwnershipLedger.user_id)
        .where(OwnershipLedger.property_id == Property.id, User.is_test.is_(False))
        .where(OwnershipLedger.units > 0)
        .scalar_subquery()
    )
    rows = (
        await session.execute(
            select(Property.id, Property.title, Property.slug, holders)
            .where(Property.is_test.is_(False))
            .where(Property.slug.like("demo-%") | Property.title.op("~*")(r"\m(test|demo|dummy)\M"))
            .order_by(Property.title)
        )
    ).all()
    out = []
    for pid, title, slug, members in rows:
        reasons = []
        if (slug or "").startswith("demo-"):
            reasons.append("demo web address")
        if title and re.search(r"\b(test|demo|dummy)\b", title, re.IGNORECASE):
            reasons.append("test word in the title")
        out.append(
            {"id": pid, "title": title, "slug": slug, "reasons": reasons, "members": int(members)}
        )
    return out


async def _set(
    session: AsyncSession,
    *,
    model: type,
    entity_type: str,
    entity_id: uuid.UUID,
    value: bool,
    actor_id: uuid.UUID | None,
    ip: str | None = None,
) -> bool:
    row = await session.get(model, entity_id)
    if row is None:
        raise AppError("NOT_FOUND", f"{entity_type.capitalize()} not found.", status_code=404)
    if bool(row.is_test) == value:
        return False
    if (
        model is Property
        and not value
        and isinstance(row.content, dict)
        and row.content.get("sample") is True
    ):
        raise AppError(
            "SAMPLE_LISTING",
            "A sample listing is always test data: turn the sample off in the Listing Editor "
            "first.",
            status_code=409,
        )
    row.is_test = value
    await write_audit(
        session,
        action="data.test_flag_changed",
        entity_type=entity_type,
        entity_id=str(entity_id),
        actor_id=actor_id,
        before={"is_test": not value},
        after={"is_test": value},
        ip=ip,
    )
    await session.flush()
    return True


async def set_user_test(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    value: bool,
    actor_id: uuid.UUID | None,
    ip: str | None = None,
) -> bool:
    """Mark (or unmark) an account as test data. Returns whether anything changed. Audited."""
    return await _set(
        session,
        model=User,
        entity_type="user",
        entity_id=user_id,
        value=value,
        actor_id=actor_id,
        ip=ip,
    )


async def set_property_test(
    session: AsyncSession,
    *,
    property_id: uuid.UUID,
    value: bool,
    actor_id: uuid.UUID | None,
    ip: str | None = None,
) -> bool:
    """Mark (or unmark) a listing as test data. A sample listing cannot be unmarked. Audited."""
    return await _set(
        session,
        model=Property,
        entity_type="property",
        entity_id=property_id,
        value=value,
        actor_id=actor_id,
        ip=ip,
    )
