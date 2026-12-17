"""Saved developer profiles (client letter, 2026-11-18) and projects (DF-11) — DDL owned by
alembic/0044, 0046 and 0058.

One row per developer; ``profile`` is the object a listing keeps in ``content.developer``, and
``versions`` its Arabic and French text ({"ar": {"name", "about", "previousProjects",
"verifications"}, "fr": {...}}), the developer part of a listing's language versions. A new
listing fills its developer card, in every language, from a saved profile; see
``developer_service``.
"""

from __future__ import annotations

import datetime
import decimal
import uuid

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Numeric, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base


class SavedDeveloper(Base):
    __tablename__ = "saved_developers"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    slug: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    profile: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default="{}")
    versions: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default="{}")
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    def __str__(self) -> str:
        return self.name


# a project's stage, and (DF-12) a property's construction status: one vocabulary
STAGES = ("planned", "under_construction", "completed", "ready")


class Project(Base):
    """A developer's project (Control Center DF-11, alembic/0058): what several listings can
    belong to. Entered by the team: nothing in the platform held projects before."""

    __tablename__ = "projects"
    __table_args__ = (
        CheckConstraint(
            "stage IN ('planned', 'under_construction', 'completed', 'ready')",
            name="projects_stage",
        ),
        CheckConstraint("value IS NULL OR value > 0", name="projects_value_positive"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="projects_currency"),
        CheckConstraint("btrim(name) <> ''", name="projects_name"),
        # + uq_projects_developer_name: one name (any case) per developer; an expression index,
        # created in 0058
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    developer_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("saved_developers.id", ondelete="SET NULL")
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    value: Mapped[decimal.Decimal | None] = mapped_column(Numeric(18, 2))
    currency: Mapped[str] = mapped_column(Text, nullable=False, server_default="USD")
    stage: Mapped[str] = mapped_column(Text, nullable=False, server_default="planned")
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    developer = relationship("SavedDeveloper", lazy="raise")

    def __str__(self) -> str:
        return self.name
