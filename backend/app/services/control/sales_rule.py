"""One rule for a primary sale, read by every screen that counts sales (P6-1; K-03, K-11, K-12,
K-13, K-21, K-23, R-10), so a listing's sales are the same number wherever they are shown.

* A purchase is sold when it went through: at ``confirmed_at`` (``created_at`` for a purchase
  from before that was recorded). A purchase reserved one month and confirmed the next is the
  next month's sale: a month already closed never grows.
* An installment plan is sold when it started: when its down payment was paid (``created_at``
  when no payment says so), at the full price of its units. A Pronova discount is the
  platform's (a promotion in the revenue): the listing is funded in full, as for a purchase.
* A part taken out of a plan (sold, handed to a liquidity provider, sent) is a plan of its own,
  and part of the sale of the plan it came from (its family): one sale, dated when the first
  plan started, made by the person who started it (``first_investor_id``, kept when a plan
  changes hands, 0075).
* Money collected for a listing: the purchases, and the installments' principal as paid, in
  full (fees apart).
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import and_, func, select
from sqlalchemy.orm import aliased

from app.models import Investment
from app.models.installments import InstallmentPayment, InstallmentPlan
from app.services.control.sql import among

STARTED: tuple[str, ...] = ("active", "completed")
STARTED_SQL = "('active', 'completed')"


# ---------------------------------------------------------------- SQL (the dashboard's records)
def sold_at_sql(i: str) -> str:
    """When the purchase aliased ``i`` went through."""
    return f"coalesce({i}.confirmed_at, {i}.created_at)"


# every plan (id), the first plan of its family (root) and when that one started; a WITH clause
# the rest of the query follows
PLAN_FAMILY_SQL = (
    "WITH RECURSIVE pr AS ("
    " SELECT f.id, f.id AS root, coalesce(fd.paid_at, f.created_at) AS started"
    " FROM installment_plans f LEFT JOIN installment_payments fd"
    " ON fd.plan_id = f.id AND fd.seq = 0 AND fd.status = 'paid'"
    " WHERE f.parent_plan_id IS NULL"
    " UNION ALL"
    " SELECT c.id, pr.root, pr.started FROM installment_plans c"
    " JOIN pr ON c.parent_plan_id = pr.id) "
)


def own_plan_sql(plan: str, person: str) -> str:
    """The plan aliased ``plan`` is one ``person`` started (not a part taken from another's)."""
    return (
        f"{plan}.first_investor_id = {person} AND {plan}.parent_plan_id IS NULL"
        f" AND {plan}.status IN {STARTED_SQL}"
    )


def plan_started_sql(plan: str) -> str:
    """When the first plan aliased ``plan`` started."""
    return (
        f"coalesce((SELECT sd.paid_at FROM installment_payments sd WHERE sd.plan_id = {plan}.id"
        f" AND sd.seq = 0 AND sd.status = 'paid'), {plan}.created_at)"
    )


# ------------------------------------------------------------------- SQLAlchemy (the screens)
def sold_at() -> Any:
    return func.coalesce(Investment.confirmed_at, Investment.created_at)


def own_plan(person: Any) -> Any:
    """Plans ``person`` started themselves (K-03): their first plans, whoever holds them now."""
    return and_(
        InstallmentPlan.first_investor_id == person,
        InstallmentPlan.parent_plan_id.is_(None),
        InstallmentPlan.status.in_(STARTED),
    )


def plan_family() -> Any:
    """(id, root, started) for every plan: the first plan of its family and when it started."""
    f = aliased(InstallmentPlan)
    fd = aliased(InstallmentPayment)
    base = (
        select(
            f.id.label("id"),
            f.id.label("root"),
            func.coalesce(fd.paid_at, f.created_at).label("started"),
        )
        .outerjoin(fd, and_(fd.plan_id == f.id, fd.seq == 0, fd.status == "paid"))
        .where(f.parent_plan_id.is_(None))
        .cte("plan_family", recursive=True)
    )
    c = aliased(InstallmentPlan)
    return base.union_all(
        select(c.id, base.c.root, base.c.started)
        .select_from(c)
        .join(base, c.parent_plan_id == base.c.id)
    )


def family_sales(
    *,
    props: Any = None,
    people: Any = None,
    person: Any = None,
    lo: Any = None,
    hi: Any = None,
) -> Any:
    """One row per plan family with a plan started: the family (root), the person who started
    it (uid), the listing (pid), when it started, the units and the full price of its plans
    started. ``props``: these listings only; ``people`` / ``person``: families these people
    started; ``lo`` / ``hi``: started in this period."""
    fam = plan_family()
    root = aliased(InstallmentPlan)
    where = [InstallmentPlan.status.in_(STARTED)]
    if props is not None:
        where.append(among(InstallmentPlan.property_id, props))
    if people is not None:
        where.append(among(root.first_investor_id, people))
    if person is not None:
        where.append(root.first_investor_id == person)
    if lo is not None:
        where.append(fam.c.started >= lo)
    if hi is not None:
        where.append(fam.c.started < hi)
    return (
        select(
            fam.c.root.label("root"),
            root.first_investor_id.label("uid"),
            root.property_id.label("pid"),
            fam.c.started.label("started"),
            func.sum(InstallmentPlan.units_total).label("units"),
            func.sum(InstallmentPlan.unit_price * InstallmentPlan.units_total).label("amount"),
        )
        .select_from(InstallmentPlan)
        .join(fam, fam.c.id == InstallmentPlan.id)
        .join(root, root.id == fam.c.root)
        .where(*where)
        .group_by(fam.c.root, root.first_investor_id, root.property_id, fam.c.started)
    )
