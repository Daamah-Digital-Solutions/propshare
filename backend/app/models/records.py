"""The records sections of the Control Center (client letter 2026-12-15): lists, providers, files,
exchange rates, expenses, provider fees, technical assets and renewals, rights.
DDL: ``alembic/versions/0076_*.py`` … ``0080_*.py``.

Every record has a reference made by the database (``EXP-000001`` and the like); the ORM reads it
back after the insert (``eager_defaults``).
"""

from __future__ import annotations

import datetime
import decimal
import uuid
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    FetchedValue,
    ForeignKey,
    Numeric,
    SmallInteger,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

_EAGER = {"eager_defaults": True}


def _id() -> Mapped[uuid.UUID]:
    return mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )


def _ref() -> Mapped[str]:
    return mapped_column(Text, server_default=FetchedValue(), nullable=False)


def _uuid(fk: str | None = None) -> Mapped[uuid.UUID | None]:
    if fk:
        return mapped_column(UUID(as_uuid=True), ForeignKey(fk))
    return mapped_column(UUID(as_uuid=True))


def _now() -> Mapped[datetime.datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ApprovalLimit(Base):
    __tablename__ = "approval_limits"

    role_key: Mapped[str] = mapped_column(Text, ForeignKey("staff_roles.key"), primary_key=True)
    area: Mapped[str] = mapped_column(Text, primary_key=True)
    max_usd: Mapped[decimal.Decimal | None] = mapped_column(Numeric(18, 2))
    updated_at: Mapped[datetime.datetime] = _now()


class CcSetting(Base):
    __tablename__ = "cc_settings"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB, nullable=False)
    updated_by: Mapped[uuid.UUID | None] = _uuid("users.id")
    updated_at: Mapped[datetime.datetime] = _now()


class CcList(Base):
    __tablename__ = "cc_lists"

    id: Mapped[uuid.UUID] = _id()
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    key: Mapped[str | None] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    name_ar: Mapped[str] = mapped_column(Text, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    sort: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="0")
    created_at: Mapped[datetime.datetime] = _now()


class FxRate(Base):
    __tablename__ = "fx_rates"

    id: Mapped[uuid.UUID] = _id()
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    rate_to_usd: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 8), nullable=False)
    rate_date: Mapped[datetime.date] = mapped_column(Date, nullable=False)
    source: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = _uuid("users.id")
    created_at: Mapped[datetime.datetime] = _now()


class Provider(Base):
    __tablename__ = "providers"
    __mapper_args__ = _EAGER

    id: Mapped[uuid.UUID] = _id()
    ref: Mapped[str] = _ref()
    name: Mapped[str] = mapped_column(Text, nullable=False)
    services: Mapped[str | None] = mapped_column(Text)
    category_id: Mapped[uuid.UUID | None] = _uuid("cc_lists.id")
    account_ref: Mapped[str | None] = mapped_column(Text)
    platform_id: Mapped[uuid.UUID | None] = _uuid("cc_lists.id")
    entity_id: Mapped[uuid.UUID | None] = _uuid("cc_lists.id")
    contact_name: Mapped[str | None] = mapped_column(Text)
    contact_email: Mapped[str | None] = mapped_column(Text)
    contact_phone: Mapped[str | None] = mapped_column(Text)
    admin_url: Mapped[str | None] = mapped_column(Text)
    revenue_kinds: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default="[]")
    notes: Mapped[str | None] = mapped_column(Text)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    created_by: Mapped[uuid.UUID | None] = _uuid("users.id")
    created_at: Mapped[datetime.datetime] = _now()
    updated_at: Mapped[datetime.datetime] = _now()


class CcFile(Base):
    __tablename__ = "cc_files"
    __mapper_args__ = _EAGER

    id: Mapped[uuid.UUID] = _id()
    ref: Mapped[str] = _ref()
    section: Mapped[str] = mapped_column(Text, nullable=False)
    record_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    payment_id: Mapped[uuid.UUID | None] = _uuid()
    doc_group: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    version: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="1")
    is_current: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    doc_type: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    doc_number: Mapped[str | None] = mapped_column(Text)
    doc_date: Mapped[datetime.date | None] = mapped_column(Date)
    expires_on: Mapped[datetime.date | None] = mapped_column(Date)
    filename: Mapped[str] = mapped_column(Text, nullable=False)
    content_type: Mapped[str] = mapped_column(Text, nullable=False)
    size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    storage_key: Mapped[str] = mapped_column(Text, nullable=False)
    scan_status: Mapped[str] = mapped_column(Text, nullable=False)
    review_status: Mapped[str] = mapped_column(Text, nullable=False, server_default="not_needed")
    reviewed_by: Mapped[uuid.UUID | None] = _uuid("users.id")
    reviewed_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    review_note: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)
    uploaded_by: Mapped[uuid.UUID | None] = _uuid("users.id")
    uploaded_at: Mapped[datetime.datetime] = _now()


