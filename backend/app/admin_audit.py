"""Control Center DF-21 — every change, export and private-document read in the admin panel
leaves an audit row.

* ``AuditedViews`` sits under both admin base views (``AdminOnlyModelView`` and the assistant's
  ``_AdminOnly``), so every SQLAdmin screen is covered without each screen remembering to:
  a create, an edit that changes something, a delete and an export each write
  ``admin.<screen>.created|updated|deleted|exported`` with who, from where, and the values
  (secrets and account numbers masked). A screen that writes its own, richer audit rows sets
  ``audits_itself = True``.
* ``audit_read`` is called by the pages that open a member's private document (role
  applications, owner documents, estate and beneficiary papers, lead documents, sukuk PDFs).
* ``audit_sign_in`` records admin-panel sign-ins (and refused ones) and sign-outs.

The rows go through ``write_audit`` in their own short transaction, after the change itself
committed (SQLAdmin commits its own session first), so a failed audit never undoes a change and
a change that failed is never audited. ``audit_log`` itself refuses UPDATE and DELETE (0064).
"""

from __future__ import annotations

import datetime as dt
import decimal
import enum
import json
import logging
import re
import uuid
from typing import Any

import sqlalchemy as sa
from sqladmin.helpers import get_object_identifier
from starlette.requests import Request

from app.core.audit import write_audit
from app.core.db import session_scope
from app.models.compliance import AuditLog

logger = logging.getLogger(__name__)

# a column (or a key inside a JSON column) whose name matches is never copied into the audit,
# only whether it changed: credentials, bank and card numbers, government ids, identity
# documents and where they are stored, raw provider payloads
_SECRET = re.compile(
    r"password|secret|token(?!s)|(?:^|_)(?:hash|otp|mfa|raw)(?:_|$)|totp|private|api_key|"
    r"iban|account_number|card_number|id_number|document_url|selfie|applicant_id|file_key|"
    r"file_url|payload|visitor_key|address",
    re.IGNORECASE,
)
MASK = "***"
MAX_TEXT = 2000


def _actor(request: Request) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(request.session.get("admin_id")))
    except (ValueError, TypeError, AssertionError):
        return None


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _plain(value: Any) -> Any:
    """A JSON-safe copy of a column value."""
    if value is None or isinstance(value, bool | int | float):
        return value
    if isinstance(value, enum.Enum):
        return value.value
    if isinstance(value, decimal.Decimal | uuid.UUID | dt.date | dt.datetime | dt.time):
        return str(value)
    if isinstance(value, dict):
        return {
            k: MASK if _SECRET.search(str(k)) and v is not None else _plain(v)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_plain(v) for v in value]
    text = str(value)
    return text if len(text) <= MAX_TEXT else text[:MAX_TEXT] + "…"


def _fingerprint(value: Any) -> int:
    return hash(json.dumps(value, default=str, sort_keys=True))


def columns_of(obj: Any, hidden: tuple[str, ...] = ()) -> dict[str, Any]:
    """Every column of a row, secrets masked."""
    return snapshot(obj, hidden)[0]


def snapshot(obj: Any, hidden: tuple[str, ...] = ()) -> tuple[dict[str, Any], dict[str, int]]:
    """(every column as the audit shows it, an in-memory fingerprint of each FULL value).

    Shown: secrets (and the view's ``hidden`` columns) masked, JSON keys that look secret
    masked, long text cut. The fingerprints compare the whole values, so a change past the cut
    or inside a masked value still counts; they are never written anywhere."""
    shown: dict[str, Any] = {}
    full: dict[str, int] = {}
    for attr in sa.inspect(type(obj)).column_attrs:
        value = getattr(obj, attr.key, None)
        if value is not None and (attr.key in hidden or _SECRET.search(attr.key)):
            shown[attr.key] = MASK
        else:
            shown[attr.key] = _plain(value)
        full[attr.key] = _fingerprint(value)
    return shown, full


def changes(before: tuple[dict, dict], after: tuple[dict, dict]) -> tuple[dict, dict]:
    """Only what changed (by full value); a masked one reads ``***`` on both sides."""
    (old, old_secret), (new, new_secret) = before, after
    keys = [k for k in new if old.get(k) != new.get(k) or old_secret.get(k) != new_secret.get(k)]
    return {k: old.get(k) for k in keys}, {k: new.get(k) for k in keys}


async def _write(
    request: Request,
    *,
    action: str,
    entity_type: str,
    entity_id: str | None,
    before: dict | None = None,
    after: dict | None = None,
) -> None:
    try:
        async with session_scope() as session:
            await write_audit(
                session,
                action=action,
                entity_type=entity_type,
                entity_id=entity_id,
                actor_id=_actor(request),
                before=before,
                after=after,
                ip=_ip(request),
            )
    except Exception:  # never turn a saved change into an error page
        logger.exception("admin audit row not written: %s %s", action, entity_id)


