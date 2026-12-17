"""What a listing's save keeps in step, at flush time, whichever path wrote it (the Listing
Editor, an owner's submission, the raw admin form, a saved developer applied to its listings).

* ``properties.developer_id`` (Control Center DF-11): a listing names its developer in
  ``content.developer.name``; the saved developer with the same slug
  (``app.core.slugs.developer_slug``, the rule of the public developer page) is the one it is
  linked to. A new listing, or one whose developer NAME changed, is linked to the saved
  developer of that name, or to none; anything else leaves the link alone, so a listing stays
  with its developer when the saved developer is renamed. A developer saved for the first time
  picks up the listings that already name it (``developer_service.remember``).
* ``construction_status`` (DF-12): a new listing, or one moved between a ready and an off-plan
  model, starts ``ready`` (ready models) or ``planned`` (off-plan), unless the same save sets
  the status itself; after that the team keeps it.
* ``property_valuations`` (DF-13): a valuation card (``content.valuation``) whose value, report
  date or valuer differs from the property's last history row adds a row. Its report document
  is the valuation document uploaded since the last row (for the first row: the only one), else
  none: a wrong report is worse than none. Who saved it: ``session.info[ACTOR_KEY]``.
"""

from __future__ import annotations

import datetime as dt
import decimal
import re
import uuid

from sqlalchemy import event, func, inspect, select
from sqlalchemy.orm import Session

from app.core.slugs import developer_slug

READY_MODELS = ("ready-income", "ready-portfolio")
DEFAULT_MODEL = "ready-income"  # the column's default
# (actor id, source) of the save in progress, set around a flush by listing_service.apply_content
ACTOR_KEY = "listing_save"
VALUE_LIMIT = decimal.Decimal("1e16")  # numeric(18, 2)
_DATE_FORMATS = ("%Y-%m-%d", "%d %B %Y", "%d %b %Y", "%B %d, %Y", "%b %d, %Y", "%B %d %Y")


def named_slug(content: object) -> str | None:
    """The slug of the developer a listing's content names, or None."""
    dev = content.get("developer") if isinstance(content, dict) else None
    name = dev.get("name") if isinstance(dev, dict) else None
    return developer_slug(str(name).strip()) if name else None


def valuation_date(text: str | None) -> dt.date | None:
    """A valuation card's report date as a date, only when it cannot be misread (2026-03-15,
    15 March 2026, March 15, 2026); otherwise None and the text is kept as written."""
    value = re.sub(r"\s+", " ", str(text or "")).strip()
    for fmt in _DATE_FORMATS:
        try:
            return dt.datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    return None


def valuation_key(content: object) -> tuple | None:
    """(value, report date text, valuer) of a listing's valuation card, or None without a value."""
    card = content.get("valuation") if isinstance(content, dict) else None
    raw = card.get("value") if isinstance(card, dict) else None
    if raw is None or raw == "" or isinstance(raw, bool):
        return None
    try:
        value = decimal.Decimal(str(raw))
        if not value.is_finite() or value <= 0 or value >= VALUE_LIMIT:
            return None
        value = value.quantize(decimal.Decimal("0.01"))
    except (decimal.InvalidOperation, ValueError):
        return None
    date = str(card.get("reportDate") or "").strip() or None
    provider = str(card.get("provider") or "").strip() or None
    return value, date, provider


def _starting_status(prop, *, is_new: bool) -> None:
    state = inspect(prop)
    if state.attrs.construction_status.history.added and not is_new:
        return  # the same save sets it: the team's choice stands
    ready = (prop.model or DEFAULT_MODEL) in READY_MODELS
    if is_new:
        if prop.construction_status is None:
            prop.construction_status = "ready" if ready else "planned"
        return
    hist = state.attrs.model.history
    if not hist.has_changes() or not hist.deleted:
        return
    if (hist.deleted[0] in READY_MODELS) != ready:
        prop.construction_status = "ready" if ready else "planned"


def _content_changed(prop, is_new: bool):
    """(changed, old content or None, old known)."""
    if is_new:
        return True, None, True
    hist = inspect(prop).attrs.content.history
    if not hist.has_changes():
        return False, None, True
    return True, (hist.deleted[0] if hist.deleted else None), bool(hist.deleted)


def _record_valuations(session: Session, props: list) -> None:
    from app.models import Document
    from app.models.prices import PropertyValuation

    actor_id, via = session.info.get(ACTOR_KEY) or (None, "content_edit")
    for prop in props:
        key = valuation_key(prop.content)
        if key is None:
            continue
        if prop.id is None:  # a new listing: its id now, so its first valuation can name it
            prop.id = uuid.uuid4()
        with session.no_autoflush:
            last = session.execute(
                select(
                    PropertyValuation.value,
                    PropertyValuation.report_date_text,
                    PropertyValuation.provider,
                    PropertyValuation.created_at,
                )
                .where(PropertyValuation.property_id == prop.id)
                .order_by(PropertyValuation.created_at.desc(), PropertyValuation.id.desc())
                .limit(1)
            ).first()
            if last is not None and tuple(last[:3]) == key:
                continue
            docs = select(Document.id).where(
                Document.property_id == prop.id, Document.type == "valuation"
            )
            if last is not None:
                doc_id = session.scalar(
                    docs.where(Document.created_at > last[3])
                    .order_by(Document.created_at.desc())
                    .limit(1)
                )
            else:
                found = session.execute(docs.limit(2)).scalars().all()
                doc_id = found[0] if len(found) == 1 else None
        value, date, provider = key
        session.add(
            PropertyValuation(
                property_id=prop.id,
                value=value,
                valued_on=valuation_date(date),
                report_date_text=date,
                provider=provider,
                document_id=doc_id,
                source=via,
                created_by=actor_id,
                created_at=func.clock_timestamp(),
            )
        )


@event.listens_for(Session, "before_flush")
def _keep_listing_links(session: Session, _ctx, _instances) -> None:
    from app.models import Property
    from app.models.developers import SavedDeveloper

    wanted: dict[Property, str | None] = {}
    link_only: set[Property] = set()
    valued: list[Property] = []
    new = set(session.new)
    for obj in list(new) + list(session.dirty):
        if not isinstance(obj, Property):
            continue
        is_new = obj in new
        _starting_status(obj, is_new=is_new)
        content = obj.content if isinstance(obj.content, dict) else {}
        if content.get("sample") is True and not obj.is_test:
            obj.is_test = True  # DF-02: a sample listing is test data (one way only)
        changed, before, known = _content_changed(obj, is_new)
        if not changed:
            continue
        if valuation_key(obj.content) is not None and (
            not known or valuation_key(before) != valuation_key(obj.content)
        ):
            valued.append(obj)
        after = named_slug(obj.content)
        if is_new:
            wanted[obj] = after
        elif not known:
            # the old content was never loaded (content keeps active_history, so this should
            # not happen): link when the name matches, never unlink
            if after is not None:
                wanted[obj] = after
                link_only.add(obj)
        elif after != named_slug(before):
            wanted[obj] = after
    if valued:
        _record_valuations(session, valued)
    if not wanted:
        return
    slugs = {s for s in wanted.values() if s}
    found: dict[str, object] = {}
    if slugs:
        with session.no_autoflush:
            rows = session.execute(
                select(SavedDeveloper.slug, SavedDeveloper.id).where(SavedDeveloper.slug.in_(slugs))
            ).all()
        found = dict(rows)
    for prop, slug in wanted.items():
        new_id = found.get(slug) if slug else None
        if new_id is None and prop in link_only:
            continue
        if prop.developer_id != new_id:
            prop.developer_id = new_id
