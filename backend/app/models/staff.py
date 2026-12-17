"""Staff roles and their Control Center rights (DF-18). DDL: ``alembic/versions/0066_*.py``.

The matrix is data: a role sees each area as ``none`` / ``view`` / ``act`` and may or may not
download from it, and sees personal, bank and document data unmasked or not. Holders of the
platform's ``admin`` role are the platform admin; every other role is granted in
``staff_members``.
"""

from __future__ import annotations

import datetime
import uuid

from sqlalchemy import Boolean, DateTime, ForeignKey, SmallInteger, Text, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class StaffRole(Base):
    __tablename__ = "staff_roles"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    name_ar: Mapped[str] = mapped_column(Text, nullable=False)
    sort: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    sees_personal: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    sees_bank: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    sees_documents: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    locked: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class StaffRoleArea(Base):
    __tablename__ = "staff_role_areas"

    role_key: Mapped[str] = mapped_column(
        Text, ForeignKey("staff_roles.key", ondelete="CASCADE"), primary_key=True
    )
    area: Mapped[str] = mapped_column(Text, primary_key=True)
    access: Mapped[str] = mapped_column(Text, nullable=False)
    can_export: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    # approve records of the area (0076; amounts up to the role's ``approval_limits``) and open
    # its attached files on screen
    can_approve: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    can_preview: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")


class StaffMember(Base):
    __tablename__ = "staff_members"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    role_key: Mapped[str] = mapped_column(
        Text, ForeignKey("staff_roles.key", ondelete="RESTRICT"), nullable=False
    )
    granted_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