async def audit_read(
    request: Request, *, kind: str, entity_id: Any, detail: dict[str, Any] | None = None
) -> None:
    """A member's private document opened from the admin panel."""
    await _write(
        request,
        action="document.viewed",
        entity_type=kind,
        entity_id=str(entity_id) if entity_id is not None else None,
        after={**(detail or {}), "path": request.url.path},
    )


# refused admin sign-ins allowed from one address before it is turned away unchecked
SIGN_IN_TRIES = 20
SIGN_IN_WINDOW = dt.timedelta(minutes=10)


async def sign_in_blocked(request: Request) -> bool:
    """Too many refused admin sign-ins from this address lately (counted from the audit log,
    so every app process sees the same count). A blocked try writes no row: the log stays
    bounded."""
    ip = _ip(request)
    if not ip:
        return False
    async with session_scope() as session:
        tries = await session.scalar(
            sa.select(sa.func.count())
            .select_from(AuditLog)
            .where(
                AuditLog.action == "admin.sign_in_refused",
                AuditLog.ip == ip,
                AuditLog.created_at > sa.func.now() - SIGN_IN_WINDOW,
            )
        )
    return (tries or 0) >= SIGN_IN_TRIES


async def audit_sign_in(
    request: Request, *, ok: bool, user_id: Any, email: str, second_factor: bool = False
) -> None:
    await _write(
        request,
        action="admin.sign_in" if ok else "admin.sign_in_refused",
        entity_type="user",
        entity_id=str(user_id) if user_id else None,
        after={"email": email[:254], **({"second_factor_pending": True} if second_factor else {})},
    )


async def audit_second_factor(request: Request, *, ok: bool) -> None:
    await _write(
        request,
        action="admin.second_factor" if ok else "admin.second_factor_refused",
        entity_type="user",
        entity_id=str(request.session.get("admin_id") or "") or None,
    )


async def audit_sign_out(request: Request) -> None:
    await _write(
        request,
        action="admin.sign_out",
        entity_type="user",
        entity_id=str(request.session.get("admin_id") or "") or None,
    )


class AuditedViews:
    """Mixed in before ``sqladmin.ModelView``: audits create / edit / delete / export."""

    audits_itself = False  # the screen writes its own audit rows for create / edit / delete
    audit_hidden: tuple[str, ...] = ()  # columns never copied into the audit, only their change

    async def _current(self, pk: str) -> tuple[dict, dict] | None:
        async with session_scope() as session:
            obj = (await session.execute(self._stmt_by_identifier(pk))).scalars().first()
            return None if obj is None else snapshot(obj, self.audit_hidden)

    async def insert_model(self, request: Request, data: dict) -> Any:
        obj = await super().insert_model(request, data)
        if not self.audits_itself and obj is not None:
            pk = str(get_object_identifier(obj))
            now = await self._current(pk)
            await _write(
                request,
                action=f"admin.{self.identity}.created",
                entity_type=self.identity,
                entity_id=pk,
                after=now[0] if now else None,
            )
        return obj

    async def update_model(self, request: Request, pk: str, data: dict) -> Any:
        before = None if self.audits_itself else await self._current(str(pk))
        obj = await super().update_model(request, pk, data)
        if before is not None:
            after = await self._current(str(pk)) or ({}, {})
            old, new = changes(before, after)
            if new:
                await _write(
                    request,
                    action=f"admin.{self.identity}.updated",
                    entity_type=self.identity,
                    entity_id=str(pk),
                    before=old,
                    after=new,
                )
        return obj

    async def delete_model(self, request: Request, pk: Any) -> None:
        before = None if self.audits_itself else await self._current(str(pk))
        await super().delete_model(request, pk)
        if before is not None:
            await _write(
                request,
                action=f"admin.{self.identity}.deleted",
                entity_type=self.identity,
                entity_id=str(pk),
                before=before[0],
            )

    async def get_model_objects(self, request: Request, limit: int | None = 0) -> list[Any]:
        """Used by SQLAdmin's export only: who exported what, in which format, how many rows."""
        rows = await super().get_model_objects(request, limit)
        await _write(
            request,
            action=f"admin.{self.identity}.exported",
            entity_type=self.identity,
            entity_id=None,
            after={
                "format": request.path_params.get("export_type"),
                "rows": len(rows),
                "query": dict(request.query_params),
            },
        )
        return rows
