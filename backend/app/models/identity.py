"""Phase 1 identity models (app-owned auth, replacing Supabase ``auth.users``).

Tables introduced by alembic migration 0002:
  - users               app-owned identity (email/password + active_role + referral)
  - oauth_identities    linked Google/Apple identities
  - refresh_tokens      revocable refresh sessions (only the hash is stored)
  - email_tokens        single-use verify/reset tokens (only the hash is stored)
  - role_grant_requests Scenario-B approval queue for broker/liquidity_provider/admin

Existing tables (profiles, user_roles, wallets, kyc_verifications, …) keep their
0001 definitions; 0002 re-points their FKs from auth.users(id) to users(id).
"""

from __future__ import annotations

import datetime
import uuid

from sqlalchemy import Boolean, DateTime, ForeignKey, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import ENUM, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import AppRole, Base

_NOW = func.now()

# Reference the existing app_role PG enum by name (never (re)create it here).
_app_role = ENUM(
    AppRole,
    name="app_role",
    create_type=False,
    values_callable=lambda obj: [e.value for e in obj],
)


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    email: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    # NULL for OAuth-only accounts that never set a password.
    password_hash: Mapped[str | None] = mapped_column(Text)
    full_name: Mapped[str | None] = mapped_column(Text)
    phone: Mapped[str | None] = mapped_column(Text)
    email_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    # Set when staff provisions the account with a shared one-time password: the holder
    # must choose their own password before doing anything (admin panel + API login).
    must_change_password: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false"
    )
    # Current active role (∈ the user's user_roles set). NULL until first role granted.
    active_role: Mapped[AppRole | None] = mapped_column(_app_role)
    # Referral attribution captured at signup (broker commissions land in Phase 11).
    referred_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    # 0036 — a closed account cannot sign in or act (account_service): set by staff, or by
    # an approved claim about its holder's death. Nothing it holds is touched.
    closed_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    closed_reason: Mapped[str | None] = mapped_column(Text)
    # no FK: the record of who closed it must survive that staff account
    closed_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    # 0051 — country of residence (ISO alpha-2, app/core/countries.py), asked at sign-up and,
    # for an account that has none, once after sign-in. NULL = not given ("not available").
    country_of_residence: Mapped[str | None] = mapped_column(Text)
    # when the one-time question was answered or put aside: it is not asked again
    residence_asked_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    # how the account was opened: email | google | apple | staff. NULL = not known (older
    # accounts the backfill could not tell apart).
    signup_source: Mapped[str | None] = mapped_column(Text)
    # 0065 (DF-02): a team or demo account; reports leave out everything it did. Set by staff
    # (``test_data_service``), never by the member.
    is_test: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=_NOW
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=_NOW
    )

    def __str__(self) -> str:
        # Shown by the admin panel for relationship columns (e.g. KYC -> user).
        return self.email or str(self.id)


class OAuthIdentity(Base):
    __tablename__ = "oauth_identities"
    __table_args__ = (
        UniqueConstraint("provider", "provider_subject", name="oauth_identities_provider_subject"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    provider: Mapped[str] = mapped_column(Text, nullable=False)  # "google" | "apple"
    provider_subject: Mapped[str] = mapped_column(Text, nullable=False)  # stable provider user id
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=_NOW
    )


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    token_hash: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    expires_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    # 0066: when this session passed the second sign-in step (NULL: it did not)
    mfa_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    user_agent: Mapped[str | None] = mapped_column(Text)
    ip: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=_NOW
    )


class EmailToken(Base):
    __tablename__ = "email_tokens"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(Text, nullable=False)  # "verify" | "reset"
    token_hash: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    expires_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=_NOW
    )


class EmailChangeRequest(Base):
    """A change of the sign-in address (DDL: alembic 0033): approved from the current address,
    then confirmed from the new one; only the token hashes are stored."""

    __tablename__ = "email_change_requests"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    old_email: Mapped[str] = mapped_column(Text, nullable=False)
    new_email: Mapped[str] = mapped_column(Text, nullable=False)
    # awaiting_approval | awaiting_confirmation | completed | cancelled | expired
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="awaiting_approval")
    approve_token_hash: Mapped[str | None] = mapped_column(Text, unique=True)
    confirm_token_hash: Mapped[str | None] = mapped_column(Text, unique=True)
    source: Mapped[str] = mapped_column(Text, nullable=False, server_default="settings")
    expires_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    approved_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_NOW
    )


class RoleGrantRequest(Base):
    __tablename__ = "role_grant_requests"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[AppRole] = mapped_column(_app_role, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="pending")
    # Task 12 — the applicant's join-form data + uploaded document refs:
    #   {"fields": {...}, "documents": [{"label","key","filename","content_type"}]}
    application: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default="{}")
    decided_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    decided_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=_NOW
    )
