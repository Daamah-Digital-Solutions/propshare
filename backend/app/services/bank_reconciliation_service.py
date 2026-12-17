"""Bank statement import and reconciliation (Control Center DF-07, migration 0056).

``import_statement`` keeps every line of a platform bank account's statement as the bank wrote
it, marks lines already brought in by an earlier statement as ``duplicate``, then runs
``auto_match``. Matching only links a line to what the platform recorded; it never confirms a
deposit or settles a withdrawal (L-06: the money path does not change).

Automatic matches need the same amount, a record still unmatched, sent to this account (a
claim that named another account is left out), and a USD account (claims are in USD):

* ``reference``: the record's reference stands whole on the line (as one word, or as
  neighbouring words written with separators), within 60 days. A credit is matched to a bank
  transfer deposit claim (the reference the member typed); a debit to a manual bank withdrawal
  (its WD- number, or the transfer reference staff entered when paying it). A reference counts
  only with 6+ characters and a digit, so a word such as "DEPOSIT" never matches.
* ``amount_date``: in the record's date window, and one of the person's name words (the
  sender the member gave, the withdrawal's account holder) is on the line. A record with no
  name, a line that hit a reference in the first pass, or a line that carries another open
  record's reference is left for staff (a bank's own transaction id does not count).

A match is only made when it is the only one both ways: one record for the line, and that
record fits no other open line of the account. A pair staff once undid is never made again
automatically. Everything else waits for staff, who can match by hand, undo a match (with a
reason), pair a line with the one that reversed it, or exclude a line that is not a customer
movement (with a note).

Every import, automatic match run and staff action on an account first locks that account's
row, so they run one at a time per account.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import decimal
import hashlib
import re
import unicodedata
import uuid
from collections import Counter, defaultdict
from collections.abc import Callable

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import write_audit
from app.core.errors import AppError
from app.models import (
    BankStatementImport,
    BankStatementLine,
    Payment,
    PlatformBankAccount,
    ReconciliationMatch,
    Withdrawal,
)
from app.services import bank_statement_parser

MAX_FILE_BYTES = 5 * 1024 * 1024
MATCH_CURRENCY = "USD"
_DEPOSIT_PROVIDER = "manual_bank"
_DEPOSIT_STATUSES = ("pending", "succeeded")
_WITHDRAWAL_STATUSES = ("pending_review", "approved", "processing", "completed")
# a member claims around the day they send; the bank books it a few days either side
_DEPOSIT_WINDOW = (dt.timedelta(days=10), dt.timedelta(days=5))  # before, after booked_on
# a withdrawal is requested before it is sent, and marked paid around the day it leaves
_WITHDRAWAL_REQUESTED_WITHIN = dt.timedelta(days=30)
_WITHDRAWAL_PAID_WITHIN = dt.timedelta(days=7)
_REFERENCE_WITHIN = dt.timedelta(days=60)
_MIN_REF = 6
_REF_WORDS = 3  # a reference written with separators: up to 3 neighbouring words
_MIN_NAME_WORD = 3
_LOOKUP_CHUNK = 5000


def _norm_ref(text: object) -> str:
    return re.sub(r"[^0-9A-Z]", "", str(text or "").upper())


def _usable_ref(ref: str) -> bool:
    return len(ref) >= _MIN_REF and any(ch.isdigit() for ch in ref)


def _ref_candidates(line: BankStatementLine) -> set[str]:
    """Every whole word of the line's text, and every run of up to 3 neighbouring words joined
    (``ABC-123`` on the line is ``ABC123``), never a piece of a longer word."""
    out: set[str] = set()
    for field in (line.reference, line.description, line.counterparty):
        runs = re.findall(r"[0-9A-Z]+", str(field or "").upper())
        for i in range(len(runs)):
            for n in range(1, _REF_WORDS + 1):
                if i + n <= len(runs):
                    out.add("".join(runs[i : i + n]))
    return out


def _flat(text: object) -> str:
    s = unicodedata.normalize("NFKD", str(text or "")).casefold()
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return " ".join(re.split(r"[^\w]+", s)).strip()


def _words(text: object) -> set[str]:
    return {w for w in _flat(text).split() if len(w) >= _MIN_NAME_WORD and not w.isdigit()}


def _line_text(line: BankStatementLine) -> str:
    return " ".join(x for x in (line.reference, line.description, line.counterparty) if x)


def fingerprint(
    bank_account_id: uuid.UUID, p: bank_statement_parser.ParsedLine, occurrence: int
) -> str:
    """Identifies a line across statements of the same account: all its text (digits and short
    words included) and the running balance when the bank gives one. ``occurrence`` counts
    identical lines inside one file, so two real identical transfers on a day stay two lines,
    while the same day exported again is recognised."""
    key = "|".join(
        (
            str(bank_account_id),
            p.booked_on.isoformat(),
            str(p.amount),
            _flat(p.reference),
            _flat(p.description),
            _flat(p.counterparty),
            str(p.balance_after) if p.balance_after is not None else "",
            str(occurrence),
        )
    )
    return hashlib.sha256(key.encode()).hexdigest()


async def _lock_account(session: AsyncSession, bank_account_id: uuid.UUID) -> PlatformBankAccount:
    acct = (
        await session.execute(
            select(PlatformBankAccount)
            .where(PlatformBankAccount.id == bank_account_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if acct is None:
        raise AppError("NOT_FOUND", "Bank account not found.", status_code=404)
    return acct


# --------------------------------------------------------------------------- import


async def import_statement(
    session: AsyncSession,
    *,
    bank_account_id: uuid.UUID,
    file_name: str,
    data: bytes,
    actor_id: uuid.UUID | None,
    columns: dict[str, str] | None = None,
    date_order: str | None = None,
    only_money_in: bool = False,
) -> BankStatementImport:
    if len(data) > MAX_FILE_BYTES:
        raise AppError("FILE_TOO_LARGE", "A statement file can be up to 5 MB.", status_code=413)
    await _lock_account(session, bank_account_id)
    sha = hashlib.sha256(data).hexdigest()
    earlier = await session.scalar(
        select(BankStatementImport.id).where(BankStatementImport.file_sha256 == sha)
    )
    if earlier is not None:
        raise AppError(
            "STATEMENT_ALREADY_IMPORTED",
            "This file was already imported.",
            status_code=409,
            details={"import_id": str(earlier)},
        )
    parsed = bank_statement_parser.parse_statement(
        data, file_name, columns, date_order=date_order, only_money_in=only_money_in
    )
    if not parsed.lines:
        raise AppError("STATEMENT_EMPTY", "The statement has no money lines.", status_code=422)

    imp = BankStatementImport(
        id=uuid.uuid4(),
        bank_account_id=bank_account_id,
        file_name=file_name[:255],
        file_format=parsed.file_format,
        file_sha256=sha,
        line_count=len(parsed.lines),
        period_from=min(p.booked_on for p in parsed.lines),
        period_to=max(p.booked_on for p in parsed.lines),
        columns=parsed.columns,
        skipped_rows=parsed.skipped_rows,
        imported_by=actor_id,
    )
    session.add(imp)

    seen: Counter[str] = Counter()
    prints: list[str] = []
    for p in parsed.lines:
        base = fingerprint(bank_account_id, p, 0)
        prints.append(fingerprint(bank_account_id, p, seen[base]))
        seen[base] += 1
    already: dict[str, uuid.UUID] = {}
    for at in range(0, len(prints), _LOOKUP_CHUNK):
        rows = await session.execute(
            select(BankStatementLine.fingerprint, BankStatementLine.id)
            .where(
                BankStatementLine.bank_account_id == bank_account_id,
                BankStatementLine.fingerprint.in_(prints[at : at + _LOOKUP_CHUNK]),
                BankStatementLine.status != "duplicate",
            )
            .order_by(BankStatementLine.created_at)
        )
        for fp, line_id in rows.all():
            already.setdefault(fp, line_id)  # the first time it was seen
    for p, fp in zip(parsed.lines, prints, strict=True):
        dup = already.get(fp)
        session.add(
            BankStatementLine(
                id=uuid.uuid4(),
                import_id=imp.id,
                bank_account_id=bank_account_id,
                row_no=p.row_no,
                booked_on=p.booked_on,
                amount=p.amount,
                description=p.description,
                reference=p.reference,
                counterparty=p.counterparty,
                balance_after=p.balance_after,
                raw=p.raw,
                fingerprint=fp,
                status="duplicate" if dup else "unmatched",
                duplicate_of=dup,
            )
        )
    await session.flush()
    matched = await auto_match(session, bank_account_id=bank_account_id)
    await write_audit(
        session,
        action="bank_statement.imported",
        entity_type="bank_statement_import",
        entity_id=str(imp.id),
        actor_id=actor_id,
        after={
            "file_name": imp.file_name,
            "lines": imp.line_count,
            "duplicates": sum(1 for fp in prints if fp in already),
            "skipped_rows": parsed.skipped_rows,
            "matched": matched,
        },
    )
    return imp


# --------------------------------------------------------------------------- automatic matching


@dataclasses.dataclass(frozen=True)
class _Target:
    kind: str  # payment | withdrawal
    id: uuid.UUID
    amount: decimal.Decimal  # signed like the statement: + deposit, - withdrawal
    refs: tuple[str, ...]
    names: frozenset[str]
    anchor: dt.date  # when the record was made, for the reference window
    fits: Callable[[dt.date], bool]  # the amount-and-date window


def _for_account(acct_id: uuid.UUID):
    """A claim sent to this account, or one that named no account."""
    named = Payment.raw_payload["platform_account_id"].astext
    return or_(named == str(acct_id), named.is_(None))


async def _open_targets(
    session: AsyncSession, acct_id: uuid.UUID, amounts: set[decimal.Decimal]
) -> list[_Target]:
    live = select(ReconciliationMatch.target_id).where(ReconciliationMatch.undone_at.is_(None))
    targets: list[_Target] = []
    credits = {a for a in amounts if a > 0}
    debits = {-a for a in amounts if a < 0}
    if credits:
        rows = (
            await session.scalars(
                select(Payment).where(
                    Payment.provider == _DEPOSIT_PROVIDER,
                    Payment.purpose == "deposit",
                    Payment.status.in_(_DEPOSIT_STATUSES),
                    Payment.amount.in_(credits),
                    _for_account(acct_id),
                    Payment.id.not_in(live),
                )
            )
        ).all()
        for p in rows:
            payload = p.raw_payload if isinstance(p.raw_payload, dict) else {}
            claimed = p.created_at.date()
            targets.append(
                _Target(
                    kind="payment",
                    id=p.id,
                    amount=p.amount,
                    refs=tuple(r for r in (_norm_ref(payload.get("reference")),) if _usable_ref(r)),
                    names=frozenset(_words(payload.get("sender_name"))),
                    anchor=claimed,
                    fits=lambda d, c=claimed: d - _DEPOSIT_WINDOW[0] <= c <= d + _DEPOSIT_WINDOW[1],
                )
            )
    if debits:
        rows = (
            await session.scalars(
                select(Withdrawal).where(
                    Withdrawal.method == "bank",
                    Withdrawal.provider == "manual",
                    Withdrawal.status.in_(_WITHDRAWAL_STATUSES),
                    (Withdrawal.amount - Withdrawal.fee).in_(debits),
                    Withdrawal.id.not_in(live),
                )
            )
        ).all()
        for w in rows:
            dest = w.destination if isinstance(w.destination, dict) else {}
            asked = w.created_at.date()
            paid = w.completed_at.date() if w.completed_at else None
            targets.append(
                _Target(
                    kind="withdrawal",
                    id=w.id,
                    amount=-(w.amount - w.fee),
                    refs=tuple(
                        r
                        for r in (_norm_ref(w.reference), _norm_ref(w.transfer_reference))
                        if _usable_ref(r)
                    ),
                    names=frozenset(_words(dest.get("account_holder"))),
                    anchor=asked,
                    fits=lambda d, a=asked, pd=paid: (
                        d - _WITHDRAWAL_REQUESTED_WITHIN <= a <= d + dt.timedelta(days=1)
                        and (pd is None or abs(pd - d) <= _WITHDRAWAL_PAID_WITHIN)
                    ),
                )
            )
    return targets


def _by_reference(line: BankStatementLine, t: _Target) -> bool:
    if abs(t.anchor - line.booked_on) > _REFERENCE_WITHIN:
        return False
    words = _ref_candidates(line)
    return any(r in words for r in t.refs)


def _by_amount_date(line: BankStatementLine, t: _Target) -> bool:
    if not t.names or not t.fits(line.booked_on):
        return False
    return bool(t.names & _words(_line_text(line)))


async def _named_refs(
    session: AsyncSession, acct_id: uuid.UUID, lines: list[BankStatementLine]
) -> set[str]:
    """The usable references of every open deposit claim and bank withdrawal around these
    lines, whatever their amount. A line carrying one of them belongs to that record: it is
    never matched to another one by amount and name. (A bank's own transaction id in the
    reference column is not one of them, so it does not block anything.)"""
    start = min(line.booked_on for line in lines) - _REFERENCE_WITHIN
    end = max(line.booked_on for line in lines) + _REFERENCE_WITHIN
    live = select(ReconciliationMatch.target_id).where(ReconciliationMatch.undone_at.is_(None))
    claims = await session.scalars(
        select(Payment.raw_payload["reference"].astext).where(
            Payment.provider == _DEPOSIT_PROVIDER,
            Payment.purpose == "deposit",
            Payment.status.in_(_DEPOSIT_STATUSES),
            _for_account(acct_id),
            func.date(Payment.created_at).between(start, end),
            Payment.id.not_in(live),
        )
    )
    withdrawals = await session.execute(
        select(Withdrawal.reference, Withdrawal.transfer_reference).where(
            Withdrawal.method == "bank",
            Withdrawal.status.in_(_WITHDRAWAL_STATUSES),
            func.date(Withdrawal.created_at).between(start, end),
            Withdrawal.id.not_in(live),
        )
    )
    refs = {_norm_ref(r) for r in claims.all()}
    for a, b in withdrawals.all():
        refs |= {_norm_ref(a), _norm_ref(b)}
    return {r for r in refs if _usable_ref(r)}


def _unique_pairs(
    lines: list[BankStatementLine],
    targets: list[_Target],
    rule: Callable[[BankStatementLine, _Target], bool],
    undone: set[tuple[uuid.UUID, uuid.UUID]],
) -> tuple[list[tuple[BankStatementLine, _Target]], set[uuid.UUID]]:
    """The pairs that are the only one both ways, and the lines that hit anything at all."""
    for_line: dict[uuid.UUID, list[_Target]] = {}
    for_target: dict[uuid.UUID, int] = defaultdict(int)
    for line in lines:
        hits = [t for t in targets if t.amount == line.amount and rule(line, t)]
        for_line[line.id] = hits
        for t in hits:
            for_target[t.id] += 1
    pairs = [
        (line, for_line[line.id][0])
        for line in lines
        if len(for_line[line.id]) == 1
        and for_target[for_line[line.id][0].id] == 1
        and (line.id, for_line[line.id][0].id) not in undone
    ]
    return pairs, {line_id for line_id, hits in for_line.items() if hits}


async def auto_match(session: AsyncSession, *, bank_account_id: uuid.UUID) -> int:
    """Match the account's open lines where only one record fits, both ways. Safe to run again
    (e.g. after new claims arrive); returns how many lines it matched."""
    acct = await _lock_account(session, bank_account_id)
    if (acct.currency or "").upper() != MATCH_CURRENCY:
        return 0  # claims and withdrawals are in USD: another currency is matched by staff
    lines = list(
        (
            await session.scalars(
                select(BankStatementLine)
                .where(
                    BankStatementLine.bank_account_id == bank_account_id,
                    BankStatementLine.status == "unmatched",
                )
                .order_by(BankStatementLine.booked_on, BankStatementLine.row_no)
            )
        ).all()
    )
    if not lines:
        return 0
    targets = await _open_targets(session, acct.id, {line.amount for line in lines})
    undone = {
        (line_id, target_id)
        for line_id, target_id in (
            await session.execute(
                select(ReconciliationMatch.line_id, ReconciliationMatch.target_id)
                .join(BankStatementLine, BankStatementLine.id == ReconciliationMatch.line_id)
                .where(
                    BankStatementLine.bank_account_id == bank_account_id,
                    BankStatementLine.status == "unmatched",
                    ReconciliationMatch.undone_at.is_not(None),
                )
            )
        ).all()
    }
    made = 0
    for method, rule in (("reference", _by_reference), ("amount_date", _by_amount_date)):
        pairs, touched = _unique_pairs(lines, targets, rule, undone)
        for line, t in pairs:
            _link(session, line, t.kind, t.id, method=method, actor_id=None)
        made += len(pairs)
        taken = {t.id for _, t in pairs}
        if method == "reference":
            # a line that hit a reference, even an ambiguous one, or that names any other open
            # record's reference, is not guessed by amount and name
            named = await _named_refs(session, acct.id, lines) if lines else set()
            lines = [
                line
                for line in lines
                if line.id not in touched and not (_ref_candidates(line) & named)
            ]
        else:
            lines = [line for line in lines if line.status == "unmatched"]
        targets = [t for t in targets if t.id not in taken]
    await session.flush()
    return made


def _link(
    session: AsyncSession,
    line: BankStatementLine,
    kind: str,
    target_id: uuid.UUID,
    *,
    method: str,
    actor_id: uuid.UUID | None,
) -> ReconciliationMatch:
    match = ReconciliationMatch(
        id=uuid.uuid4(),
        line_id=line.id,
        target_type=kind,
        target_id=target_id,
        amount=line.amount,
        method=method,
        matched_by=actor_id,
    )
    session.add(match)
    line.status = "matched"
    return match


# --------------------------------------------------------------------------- staff actions


async def _lines(session: AsyncSession, *line_ids: uuid.UUID) -> list[BankStatementLine]:
    """The lines, locked: their account first (the same order as an import), then the lines
    in id order. All the lines must be on one account."""
    accounts = dict(
        (
            await session.execute(
                select(BankStatementLine.id, BankStatementLine.bank_account_id).where(
                    BankStatementLine.id.in_(line_ids)
                )
            )
        ).all()
    )
    if len(accounts) != len(set(line_ids)):
        raise AppError("NOT_FOUND", "Statement line not found.", status_code=404)
    if len(set(accounts.values())) != 1:
        raise AppError("INVALID_PAIR", "The lines are on different bank accounts.", status_code=409)
    await _lock_account(session, next(iter(accounts.values())))
    locked = {
        line.id: line
        for line in (
            await session.scalars(
                select(BankStatementLine)
                .where(BankStatementLine.id.in_(line_ids))
                .order_by(BankStatementLine.id)
                .with_for_update()
            )
        ).all()
    }
    return [locked[i] for i in line_ids]


def _must_be_open(line: BankStatementLine) -> None:
    if line.status != "unmatched":
        raise AppError(
            "INVALID_TRANSITION",
            f"This line is {line.status}; reopen it first.",
            status_code=409,
        )


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


async def match_line(
    session: AsyncSession,
    *,
    line_id: uuid.UUID,
    target_type: str,
    target_id: uuid.UUID,
    actor_id: uuid.UUID,
) -> ReconciliationMatch:
    """Staff link a line to a record. The record must be one automatic matching could also
    take: a bank transfer deposit claim for this account (pending or confirmed), or a bank
    withdrawal that was not refused."""
    (line,) = await _lines(session, line_id)
    _must_be_open(line)
    if target_type == "payment":
        rec = await session.get(Payment, target_id)
        payload = rec.raw_payload if rec is not None and isinstance(rec.raw_payload, dict) else {}
        named = payload.get("platform_account_id")
        if (
            rec is None
            or rec.provider != _DEPOSIT_PROVIDER
            or rec.purpose != "deposit"
            or rec.status not in _DEPOSIT_STATUSES
        ):
            raise AppError("NOT_FOUND", "Bank transfer deposit not found.", status_code=404)
        if named and named != str(line.bank_account_id):
            raise AppError(
                "WRONG_ACCOUNT",
                "That deposit was sent to another of the platform's bank accounts.",
                status_code=409,
            )
        expected = rec.amount
    elif target_type == "withdrawal":
        rec = await session.get(Withdrawal, target_id)
        if rec is None or rec.method != "bank" or rec.status not in _WITHDRAWAL_STATUSES:
            raise AppError("NOT_FOUND", "Bank withdrawal not found.", status_code=404)
        expected = -(rec.amount - rec.fee)
    else:
        raise AppError("INVALID_TARGET", "Match a deposit or a withdrawal.", status_code=422)
    if line.amount != expected:
        raise AppError(
            "AMOUNT_MISMATCH",
            f"The line is {line.amount} and the record is {expected}.",
            status_code=409,
        )
    taken = await session.scalar(
        select(ReconciliationMatch.line_id).where(
            ReconciliationMatch.target_type == target_type,
            ReconciliationMatch.target_id == target_id,
            ReconciliationMatch.undone_at.is_(None),
        )
    )
    if taken is not None:
        raise AppError(
            "ALREADY_MATCHED",
            "That record is already matched to another statement line.",
            status_code=409,
            details={"line_id": str(taken)},
        )
    match = _link(session, line, target_type, target_id, method="manual", actor_id=actor_id)
    line.reviewed_by, line.reviewed_at = actor_id, _now()
    await session.flush()
    await write_audit(
        session,
        action="bank_statement.line.matched",
        entity_type="bank_statement_line",
        entity_id=str(line.id),
        actor_id=actor_id,
        after={"target_type": target_type, "target_id": str(target_id)},
    )
    return match


async def unmatch_line(
    session: AsyncSession, *, line_id: uuid.UUID, actor_id: uuid.UUID, reason: str
) -> None:
    """Undo a match. The pair is never matched again automatically."""
    reason = (reason or "").strip()
    if not reason:
        raise AppError("REASON_REQUIRED", "Say why the match is undone.", status_code=422)
    (line,) = await _lines(session, line_id)
    match = await session.scalar(
        select(ReconciliationMatch).where(
            ReconciliationMatch.line_id == line.id, ReconciliationMatch.undone_at.is_(None)
        )
    )
    if line.status != "matched" or match is None:
        raise AppError("INVALID_TRANSITION", "This line is not matched.", status_code=409)
    match.undone_at, match.undone_by, match.undo_reason = _now(), actor_id, reason[:1000]
    line.status = "unmatched"
    line.reviewed_by, line.reviewed_at = actor_id, _now()
    await session.flush()
    await write_audit(
        session,
        action="bank_statement.line.unmatched",
        entity_type="bank_statement_line",
        entity_id=str(line.id),
        actor_id=actor_id,
        before={
            "target_type": match.target_type,
            "target_id": str(match.target_id),
            "method": match.method,
        },
        after={"reason": reason[:1000]},
    )


async def exclude_line(
    session: AsyncSession, *, line_id: uuid.UUID, actor_id: uuid.UUID, note: str
) -> None:
    """Not a customer movement (a bank charge, an internal transfer): kept, out of the open
    list, with the reason."""
    note = (note or "").strip()
    if not note:
        raise AppError("NOTE_REQUIRED", "Say why the line is excluded.", status_code=422)
    (line,) = await _lines(session, line_id)
    _must_be_open(line)
    before = _state(line)
    line.status, line.note = "excluded", note[:1000]
    line.reviewed_by, line.reviewed_at = actor_id, _now()
    await session.flush()
    await _audit_status(session, line, actor_id, "excluded", before)


async def mark_reversed(
    session: AsyncSession,
    *,
    line_id: uuid.UUID,
    other_line_id: uuid.UUID,
    actor_id: uuid.UUID,
    note: str | None = None,
) -> None:
    """Pair a line with the one that cancelled it (same account, opposite amount)."""
    if line_id == other_line_id:
        raise AppError("INVALID_PAIR", "Pick the line that reversed this one.", status_code=422)
    a, b = await _lines(session, line_id, other_line_id)
    _must_be_open(a)
    _must_be_open(b)
    if a.amount != -b.amount:
        raise AppError(
            "INVALID_PAIR",
            "A reversal is the opposite amount on the same account.",
            status_code=409,
        )
    befores = {a.id: _state(a), b.id: _state(b)}
    for line, other in ((a, b), (b, a)):
        line.status, line.reversal_of = "reversed", other.id
        line.note = (note or "").strip()[:1000] or None
        line.reviewed_by, line.reviewed_at = actor_id, _now()
    await session.flush()
    for line in (a, b):
        await _audit_status(session, line, actor_id, "reversed", befores[line.id])


async def reopen_line(
    session: AsyncSession, *, line_id: uuid.UUID, actor_id: uuid.UUID, note: str | None = None
) -> None:
    """Back to the open list: an excluded line, a reversed pair (both lines), or a line that
    was taken for a duplicate but is not one. What it was is kept in the audit record."""
    (probe,) = await _lines(session, line_id)
    ids = [probe.id]
    if probe.status == "reversed" and probe.reversal_of:
        ids.append(probe.reversal_of)
    lines = await _lines(session, *ids) if len(ids) > 1 else [probe]
    if lines[0].status not in ("excluded", "reversed", "duplicate"):
        raise AppError(
            "INVALID_TRANSITION",
            "Only an excluded, reversed or duplicate line can be reopened.",
            status_code=409,
        )
    befores = {each.id: _state(each) for each in lines}
    for each in lines:
        each.status, each.reversal_of, each.duplicate_of = "unmatched", None, None
        each.note = (note or "").strip()[:1000] or None
        each.reviewed_by, each.reviewed_at = actor_id, _now()
    await session.flush()
    for each in lines:
        await _audit_status(session, each, actor_id, "reopened", befores[each.id])


def _state(line: BankStatementLine) -> dict:
    return {
        "status": line.status,
        "note": line.note,
        "duplicate_of": str(line.duplicate_of) if line.duplicate_of else None,
        "reversal_of": str(line.reversal_of) if line.reversal_of else None,
    }


async def _audit_status(
    session: AsyncSession, line: BankStatementLine, actor_id: uuid.UUID, action: str, before: dict
) -> None:
    await write_audit(
        session,
        action=f"bank_statement.line.{action}",
        entity_type="bank_statement_line",
        entity_id=str(line.id),
        actor_id=actor_id,
        before=before,
        after=_state(line),
    )


# --------------------------------------------------------------------------- summary


async def import_summary(session: AsyncSession, import_id: uuid.UUID) -> dict:
    """Lines, money in and money out of one statement, by result."""
    rows = (
        await session.execute(
            select(
                BankStatementLine.status,
                func.count(),
                func.coalesce(
                    func.sum(BankStatementLine.amount).filter(BankStatementLine.amount > 0), 0
                ),
                func.coalesce(
                    func.sum(BankStatementLine.amount).filter(BankStatementLine.amount < 0), 0
                ),
            )
            .where(BankStatementLine.import_id == import_id)
            .group_by(BankStatementLine.status)
        )
    ).all()
    by_status = {
        status: {"lines": n, "money_in": str(i), "money_out": str(o)} for status, n, i, o in rows
    }
    return {
        "by_status": by_status,
        "lines": sum(v["lines"] for v in by_status.values()),
    }
