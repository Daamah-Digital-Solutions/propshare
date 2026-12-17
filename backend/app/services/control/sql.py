"""SQL helpers for the Control Center lists.

``among(column, values)`` is ``column IN (values)`` that works at any size. SQLAlchemy sends one
bind parameter per value, and PostgreSQL refuses a statement with more than 65,535 of them (the
driver even fewer), so a list read without a row limit (a download prepared in the background,
up to ``export.BACKGROUND_MAX`` rows) would fail. A long list is sent as one array parameter
(``column = ANY(:values)``); a short one stays a plain ``IN``, the same statement as before.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from sqlalchemy import Enum, any_, bindparam
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.sql.elements import ClauseElement, ColumnElement

SHORT = 1_000


def among(column: Any, values: Iterable[Any] | ClauseElement) -> ColumnElement[bool]:
    if isinstance(values, ClauseElement):  # a subquery is already one parameter-free clause
        return column.in_(values)
    vals = list(values)
    kind = getattr(column, "type", None)
    if len(vals) <= SHORT or kind is None or isinstance(kind, Enum):
        return column.in_(vals)
    return column == any_(bindparam(None, vals, type_=ARRAY(kind)))