class _Money:
    """Amount in the record's own currency, and in USD at the rate kept on the record."""

    currency: Mapped[str] = mapped_column(String(3), nullable=False, server_default="USD")
    amount: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    tax: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 2), nullable=False, server_default="0")
    total: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    fx_rate: Mapped[decimal.Decimal | None] = mapped_column(Numeric(18, 8))
    fx_date: Mapped[datetime.date | None] = mapped_column(Date)
    total_usd: Mapped[decimal.Decimal | None] = mapped_column(Numeric(18, 2))


class ExpenseTemplate(Base):
    __tablename__ = "expense_templates"
    __mapper_args__ = _EAGER

    id: Mapped[uuid.UUID] = _id()
    ref: Mapped[str] = _ref()
    description: Mapped[str] = mapped_column(Text, nullable=False)
    category_id: Mapped[uuid.UUID | None] = _uuid("cc_lists.id")
    beneficiary: Mapped[str | None] = mapped_column(Text)
    provider_id: Mapped[uuid.UUID | None] = _uuid("providers.id")
    platform_id: Mapped[uuid.UUID | None] = _uuid("cc_lists.id")
    entity_id: Mapped[uuid.UUID | None] = _uuid("cc_lists.id")
    department_id: Mapped[uuid.UUID | None] = _uuid("cc_lists.id")
    currency: Mapped[str] = mapped_column(String(3), nullable=False, server_default="USD")
    amount: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    tax: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 2), nullable=False, server_default="0")
    every: Mapped[str] = mapped_column(Text, nullable=False)
    next_date: Mapped[datetime.date] = mapped_column(Date, nullable=False)
    end_date: Mapped[datetime.date | None] = mapped_column(Date)
    due_days: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="0")
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    created_by: Mapped[uuid.UUID | None] = _uuid("users.id")
    created_at: Mapped[datetime.datetime] = _now()


class Expense(_Money, Base):
    __tablename__ = "expenses"
    __mapper_args__ = _EAGER

    id: Mapped[uuid.UUID] = _id()
    ref: Mapped[str] = _ref()
    expense_date: Mapped[datetime.date] = mapped_column(Date, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    category_id: Mapped[uuid.UUID | None] = _uuid("cc_lists.id")
    beneficiary: Mapped[str | None] = mapped_column(Text)
    provider_id: Mapped[uuid.UUID | None] = _uuid("providers.id")
    requested_by: Mapped[str | None] = mapped_column(Text)
    platform_id: Mapped[uuid.UUID | None] = _uuid("cc_lists.id")
    entity_id: Mapped[uuid.UUID | None] = _uuid("cc_lists.id")
    department_id: Mapped[uuid.UUID | None] = _uuid("cc_lists.id")
    property_id: Mapped[uuid.UUID | None] = _uuid("properties.id")
    project: Mapped[str | None] = mapped_column(Text)
    due_date: Mapped[datetime.date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="draft")
    status_reason: Mapped[str | None] = mapped_column(Text)
    allocation_basis: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(Text, nullable=False, server_default="manual")
    source_id: Mapped[uuid.UUID | None] = _uuid()
    template_id: Mapped[uuid.UUID | None] = _uuid("expense_templates.id")
    notes: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = _uuid("users.id")
    created_at: Mapped[datetime.datetime] = _now()
    updated_at: Mapped[datetime.datetime] = _now()
    submitted_by: Mapped[uuid.UUID | None] = _uuid("users.id")
    submitted_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    approved_by: Mapped[uuid.UUID | None] = _uuid("users.id")
    approved_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))


class ExpensePayment(Base):
    __tablename__ = "expense_payments"

    id: Mapped[uuid.UUID] = _id()
    expense_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("expenses.id", ondelete="CASCADE"), nullable=False
    )
    paid_on: Mapped[datetime.date] = mapped_column(Date, nullable=False)
    amount: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    method_id: Mapped[uuid.UUID | None] = _uuid("cc_lists.id")
    account: Mapped[str | None] = mapped_column(Text)
    transfer_ref: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = _uuid("users.id")
    created_at: Mapped[datetime.datetime] = _now()


class ExpenseAllocation(Base):
    __tablename__ = "expense_allocations"

    id: Mapped[uuid.UUID] = _id()
    expense_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("expenses.id", ondelete="CASCADE"), nullable=False
    )
    platform_id: Mapped[uuid.UUID | None] = _uuid("cc_lists.id")
    entity_id: Mapped[uuid.UUID | None] = _uuid("cc_lists.id")
    amount: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 2), nullable=False)


