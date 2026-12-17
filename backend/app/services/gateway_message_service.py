"""Keep every payment-gateway message as it arrived, and what handling it gave (Control Center
DF-06, migration 0055).

``handle`` wraps the existing webhook handling without changing it: the message is saved first,
in its own transaction (so it stays even when the handling fails or the request rolls back);
the outcome is then written in the request's own transaction, so it is only there when the
handling was saved, and an error is written on its own.

Keeping a message must never change what the gateway is told: if saving it fails, the handling
runs as before and the failure is only logged. A message whose sender could not be verified
(bad signature, unreadable body, gateway not configured) keeps only its first
``REJECTED_BODY`` bytes, with the full size and SHA-256.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import uuid
from collections.abc import Awaitable, Callable

from sqlalchemy import func, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import db as dbmod
from app.core.errors import AppError
from app.models import GatewayMessage

logger = logging.getLogger(__name__)

# a real gateway message is a few KB; a body over this is cut (and marked), never dropped
MAX_BODY = 64 * 1024
# what is kept of a message that was refused before it was trusted
REJECTED_BODY = 4 * 1024
_REJECTED_CODES = frozenset(
    {
        "WEBHOOK_SIGNATURE_INVALID",
        "BAD_PAYLOAD",
        "PAYMENTS_NOT_CONFIGURED",
        "PAYOUTS_NOT_CONFIGURED",
    }
)


def _text(value: str) -> str:
    """Postgres text holds neither NUL nor a lone surrogate."""
    return value.replace("\x00", "").encode("utf-8", "replace").decode("utf-8")


def _event_key(provider: str, raw: bytes) -> str | None:
    """The gateway's own id, best effort: Stripe's event ``id``; NOWPayments' ``payment_id``
    (or a payout's ``id``)."""
    try:
        body = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(body, dict):
        return None
    key = body.get("id") if provider == "stripe" else body.get("payment_id") or body.get("id")
    return _text(str(key))[:200] if key is not None else None


def _plain(result: object) -> object:
    """The handler's answer as JSON (it is a small dict of strings and numbers)."""
    try:
        return json.loads(_text(json.dumps(result, default=str)).replace("\\u0000", ""))
    except (TypeError, ValueError):
        return {"repr": repr(result)[:2000]}


async def _received(provider: str, channel: str, raw: bytes) -> uuid.UUID | None:
    msg_id = uuid.uuid4()
    try:
        async with dbmod.get_sessionmaker()() as own, own.begin():
            own.add(
                GatewayMessage(
                    id=msg_id,
                    provider=provider,
                    channel=channel,
                    body=_text(raw[:MAX_BODY].decode("utf-8", errors="replace")),
                    body_sha256=hashlib.sha256(raw).hexdigest(),
                    body_bytes=len(raw),
                    body_truncated=len(raw) > MAX_BODY,
                    event_key=_event_key(provider, raw),
                )
            )
    except Exception:  # noqa: BLE001 - keeping the message must not change the answer
        logger.exception("gateway message from %s could not be kept", provider)
        return None
    return msg_id


async def _failed(msg_id: uuid.UUID, exc: Exception) -> None:
    error = f"{exc.code}: {exc.message}" if isinstance(exc, AppError) else type(exc).__name__
    values: dict = {
        "outcome": "error",
        "error": _text(error)[:1000],
        "handled_at": dt.datetime.now(dt.UTC),
    }
    if isinstance(exc, AppError) and exc.code in _REJECTED_CODES:
        values["body"] = func.left(GatewayMessage.body, REJECTED_BODY)
        values["body_truncated"] = GatewayMessage.body_truncated | (
            func.length(GatewayMessage.body) > REJECTED_BODY
        )
    try:
        async with dbmod.get_sessionmaker()() as own, own.begin():
            await own.execute(
                update(GatewayMessage).where(GatewayMessage.id == msg_id).values(**values)
            )
    except Exception:  # noqa: BLE001 - the handling's own error is what the gateway gets
        logger.exception("gateway message %s: its error could not be kept", msg_id)


async def handle(
    session: AsyncSession,
    *,
    provider: str,
    channel: str,
    raw: bytes,
    run: Callable[[], Awaitable[dict]],
) -> dict:
    """Save the message, run the handling, and record what it gave."""
    msg_id = await _received(provider, channel, raw)
    try:
        result = await run()
        # the handling's writes reach the database here, so an error in them is kept too
        await session.flush()
    except Exception as exc:
        if msg_id is not None:
            await _failed(msg_id, exc)
        raise
    if msg_id is None:
        return result
    outcome = result.get("status") if isinstance(result, dict) else None
    await session.execute(
        update(GatewayMessage)
        .where(GatewayMessage.id == msg_id)
        .values(
            outcome=str(outcome or "handled")[:100],
            result=_plain(result),
            handled_at=dt.datetime.now(dt.UTC),
        )
    )
    return result
