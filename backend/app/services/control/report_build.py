"""S-47: what the report builder does to a list's rows (REQ-101).

A built report starts from a library list, downloaded by its own route under the person's
rights: the same rows, masked for the role, with the same test-data rule and the same audit.
Then, in this order:

1. conditions on the values (``Status is Paid``, ``Amount (USD) at least 100``), as the
   person sees them: a masked value is matched masked, so a condition can never reveal what
   the role does not see;
2. grouping by up to three columns, with the number of records and the totals of chosen
   columns in each group (or one line of totals over all the records when nothing is grouped);
3. otherwise, the chosen columns, in the list's own order.

The result is the same for the same choices and the same data: groups are in the order of
their values, and the fingerprint is taken over the rows whatever their order.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Sequence
from decimal import Decimal, InvalidOperation
from typing import Any

from app.core.errors import AppError

OPS: dict[str, str] = {
    "is": "is",
    "is_not": "is not",
    "contains": "contains",
    "not_contains": "does not contain",
    "starts_with": "starts with",
    "gte": "at least",
    "lte": "at most",
    "empty": "is empty",
    "not_empty": "is not empty",
}
NO_VALUE = ("empty", "not_empty")
RECORDS = "Records"
# a number, its thousands grouped with commas or not (1,234.5 or 1234.5; never 1,2)
_NUMBER = re.compile(r"^-?(\d{1,3}(,\d{3})+|\d+)(\.\d+)?$")


def total_name(column: str) -> str:
    return f"Total {column}"


def text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def number(value: Any) -> Decimal | None:
    """The value as a number when it is one (thousands may be grouped with commas)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int | Decimal):
        return Decimal(value)
    if isinstance(value, float):
        return Decimal(str(value))
    t = text(value)
    if not _NUMBER.match(t):
        return None
    try:
        return Decimal(t.replace(",", ""))
    except InvalidOperation:  # pragma: no cover - the pattern admits numbers only
        return None


def _compare(cell: Any, value: str) -> int | None:
    """-1, 0 or 1 as the cell is below, equal to or above the value; None when it cannot be
    compared. Two numbers compare as numbers, and a number never meets a cell that is not
    one ("—", a masked value); anything else by its first characters, so that a day such as
    2026-12-01 takes in every time of that day."""
    c = text(cell)
    if not c:
        return None
    a, b = number(c), number(value)
    if b is not None:
        return None if a is None else (a > b) - (a < b)
    head = c[: len(value)].casefold()
    v = value.casefold()
    return (head > v) - (head < v)


def matches(cell: Any, op: str, value: str) -> bool:
    c = text(cell).casefold()
    v = value.strip().casefold()
    if op in ("is", "is_not"):
        a, b = number(cell), number(value)
        same = a == b if a is not None and b is not None else c == v  # 100 is 100.00
        return same if op == "is" else not same
    if op == "contains":
        return v in c
    if op == "not_contains":
        return v not in c
    if op == "starts_with":
        return c.startswith(v)
    if op == "empty":
        return not c
    if op == "not_empty":
        return bool(c)
    order = _compare(cell, value.strip())
    if order is None:
        return False
    return order >= 0 if op == "gte" else order <= 0


def _missing(header: Sequence[str], names: Sequence[str]) -> None:
    unknown = [c for c in dict.fromkeys(names) if c not in header]
    if unknown:
        raise AppError(
            "CC_BAD_COLUMNS",
            "This list has no column named: " + ", ".join(unknown),
            status_code=422,
        )


def _order(key: str) -> tuple[Any, ...]:
    """A group's place: numbers first, by value (9 before 10), then words, case aside, then
    the word as written, so two runs always give the same order."""
    n = number(key)
    if n is not None:
        return (0, n, "", key)
    return (1, Decimal(0), key.casefold(), key)


def condition_words(conditions: Sequence[dict[str, str]]) -> str:
    return "; ".join(
        f"{c['column']} {OPS[c['op']]}" + ("" if c["op"] in NO_VALUE else f" {c['value']}")
        for c in conditions
    )


def apply(
    spec: dict[str, Any], header: Sequence[str], rows: Sequence[Sequence[Any]]
) -> tuple[list[str], list[list[Any]], list[str]]:
    """The built report's header, rows and the words that say how it was built."""
    header = list(header)
    conditions = spec.get("conditions") or []
    group_by = spec.get("group_by") or []
    totals = spec.get("totals") or []
    columns = spec.get("columns") or []
    _missing(header, [c["column"] for c in conditions] + group_by + totals + columns)
    notes: list[str] = []
    out = [list(r) for r in rows]
    if conditions:
        tests = [(header.index(c["column"]), c["op"], c.get("value") or "") for c in conditions]
        out = [r for r in out if all(matches(r[i], op, v) for i, op, v in tests)]
        notes.append("conditions: " + condition_words(conditions))
    if group_by or totals:
        keys = [header.index(c) for c in group_by]
        sums = [header.index(c) for c in totals]
        groups: dict[tuple[str, ...], list[Any]] = {}
        for r in out:
            key = tuple(text(r[i]) for i in keys)
            g = groups.setdefault(key, [0, *([Decimal(0)] * len(sums))])
            g[0] += 1
            for n, i in enumerate(sums, start=1):
                if not text(r[i]):
                    continue
                v = number(r[i])
                if v is None:
                    raise AppError(
                        "CC_BAD_TOTAL",
                        f"The column {header[i]} holds values that are not numbers; "
                        "it cannot be totalled.",
                        status_code=422,
                    )
                g[n] += v
        if not group_by and not groups:
            groups[()] = [0, *([Decimal(0)] * len(sums))]  # totals of nothing are 0
        ordered = sorted(groups.items(), key=lambda kv: tuple(_order(k) for k in kv[0]))
        header = [*group_by, RECORDS, *(total_name(c) for c in totals)]
        out = [[*k, *g] for k, g in ordered]
        if group_by:
            notes.append("grouped by: " + ", ".join(group_by))
        if totals:
            notes.append("totals of: " + ", ".join(totals))
    elif columns:
        keep = [i for i, h in enumerate(header) if h in columns]
        header = [header[i] for i in keep]
        out = [[r[i] for i in keep] for r in out]
        notes.append("columns: " + ", ".join(header))
    return header, out, notes


def plain(value: Any) -> Any:
    """A cell as JSON shows it."""
    if value is None or isinstance(value, bool | int | str):
        return value
    return str(value)


def fingerprint(header: Sequence[str], rows: Sequence[Sequence[Any]]) -> str:
    """The same for the same columns and the same records, in whatever order they come."""
    lines = sorted(json.dumps([plain(v) for v in r], ensure_ascii=False) for r in rows)
    body = json.dumps([list(header), lines], ensure_ascii=False)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


_RECORD_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def _figure(value: Any) -> str:
    """A number as a plain decimal (a rate's % aside), a record's id as is; any other cell
    counts as empty."""
    if isinstance(value, str):
        t = value.strip()
        if _RECORD_ID.fullmatch(t.lower()):
            return t.lower()
        value = t.removesuffix("%")
    n = number(value)
    return "" if n is None else format(n.normalize(), "f")


def figures(header: Sequence[str], rows: Sequence[Sequence[Any]]) -> str:
    """The fingerprint of the figures alone: the numbers of each record and its id. A member or a
    property renamed, an email changed, leave it as it was (S-53: the figures a decision rested
    on)."""
    return fingerprint(header, [[_figure(v) for v in r] for r in rows])