class ProviderRate(Base):
    __tablename__ = "provider_rates"

    id: Mapped[uuid.UUID] = _id()
    provider_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("providers.id", ondelete="CASCADE"), nullable=False
    )
    service: Mapped[str] = mapped_column(Text, nullable=False)
    basis: Mapped[str] = mapped_column(Text, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, server_default="USD")
    price: Mapped[decimal.Decimal] = mapped_column(
        Numeric(18, 4), nullable=False, server_default="0"
    )
    percent: Mapped[decimal.Decimal | None] = mapped_column(Numeric(9, 4))
    effective_from: Mapped[datetime.date] = mapped_column(Date, nullable=False)
    effective_to: Mapped[datetime.date | None] = mapped_column(Date)
    note: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = _uuid("users.id")
    created_at: Mapped[datetime.datetime] = _now()


class ProviderFee(_Money, Base):
    __tablename__ = "provider_fees"
    __mapper_args__ = _EAGER

    id: Mapped[uuid.UUID] = _id()
    ref: Mapped[str] = _ref()
    provider_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("providers.id"), nullable=False
    )
    service: Mapped[str | None] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text, nullable=False, server_default="fee")
    basis: Mapped[str | None] = mapped_column(Text)
    platform_id: Mapped[uuid.UUID | None] = _uuid("cc_lists.id")
    entity_id: Mapped[uuid.UUID | None] = _uuid("cc_lists.id")
    fee_date: Mapped[datetime.date] = mapped_column(Date, nullable=False)
    invoice_date: Mapped[datetime.date | None] = mapped_column(Date)
    due_date: Mapped[datetime.date | None] = mapped_column(Date)
    paid_date: Mapped[datetime.date | None] = mapped_column(Date)
    payment_status: Mapped[str] = mapped_column(Text, nullable=False, server_default="unpaid")
    operation_ref: Mapped[str | None] = mapped_column(Text)
    gross_amount: Mapped[decimal.Decimal | None] = mapped_column(Numeric(18, 2))
    net_amount: Mapped[decimal.Decimal | None] = mapped_column(Numeric(18, 2))
    borne_by: Mapped[str] = mapped_column(Text, nullable=False, server_default="platform")
    payment_id: Mapped[uuid.UUID | None] = _uuid("payments.id")
    investor_id: Mapped[uuid.UUID | None] = _uuid("users.id")
    property_id: Mapped[uuid.UUID | None] = _uuid("properties.id")
    source: Mapped[str] = mapped_column(Text, nullable=False, server_default="manual")
    source_ref: Mapped[str | None] = mapped_column(Text)
    estimated: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    period_start: Mapped[datetime.date | None] = mapped_column(Date)
    period_end: Mapped[datetime.date | None] = mapped_column(Date)
    expense_id: Mapped[uuid.UUID | None] = _uuid("expenses.id")
    void_reason: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = _uuid("users.id")
    created_at: Mapped[datetime.datetime] = _now()
    updated_at: Mapped[datetime.datetime] = _now()


class TechAsset(Base):
    __tablename__ = "tech_assets"
    __mapper_args__ = _EAGER

    id: Mapped[uuid.UUID] = _id()
    ref: Mapped[str] = _ref()
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    category_id: Mapped[uuid.UUID | None] = _uuid("cc_lists.id")
    provider_id: Mapped[uuid.UUID | None] = _uuid("providers.id")
    platform_ids: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default="[]")
    criticality: Mapped[str] = mapped_column(Text, nullable=False, server_default="medium")
    entity_id: Mapped[uuid.UUID | None] = _uuid("cc_lists.id")
    owner_id: Mapped[uuid.UUID | None] = _uuid("users.id")
    administrators: Mapped[str | None] = mapped_column(Text)
    provider_contact: Mapped[str | None] = mapped_column(Text)
    admin_url: Mapped[str | None] = mapped_column(Text)
    subscription_no: Mapped[str | None] = mapped_column(Text)
    start_date: Mapped[datetime.date | None] = mapped_column(Date)
    end_date: Mapped[datetime.date | None] = mapped_column(Date)
    renewal_date: Mapped[datetime.date | None] = mapped_column(Date)
    billing_cycle: Mapped[str] = mapped_column(Text, nullable=False, server_default="yearly")
    currency: Mapped[str] = mapped_column(String(3), nullable=False, server_default="USD")
    cost: Mapped[decimal.Decimal] = mapped_column(
        Numeric(18, 2), nullable=False, server_default="0"
    )
    auto_renew: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="active")
    secret_vault: Mapped[str | None] = mapped_column(Text)
    secret_ref: Mapped[str | None] = mapped_column(Text)
    secret_holders: Mapped[str | None] = mapped_column(Text)
    backup_owner: Mapped[str | None] = mapped_column(Text)
    backup_location: Mapped[str | None] = mapped_column(Text)
    backup_frequency: Mapped[str | None] = mapped_column(Text)
    last_restore_test: Mapped[datetime.date | None] = mapped_column(Date)
    last_restore_result: Mapped[str | None] = mapped_column(Text)
    alert_days: Mapped[list[int] | None] = mapped_column(JSONB)
    notes: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = _uuid("users.id")
    created_at: Mapped[datetime.datetime] = _now()
    updated_at: Mapped[datetime.datetime] = _now()


class TechRenewal(Base):
    __tablename__ = "tech_renewals"
    __mapper_args__ = _EAGER

    id: Mapped[uuid.UUID] = _id()
    ref: Mapped[str] = _ref()
    asset_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tech_assets.id", ondelete="CASCADE"), nullable=False
    )
    due_date: Mapped[datetime.date] = mapped_column(Date, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, server_default="USD")
    amount: Mapped[decimal.Decimal] = mapped_column(
        Numeric(18, 2), nullable=False, server_default="0"
    )
    assignee_id: Mapped[uuid.UUID | None] = _uuid("users.id")
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="upcoming")
    done_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    done_by: Mapped[uuid.UUID | None] = _uuid("users.id")
    new_end_date: Mapped[datetime.date | None] = mapped_column(Date)
    cancel_reason: Mapped[str | None] = mapped_column(Text)
    expense_id: Mapped[uuid.UUID | None] = _uuid("expenses.id")
    alerts_sent: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, server_default="[]"
    )
    note: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = _uuid("users.id")
    created_at: Mapped[datetime.datetime] = _now()


class RightsRecord(Base):
    __tablename__ = "rights_records"
    __mapper_args__ = _EAGER

    id: Mapped[uuid.UUID] = _id()
    ref: Mapped[str] = _ref()
    subject_type: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    right_type: Mapped[str] = mapped_column(Text, nullable=False)
    holder: Mapped[str | None] = mapped_column(Text)
    contracting_party: Mapped[str | None] = mapped_column(Text)
    delegate: Mapped[str | None] = mapped_column(Text)
    asset_id: Mapped[uuid.UUID | None] = _uuid("tech_assets.id")
    provider_id: Mapped[uuid.UUID | None] = _uuid("providers.id")
    platform_id: Mapped[uuid.UUID | None] = _uuid("cc_lists.id")
    document_no: Mapped[str | None] = mapped_column(Text)
    document_date: Mapped[datetime.date | None] = mapped_column(Date)
    document_version: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="active")
    scope: Mapped[str | None] = mapped_column(Text)
    term: Mapped[str | None] = mapped_column(Text)
    starts_on: Mapped[datetime.date | None] = mapped_column(Date)
    expires_on: Mapped[datetime.date | None] = mapped_column(Date)
    renews_on: Mapped[datetime.date | None] = mapped_column(Date)
    repository: Mapped[str | None] = mapped_column(Text)
    code_version: Mapped[str | None] = mapped_column(Text)
    backup_location: Mapped[str | None] = mapped_column(Text)
    backup_custodian: Mapped[str | None] = mapped_column(Text)
    handover_ref: Mapped[str | None] = mapped_column(Text)
    may_modify: Mapped[str] = mapped_column(Text, nullable=False, server_default="unknown")
    may_operate: Mapped[str] = mapped_column(Text, nullable=False, server_default="unknown")
    may_transfer: Mapped[str] = mapped_column(Text, nullable=False, server_default="unknown")
    restrictions: Mapped[str | None] = mapped_column(Text)
    obligations: Mapped[str | None] = mapped_column(Text)
    third_party: Mapped[str | None] = mapped_column(Text)
    review_status: Mapped[str] = mapped_column(Text, nullable=False, server_default="not_sent")
    reviewer_id: Mapped[uuid.UUID | None] = _uuid("users.id")
    review_note: Mapped[str | None] = mapped_column(Text)
    reviewed_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    responsible_id: Mapped[uuid.UUID | None] = _uuid("users.id")
    notes: Mapped[str | None] = mapped_column(Text)
    alerts_sent: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, server_default="[]"
    )
    created_by: Mapped[uuid.UUID | None] = _uuid("users.id")
    created_at: Mapped[datetime.datetime] = _now()
    updated_at: Mapped[datetime.datetime] = _now()


class RightsRequiredDoc(Base):
    __tablename__ = "rights_required_docs"

    subject_type: Mapped[str] = mapped_column(Text, primary_key=True)
    doc_type: Mapped[str] = mapped_column(Text, primary_key=True)
