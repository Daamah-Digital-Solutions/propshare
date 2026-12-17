"""Server-rendered admin panel (SQLAdmin), mounted at /admin.

Security: gated by ``AdminAuth`` — login requires valid credentials AND the
``admin`` role (verified against the DB). The panel is never public; an
unauthenticated visitor is redirected to /admin/login. This gives the owner a
real UI to approve properties and inspect data instead of calling /docs by hand.

Mutation safety: money tables (investments, wallets, transactions) are
READ-ONLY here — they must only ever change through the audited service layer
(Phase 4+), never by hand from a CRUD form.
"""

from __future__ import annotations

import datetime as dt
import decimal
import html as _html
import logging
import re
import uuid
from pathlib import Path

import httpx
from markupsafe import Markup
from sqladmin import Admin, BaseView, ModelView, action, expose
from sqladmin.authentication import AuthenticationBackend
from sqladmin.filters import BooleanFilter, StaticValuesFilter
from sqlalchemy import func, select
from starlette.datastructures import URL
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response
from wtforms import SelectField

from app.admin_assistant import ASSISTANT_VIEWS
from app.admin_audit import (
    AuditedViews,
    audit_read,
    audit_second_factor,
    audit_sign_in,
    audit_sign_out,
    sign_in_blocked,
)
from app.admin_cards import CARD_VIEWS
from app.admin_developers import DEVELOPER_VIEWS
from app.admin_distribution import DISTRIBUTION_VIEWS
from app.admin_estate import ESTATE_VIEWS
from app.admin_leads import BROKER_LEAD_VIEWS
from app.admin_listing import ListingEditorView, is_full_admin
from app.admin_messages import MESSAGE_VIEWS
from app.admin_owner import OWNER_VIEWS, platform_listing_filter
from app.admin_pages import PW_PAGE, TWO_FACTOR_PAGE
from app.admin_pricing import PRICING_VIEWS
from app.admin_sukuk import SUKUK_VIEWS
from app.admin_test_data import TEST_DATA_VIEWS
from app.admin_test_data import set_flags as set_test_flags
from app.admin_transfers import TRANSFER_VIEWS
from app.admin_withdrawals import WITHDRAWAL_VIEWS
from app.core.audit import write_audit
from app.core.config import get_settings
from app.core.db import get_engine, get_sessionmaker, session_scope
from app.core.errors import AppError
from app.models import (
    BankStatementImport,
    BankStatementLine,
    BrokerCode,
    BrokerCommission,
    BrokerReferral,
    ConnectAccount,
    DeveloperUpdate,
    DeveloperUpdateRecipient,
    Distribution,
    DistributionItem,
    Document,
    EmailOutbox,
    EstateBeneficiary,
    EstateEvent,
    EstateTransfer,
    FamilyGroup,
    FamilyMember,
    FamilyTransfer,
    GatewayMessage,
    InstallmentPayment,
    InstallmentPlan,
    Investment,
    InvestmentCertificate,
    KycVerification,
    LpExitRequest,
    LpPoolTier,
    LpPosition,
    NotificationPreference,
    OwnershipLedger,
    Payment,
    PaymentCustomer,
    PlatformBankAccount,
    PlatformSetting,
    Project,
    Property,
    PropertyMilestone,
    ReconciliationMatch,
    SavedPaymentMethod,
    ScheduledGift,
    SecondaryListing,
    SecondaryTrade,
    Transaction,
    UserBankAccount,
    UserCryptoWallet,
    UserRole,
    Wallet,
    Withdrawal,
)
from app.models.identity import RoleGrantRequest, User
from app.services import (
    account_service,
    auth_service,
    certificate_service,
    distribution_service,
    document_service,
    kyc_service,
    listing_service,
    manual_deposit_service,
    mfa_service,
    property_service,
    withdrawal_service,
)
from app.services.integrations import storage

logger = logging.getLogger(__name__)

PANEL_ROLES = frozenset({"admin", "content_editor"})
ADMIN_TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
# The raw SQLAdmin create page for properties, replaced by /admin/listing/new.
LEGACY_PROPERTY_CREATE = "/property/create"
# The raw create page for distributions (paid at once, property id typed by hand), replaced by
# /admin/distribution/new (property by name, a preview before anything is paid).
LEGACY_DISTRIBUTION_CREATE = "/distribution/create"


class AdminOnlyModelView(AuditedViews, ModelView):
    """Base for EVERY data view: full admins only. Every create / edit / delete / export is
    audited (``app/admin_audit.py``, DF-21).

    Content editors (Step 3) log into the panel but see and reach nothing except the
    Listing Editor. SQLAdmin consults ``is_accessible`` on list / details / create / edit /
    delete / export / actions, so this one gate covers all of them.
    """

    def is_accessible(self, request: Request) -> bool:
        return bool(request.session.get("admin_id")) and is_full_admin(request)

    def is_visible(self, request: Request) -> bool:
        return self.is_accessible(request)


class AdminAuth(AuthenticationBackend):
    """Form login that only admits users holding the ``admin`` role."""

    async def login(self, request: Request) -> bool:
        form = await request.form()
        email = str(form.get("username", "")).strip().lower()[:254]
        password = str(form.get("password", ""))
        if await sign_in_blocked(request):
            return False  # too many refused attempts from this address: not even checked
        async with session_scope() as session:
            try:
                user = await auth_service.authenticate(session, email=email, password=password)
            except Exception:
                user = None
            roles = await auth_service.get_roles(session, user.id) if user else []
        if user is None or not (PANEL_ROLES & set(roles)):
            await audit_sign_in(request, ok=False, user_id=user.id if user else None, email=email)
            return False
        async with session_scope() as session:
            # Roles are stored in the signed session cookie; every view / action re-checks
            # them (see AdminOnlyModelView + the Listing Editor), so a content editor can
            # never reach money, users, KYC, roles, settings or audit screens.
            request.session.update(
                {
                    "admin_id": str(user.id),
                    "admin_email": user.email,
                    "admin_roles": roles,
                    # one-time password: nothing but the change-password page until replaced
                    "admin_must_change": bool(user.must_change_password),
                    # 2FA on: nothing but the code page until the second factor passes
                    "admin_mfa_pending": await mfa_service.is_enabled(session, user.id),
                }
            )
        await audit_sign_in(
            request,
            ok=True,
            user_id=user.id,
            email=user.email,
            second_factor=bool(request.session.get("admin_mfa_pending")),
        )
        return True

    async def logout(self, request: Request) -> bool:
        if request.session.get("admin_id"):
            await audit_sign_out(request)
        request.session.clear()
        return True

    # Paths a content editor may open (relative to /admin). Everything else — every data
    # view, every @action (SQLAdmin does NOT run is_accessible for actions), the upload and
    # role-document pages — answers 403 for a non-admin session.
    _EDITOR_PATHS = ("/listing", "/statics", "/login", "/logout")

    async def authenticate(self, request: Request) -> bool | Response:
        if "admin_id" not in request.session:
            return False
        rel = request.url.path
        if rel.startswith("/admin"):
            rel = rel[len("/admin") :]
        if request.session.get("admin_mfa_pending"):
            if rel.startswith(("/two-factor", "/statics", "/logout")):
                return True
            return RedirectResponse("/admin/two-factor", status_code=302)
        if request.session.get("admin_must_change"):
            if rel.startswith(("/change-password", "/statics", "/logout")):
                return True
            return RedirectResponse("/admin/change-password", status_code=302)
        if is_full_admin(request):
            if rel.rstrip("/") == LEGACY_PROPERTY_CREATE:
                # One place to add a property: the old raw create form sends admins to the
                # Listing Editor's New listing form (303, so a POST here creates nothing).
                return RedirectResponse("/admin/listing/new", status_code=303)
            if rel.rstrip("/") == LEGACY_DISTRIBUTION_CREATE:
                # Same for distributions: a POST to the old form pays nobody.
                return RedirectResponse("/admin/distribution/new", status_code=303)
            return True
        if rel.startswith("/change-password"):
            return True
        if rel in ("", "/") or rel.startswith(self._EDITOR_PATHS):
            return True
        return Response(
            "Forbidden: this area is for platform admins.",
            status_code=403,
            media_type="text/plain; charset=utf-8",
        )


def _back(request: Request) -> RedirectResponse:
    return RedirectResponse(request.headers.get("referer") or "/admin", status_code=302)


PROPERTY_TYPES = listing_service.PROPERTY_TYPE_VALUES  # shared with the Listing Editor


def _fmt_property_title(m: Property) -> Markup:
    """Title + a direct link to the Listing Editor (media / documents / content / preview)."""
    return Markup(
        '{title} <a href="/admin/listing/{id}" title="Open Listing Editor" '
        'style="font-size:12px;white-space:nowrap">&#9998; edit listing</a>'
    ).format(title=m.title, id=m.id)


def _fmt_property_source(m) -> Markup:
    if m.owner_id is None:
        return Markup("Platform")
    return Markup(
        '<a href="/admin/owner-submissions/{id}">Owner-submitted</a>'
        ' · <a href="/admin/property-owners/{owner}">owner file</a>'
    ).format(id=m.id, owner=m.owner_id)


def _developer_link(view, request: Request, obj, prop: str) -> URL:
    """A saved developer has no model page: its link opens the Developers profile page."""
    if prop == "developer":
        dev_id = getattr(obj, "developer_id", None)
        return URL(f"/admin/developers/profile/{dev_id}") if dev_id else URL()
    return ModelView._url_for_details_with_prop(view, request, obj, prop)


def _audit_value(model, key: str):
    """A form value for the audit, comparable before and after: a link is its id."""
    if key in ("project", "developer"):
        value = getattr(model, f"{key}_id", None)
    else:
        value = getattr(model, key, None)
    return None if value is None else str(value)


class PropertyAdmin(AdminOnlyModelView, model=Property):
    audits_itself = True  # writes its own audit rows (after_model_change)
    name = "Property"
    name_plural = "Properties"
    icon = "fa-solid fa-building"
    column_list = [
        Property.id,
        Property.title,
        Property.model,
        Property.status,
        Property.total_value,
        Property.funding_progress,
        Property.developer,
        Property.project,
        Property.owner_id,
        Property.is_test,
        Property.created_at,
    ]
    column_filters = [BooleanFilter(Property.is_test, "Test listing")]
    column_searchable_list = [Property.title, Property.slug]
    column_sortable_list = [Property.created_at, Property.status, Property.total_value]
    column_default_sort = [(Property.created_at, True)]

    @action(
        name="mark-test",
        label="Mark as test data",
        confirmation_message="Mark the selected listing(s) as test listings? Reports leave out "
        "everything on them.",
        add_in_detail=True,
        add_in_list=True,
    )
    async def mark_test(self, request: Request) -> RedirectResponse:
        return await _test_flag(self, request, "property", True)

    @action(name="unmark-test", label="Not test data", add_in_detail=True, add_in_list=True)
    async def unmark_test(self, request: Request) -> RedirectResponse:
        return await _test_flag(self, request, "property", False)

    def list_query(self, request: Request):
        # What the platform lists. An owner's submission is "under listing", not listed: it
        # waits in Owner Submissions until approved (its detail page still opens by id).
        return select(Property).where(platform_listing_filter())

    # Listings are created ONLY through the Listing Editor (/admin/listing/new), which applies
    # the model rules, calculated units and the consistency checks. The raw create page is
    # hidden here and redirected in AdminAuth.authenticate. Raw edit stays for admin fixes.
    can_create = False
    # header buttons: "+ New listing" (Listing Editor) and "All listings"
    list_template = "admin/property_list.html"
    can_edit = True
    can_delete = True  # guarded: refused while investors hold units; files cleaned up
    form_overrides = {
        "model": SelectField,
        "property_type": SelectField,
        "construction_status": SelectField,
    }
    # Labels + help text come from the same spec the Listing Editor renders, so the raw
    # form reads the same way for a non-technical owner.
    column_labels = {getattr(Property, f.name): f.label for f in listing_service.CORE_FIELDS} | {
        Property.slug: "Web address (slug)",
        Property.images: "Photo URLs (managed in the Listing Editor)",
        Property.content: "Structured content JSON (managed in the Listing Editor)",
        Property.fees: "Per-listing fee overrides JSON (technical)",
        Property.owner_id: "Source (owner-submitted or platform)",
        # not the Listing Editor's "Construction status" text card: the stage, for reports
        Property.construction_status: "Construction stage",
        Property.is_test: "Test listing",
    }
    form_args = {f.name: {"description": f.description} for f in listing_service.CORE_FIELDS} | {
        "model": {
            # available models only; a legacy hidden model is edited in the Listing Editor
            "choices": [
                (m, listing_service.MODEL_LABELS[m]) for m in listing_service.ENABLED_MODELS
            ],
            "description": listing_service.CORE_BY_NAME["model"].description,
        },
        "property_type": {
            "choices": list(listing_service.PROPERTY_TYPES),
            "description": listing_service.CORE_BY_NAME["property_type"].description,
        },
        "slug": {
            "description": "Auto-generated from the title; change only if you know why. "
            "Letters, digits and dashes. Example: marina-bay-residences-2br"
        },
        "approved_value": {
            "description": "The value the team approved, in USD. Leave empty until one is "
            "approved: the listing's Total value is used meanwhile, marked as not approved."
        },
        "construction_status": {
            "choices": [
                ("planned", "Planned"),
                ("under_construction", "Under construction"),
                ("completed", "Completed"),
                ("ready", "Ready"),
            ],
            "description": "Where the building stands. A new listing starts Ready (ready "
            "models) or Planned (off-plan); keep it up to date.",
        },
    }
    form_widget_args = {
        f.name: {"placeholder": f.example} for f in listing_service.CORE_FIELDS if f.example
    }
    column_formatters = {
        Property.title: lambda m, _a: _fmt_property_title(m),
        Property.owner_id: lambda m, _a: _fmt_property_source(m),
    }
    column_formatters_detail = {
        Property.title: lambda m, _a: _fmt_property_title(m),
        Property.owner_id: lambda m, _a: _fmt_property_source(m),
    }

    # Only listing content is editable by hand. Server-authoritative counters
    # (funded_amount, funding_progress, investors_count, available_units) and the
    # status (use the Approve/Reject/Close actions, which are audited) are NOT on the form;
    # `documents` is a dead legacy column (the real documents live in the documents table).
    form_columns = [
        Property.title,
        Property.subtitle,
        Property.slug,
        Property.model,
        Property.property_type,
        Property.description,
        Property.location,
        Property.country,
        Property.city,
        Property.total_value,
        Property.unit_price,
        Property.total_units,
        Property.minimum_investment,
        Property.target_yield,
        Property.expected_yield,
        Property.capital_appreciation,
        Property.total_return,
        Property.expected_completion,
        Property.spv_name,
        Property.spv_registration,
        Property.legal_structure,
        Property.images,
        Property.content,
        Property.fees,
        Property.owner_id,
        # DF-11: the project the team files this listing under. The developer is not on the
        # form: it follows the developer the listing names (app.models.listing_links).
        Property.project,
        # DF-12: who approved it and when are recorded on save; the currency is USD and is
        # not on the form (every money flow assumes it)
        Property.approved_value,
        Property.construction_status,
    ]
    column_details_exclude_list = [Property.documents]

    # Fields that define what an investor bought — frozen once anyone holds units.
    _LOCKED_WITH_POSITIONS = ("unit_price", "total_units")

    @staticmethod
    async def _positions(prop_id: uuid.UUID) -> int:
        async with session_scope() as session:
            return await listing_service.count_positions(session, prop_id)

    @staticmethod
    def _same(a: object, b: object) -> bool:
        if a is None or b is None:
            return a is b
        try:
            return decimal.Decimal(str(a)) == decimal.Decimal(str(b))
        except (decimal.InvalidOperation, ValueError):
            return str(a) == str(b)

    async def on_model_change(
        self, data: dict, model: Property, is_created: bool, request: Request
    ) -> None:
        """Guards for hand edits (raise ValueError -> shown as a form error, nothing saved):
        valid ownership model, unique slug, and units/price frozen once investors hold units.
        While nothing is sold, available_units follows total_units (same rule as the owner API)."""
        title = str(data.get("title") or "").strip()
        if not title:
            raise ValueError("Title is required.")
        if data.get("model"):
            try:
                property_service.validate_model(
                    str(data["model"]), current=None if is_created else model.model
                )
            except AppError as exc:
                raise ValueError(exc.message) from exc
        slug = str(data.get("slug") or "").strip()
        if not slug:
            slug = (None if is_created else model.slug) or property_service.slugify(title)
        data["slug"] = slug
        async with session_scope() as session:
            clash = await session.scalar(
                select(Property.id).where(
                    Property.slug == slug, Property.id != (None if is_created else model.id)
                )
            )
        if clash is not None:
            raise ValueError(f"Slug '{slug}' is already used by another property.")
        total_units = data.get("total_units")
        if is_created:
            if total_units is not None:
                data["available_units"] = int(total_units)
            return
        positions = await self._positions(model.id)
        if positions:
            for field in self._LOCKED_WITH_POSITIONS:
                if field in data and not self._same(data[field], getattr(model, field)):
                    raise ValueError(
                        f"'{field}' is locked: {positions} investor position(s) exist on this "
                        "property. Units and unit price cannot change once investors hold units."
                    )
        elif total_units is not None and not self._same(total_units, model.total_units):
            data["available_units"] = int(total_units)
        self._approval(data, model, request)
        await self._check_project(data, model)
        # Snapshot for the audit row written after a successful save.
        request.state.property_before = {
            k: _audit_value(model, k) for k in data if hasattr(model, k)
        }

    _url_for_details_with_prop = _developer_link

    @staticmethod
    async def _check_project(data: dict, model: Property) -> None:
        """DF-11: a listing is filed only under a project of its own developer (or one with no
        developer)."""
        project_id = data.get("project")
        if not project_id:
            return
        async with session_scope() as session:
            owner = await session.scalar(
                select(Project.developer_id).where(Project.id == uuid.UUID(str(project_id)))
            )
        if owner is not None and model.developer_id is not None and owner != model.developer_id:
            raise ValueError(
                "That project belongs to another developer than the one this listing names."
            )

    @staticmethod
    def _approval(data: dict, model: Property, request: Request) -> None:
        """DF-12: an approved value records who approved it and when; clearing it clears both."""
        if "approved_value" not in data:
            return
        value = data["approved_value"]
        if value is not None:
            if not value.is_finite() or value <= 0 or value >= decimal.Decimal("1e16"):
                raise ValueError("Approved value must be more than zero, or empty.")
            value = data["approved_value"] = value.quantize(decimal.Decimal("0.01"))
        if value is None:
            data["approved_value_at"] = data["approved_value_by"] = None
        elif model.approved_value is None or not PropertyAdmin._same(value, model.approved_value):
            actor = request.session.get("admin_id")
            data["approved_value_at"] = dt.datetime.now(dt.UTC)
            data["approved_value_by"] = uuid.UUID(actor) if actor else None

    async def after_model_change(
        self, data: dict, model: Property, is_created: bool, request: Request
    ) -> None:
        before = getattr(request.state, "property_before", {}) if not is_created else {}
        after = {k: (None if v is None else str(v)) for k, v in data.items()}
        if is_created:
            changed = after
        else:
            changed = {k: v for k, v in after.items() if before.get(k) != v}
        actor = request.session.get("admin_id")
        async with session_scope() as session:
            await write_audit(
                session,
                action="property.admin_create" if is_created else "property.admin_edit",
                entity_type="property",
                entity_id=str(model.id),
                actor_id=uuid.UUID(actor) if actor else None,
                before={k: before.get(k) for k in changed} if not is_created else None,
                after=changed,
            )

    async def on_model_delete(self, model: Property, request: Request) -> None:
        """Refuse to delete a property investors hold; otherwise collect its files.

        The row delete cascades to documents/milestones in the database, but the stored
        photos, developer logo and document files used to be orphaned. Keys are collected
        here (before the row goes) and removed in ``after_model_delete`` (after the commit),
        so a failed delete never loses files.
        """
        async with session_scope() as session:
            positions = await listing_service.count_positions(session, model.id)
            if positions > 0:
                raise ValueError(
                    f"This property has {positions} investor position(s) and cannot be "
                    "deleted. Close it instead."
                )
            keys = await listing_service.collect_file_keys(session, model)
        request.state.property_delete_keys = keys
        request.state.property_delete_before = {
            "title": model.title,
            "slug": model.slug,
            "status": str(model.status),
            "files": len(keys),
        }

    async def after_model_delete(self, model: Property, request: Request) -> None:
        keys = getattr(request.state, "property_delete_keys", [])
        for key in keys:
            try:
                storage.delete(key)
            except Exception:  # noqa: BLE001 — best-effort cleanup, the row is already gone
                pass
        actor = request.session.get("admin_id")
        async with session_scope() as session:
            await write_audit(
                session,
                action="property.admin_delete",
                entity_type="property",
                entity_id=str(model.id),
                actor_id=uuid.UUID(actor) if actor else None,
                before=getattr(request.state, "property_delete_before", None),
            )

    async def _moderate(self, request: Request, what: str) -> Response:
        pks = [p for p in request.query_params.get("pks", "").split(",") if p]
        actor = request.session.get("admin_id")
        actor_uuid = uuid.UUID(actor) if actor else None
        try:
            async with session_scope() as session:
                for pk in pks:
                    await property_service.admin_moderate(
                        session,
                        actor_id=actor_uuid,
                        prop_id=uuid.UUID(pk),
                        action=what,
                    )
        except AppError as exc:  # e.g. the publish checklist: show it, change nothing
            links = "".join(
                f'<li><a href="/admin/listing/{_html.escape(pk)}">Open the listing</a></li>'
                for pk in pks
            )
            return HTMLResponse(
                '<div style="font-family:sans-serif;max-width:640px;margin:40px auto">'
                f'<h2>Nothing was changed</h2><p style="white-space:pre-line">'
                f"{_html.escape(exc.message)}</p><ul>{links}</ul></div>",
                status_code=exc.status_code,
            )
        return _back(request)

    @action(
        name="approve",
        label="Approve (→ active)",
        confirmation_message="Approve and publish the selected property?",
        add_in_detail=True,
        add_in_list=True,
    )
    async def approve(self, request: Request) -> RedirectResponse:
        return await self._moderate(request, "approve")

    @action(
        name="reject",
        label="Reject (→ draft)",
        confirmation_message="Send the selected property back to draft?",
        add_in_detail=True,
        add_in_list=True,
    )
    async def reject(self, request: Request) -> RedirectResponse:
        return await self._moderate(request, "reject")

    @action(
        name="close",
        label="Close",
        confirmation_message="Close the selected property?",
        add_in_detail=True,
        add_in_list=True,
    )
    async def close(self, request: Request) -> RedirectResponse:
        return await self._moderate(request, "close")


class ProjectAdmin(AdminOnlyModelView, model=Project):
    """A developer's projects (Control Center DF-11). Entered by the team; a listing is filed
    under one from its own form (Property -> Project). Every change is audited."""

    audits_itself = True  # writes its own audit rows (after_model_change)

    name = "Project"
    name_plural = "Projects"
    icon = "fa-solid fa-city"
    column_list = [
        Project.name,
        Project.developer,
        Project.stage,
        Project.value,
        Project.currency,
        Project.updated_at,
    ]
    column_searchable_list = [Project.name]
    column_sortable_list = [Project.name, Project.updated_at]
    column_default_sort = [(Project.name, False)]
    form_columns = [Project.developer, Project.name, Project.stage, Project.value, Project.currency]
    form_overrides = {"stage": SelectField}
    form_args = {
        "stage": {
            "choices": [
                ("planned", "Planned"),
                ("under_construction", "Under construction"),
                ("completed", "Completed"),
                ("ready", "Ready"),
            ]
        },
        "currency": {"description": "Three letters, e.g. USD.", "default": "USD"},
        "value": {"description": "The project's total value, in its currency (optional)."},
    }
    column_labels = {Project.value: "Value"}
    _url_for_details_with_prop = _developer_link
    can_create = True
    can_edit = True
    can_delete = True

    @staticmethod
    def _snapshot(model: Project) -> dict:
        return {
            "name": model.name,
            "developer_id": None if model.developer_id is None else str(model.developer_id),
            "stage": model.stage,
            "value": None if model.value is None else str(model.value),
            "currency": model.currency,
        }

    async def on_model_change(
        self, data: dict, model: Project, is_created: bool, request: Request
    ) -> None:
        name = str(data.get("name") or "").strip()
        if not name:
            raise ValueError("Name is required.")
        data["name"] = name
        currency = str(data.get("currency") or "USD").strip().upper()
        if not re.fullmatch(r"[A-Z]{3}", currency):
            raise ValueError("Currency: three letters, e.g. USD.")
        data["currency"] = currency
        value = data.get("value")
        if value is not None and (
            not value.is_finite() or value <= 0 or value >= decimal.Decimal("1e16")
        ):
            raise ValueError("Value must be more than zero (and a real amount).")
        dev = data.get("developer") or None
        async with session_scope() as session:
            clash = await session.scalar(
                select(Project.id).where(
                    func.lower(Project.name) == name.lower(),
                    Project.developer_id.is_(None)
                    if dev is None
                    else Project.developer_id == uuid.UUID(str(dev)),
                    Project.id != (None if is_created else model.id),
                )
            )
        if clash is not None:
            raise ValueError(f"This developer already has a project called “{name}”.")
        request.state.project_before = None if is_created else self._snapshot(model)

    async def after_model_change(
        self, data: dict, model: Project, is_created: bool, request: Request
    ) -> None:
        actor = request.session.get("admin_id")
        async with session_scope() as session:
            await write_audit(
                session,
                action="project.created" if is_created else "project.updated",
                entity_type="project",
                entity_id=str(model.id),
                actor_id=uuid.UUID(actor) if actor else None,
                before=getattr(request.state, "project_before", None),
                after=self._snapshot(model),
            )

    async def on_model_delete(self, model: Project, request: Request) -> None:
        request.state.project_before = self._snapshot(model)

    async def after_model_delete(self, model: Project, request: Request) -> None:
        actor = request.session.get("admin_id")
        async with session_scope() as session:
            await write_audit(
                session,
                action="project.deleted",
                entity_type="project",
                entity_id=str(model.id),
                actor_id=uuid.UUID(actor) if actor else None,
                before=getattr(request.state, "project_before", None),
            )


class PropertyMilestoneAdmin(AdminOnlyModelView, model=PropertyMilestone):
    name = "Property Milestone"
    icon = "fa-solid fa-flag-checkered"
    # Content table (Phase 15b) — editable here for hands-on correction; the same
    # rows the developer manages from the dashboard and investors read on the
    # property page. Not money, so create/edit/delete are allowed.
    column_list = [
        PropertyMilestone.property_id,
        PropertyMilestone.sort_index,
        PropertyMilestone.title,
        PropertyMilestone.status,
        PropertyMilestone.progress_pct,
        PropertyMilestone.value_index,
        PropertyMilestone.target_date,
        PropertyMilestone.completed_at,
    ]
    column_sortable_list = [PropertyMilestone.sort_index, PropertyMilestone.target_date]
    column_default_sort = [
        (PropertyMilestone.property_id, False),
        (PropertyMilestone.sort_index, False),
    ]
    form_columns = [
        PropertyMilestone.property_id,
        PropertyMilestone.title,
        PropertyMilestone.description,
        PropertyMilestone.status,
        PropertyMilestone.progress_pct,
        PropertyMilestone.value_index,
        PropertyMilestone.target_date,
        PropertyMilestone.completed_at,
        PropertyMilestone.sort_index,
    ]
    can_create = True
    can_edit = True
    can_delete = True


async def _test_flag(view, request: Request, kind: str, value: bool) -> RedirectResponse:
    """DF-02: the Mark as test data / Not test data actions (audited in the service)."""
    pks = [p for p in request.query_params.get("pks", "").split(",") if p]
    await set_test_flags(request, kind=kind, ids=pks, value=value)
    referer = request.headers.get("Referer")
    return RedirectResponse(referer or request.url_for("admin:list", identity=view.identity), 302)


class UserAdmin(AdminOnlyModelView, model=User):
    name = "User"
    icon = "fa-solid fa-user"
    column_list = [
        User.id,
        User.email,
        User.full_name,
        User.active_role,
        User.email_verified,
        User.country_of_residence,
        User.signup_source,
        User.is_test,
        User.closed_at,
        User.created_at,
    ]
    column_filters = [BooleanFilter(User.is_test, "Test account")]
    column_labels = {
        User.is_test: "Test account",
        User.closed_at: "Closed on",
        User.country_of_residence: "Country of residence",
        User.signup_source: "Signed up via",
    }
    column_searchable_list = [User.email]
    column_sortable_list = [User.email, User.created_at]
    can_create = False
    can_edit = True  # admin may flip active_role / email_verified
    can_delete = False
    # an account is closed and reopened by the two actions below (they end its sessions,
    # tell its holder and write the audit row), never by typing a date in the form
    # the country is the holder's answer (an ISO code) and the sign-up source is history:
    # neither is typed here
    form_excluded_columns = [
        User.is_test,  # the Test data actions (audited)
        User.closed_at,
        User.closed_reason,
        User.closed_by,
        User.country_of_residence,
        User.residence_asked_at,
        User.signup_source,
    ]

    async def _set_closed(self, request: Request, closed: bool) -> RedirectResponse:
        pks = [p for p in request.query_params.get("pks", "").split(",") if p]
        actor = request.session.get("admin_id")
        actor_uuid = uuid.UUID(actor) if actor else None
        async with session_scope() as session:
            for pk in pks:
                try:
                    if pk == actor:
                        continue  # nobody closes the account they are signed in with
                    if closed:
                        await account_service.close(
                            session,
                            user_id=uuid.UUID(pk),
                            reason="closed by our team",
                            actor_id=actor_uuid,
                        )
                    else:
                        await account_service.reopen(
                            session, user_id=uuid.UUID(pk), actor_id=actor_uuid
                        )
                except (AppError, ValueError):
                    continue
        return _back(request)

    @action(
        name="close-account",
        label="Close account (no sign-in)",
        confirmation_message=(
            "Close the selected account(s)? They can no longer sign in or act, their sessions "
            "end now and their holder is emailed. Nothing they hold is touched."
        ),
        add_in_detail=True,
        add_in_list=False,
    )
    async def close_account(self, request: Request) -> RedirectResponse:
        return await self._set_closed(request, True)

    @action(
        name="mark-test",
        label="Mark as test data",
        confirmation_message="Mark the selected account(s) as test accounts? Reports leave out "
        "everything they did.",
        add_in_detail=True,
        add_in_list=True,
    )
    async def mark_test(self, request: Request) -> RedirectResponse:
        return await _test_flag(self, request, "user", True)

    @action(
        name="unmark-test",
        label="Not test data",
        add_in_detail=True,
        add_in_list=True,
    )
    async def unmark_test(self, request: Request) -> RedirectResponse:
        return await _test_flag(self, request, "user", False)

    @action(
        name="reopen-account",
        label="Reopen account",
        confirmation_message=(
            "Reopen the selected account(s)? Their holder can sign in again and is emailed. "
            "For an account closed by an approved claim, only when that claim was a mistake."
        ),
        add_in_detail=True,
        add_in_list=False,
    )
    async def reopen_account(self, request: Request) -> RedirectResponse:
        return await self._set_closed(request, False)

    async def _kyc_decide(self, request: Request, approve: bool) -> RedirectResponse:
        # The User pk IS the user_id, so we can verify/reject KYC straight from here.
        pks = [p for p in request.query_params.get("pks", "").split(",") if p]
        actor = request.session.get("admin_id")
        actor_uuid = uuid.UUID(actor) if actor else None
        async with session_scope() as session:
            for pk in pks:
                try:
                    await kyc_service.admin_decide(
                        session,
                        user_id=uuid.UUID(pk),
                        approve=approve,
                        actor_id=actor_uuid,
                        reason=None,
                    )
                except AppError:
                    continue  # e.g. user without a KYC row — skip, don't fail the batch
        return _back(request)

    @action(
        name="verify_kyc",
        label="Verify KYC (→ verified)",
        confirmation_message="Mark the selected user(s) as KYC-verified?",
        add_in_detail=True,
        add_in_list=True,
    )
    async def verify_kyc(self, request: Request) -> RedirectResponse:
        return await self._kyc_decide(request, True)

    @action(
        name="reset-2fa",
        label="Reset two-factor (lost phone)",
        confirmation_message=(
            "Turn OFF two-factor authentication for the selected user(s)? Only do this after "
            "confirming the person's identity. They will be emailed and must set it up again."
        ),
        add_in_detail=True,
        add_in_list=False,
    )
    async def reset_2fa(self, request: Request) -> RedirectResponse:
        pks = [p for p in request.query_params.get("pks", "").split(",") if p]
        actor = request.session.get("admin_id")
        actor_uuid = uuid.UUID(actor) if actor else None
        async with session_scope() as session:
            for pk in pks:
                try:
                    await mfa_service.admin_reset(
                        session, user_id=uuid.UUID(pk), actor_id=actor_uuid
                    )
                except (AppError, ValueError):
                    continue
        return _back(request)

    @action(
        name="reject_kyc",
        label="Reject KYC (→ rejected)",
        confirmation_message="Reject the selected user(s)' KYC?",
        add_in_detail=True,
        add_in_list=True,
    )
    async def reject_kyc(self, request: Request) -> RedirectResponse:
        return await self._kyc_decide(request, False)


class UserRoleAdmin(AdminOnlyModelView, model=UserRole):
    name = "User Role"
    icon = "fa-solid fa-user-shield"
    column_list = [UserRole.user, UserRole.role, UserRole.created_at]
    column_labels = {UserRole.user: "User"}
    column_searchable_list = [User.email]
    can_create = True  # grant a role
    can_edit = False
    can_delete = True  # revoke a role


class KycAdmin(AdminOnlyModelView, model=KycVerification):
    name = "KYC Verification"
    icon = "fa-solid fa-id-card"
    # Show the user (email) instead of a bare user_id so rows are identifiable.
    column_list = [
        KycVerification.user,
        KycVerification.status,
        KycVerification.manual_review_required,
        KycVerification.provider,
        KycVerification.submitted_at,
        KycVerification.verified_at,
    ]
    column_labels = {KycVerification.user: "User"}
    column_searchable_list = [User.email]
    column_sortable_list = [KycVerification.status, KycVerification.submitted_at]
    can_create = False
    can_edit = True  # exception override of provider-flagged cases
    can_delete = False

    async def _decide(self, request: Request, approve: bool) -> RedirectResponse:
        pks = [p for p in request.query_params.get("pks", "").split(",") if p]
        actor = request.session.get("admin_id")
        actor_uuid = uuid.UUID(actor) if actor else None
        async with session_scope() as session:
            for pk in pks:
                kyc = await session.get(KycVerification, uuid.UUID(pk))
                if kyc is not None:
                    await kyc_service.admin_decide(
                        session,
                        user_id=kyc.user_id,
                        approve=approve,
                        actor_id=actor_uuid,
                        reason=None,
                    )
        return _back(request)

    @action(
        name="verify",
        label="Verify (→ verified)",
        confirmation_message="Mark the selected user(s) as KYC-verified?",
        add_in_detail=True,
        add_in_list=True,
    )
    async def verify(self, request: Request) -> RedirectResponse:
        return await self._decide(request, True)

    @action(
        name="reject",
        label="Reject (→ rejected)",
        confirmation_message="Reject the selected KYC verification(s)?",
        add_in_detail=True,
        add_in_list=True,
    )
    async def reject(self, request: Request) -> RedirectResponse:
        return await self._decide(request, False)


class InvestmentAdmin(AdminOnlyModelView, model=Investment):
    name = "Investment"
    icon = "fa-solid fa-coins"
    column_list = [
        Investment.user,
        Investment.property_id,
        Investment.units,
        Investment.amount,
        Investment.status,
        Investment.created_at,
    ]
    column_labels = {Investment.user: "User"}
    column_searchable_list = [User.email]
    can_create = False
    can_edit = False
    can_delete = False  # money — read-only; changes go through the audited service layer


class WalletAdmin(AdminOnlyModelView, model=Wallet):
    name = "Wallet"
    icon = "fa-solid fa-wallet"
    column_list = [
        Wallet.user,
        Wallet.balance,
        Wallet.pending_balance,
        Wallet.total_invested,
        Wallet.total_returns,
    ]
    column_labels = {Wallet.user: "User"}
    column_searchable_list = [User.email]
    can_create = False
    can_edit = False
    can_delete = False  # money — read-only


class TransactionAdmin(AdminOnlyModelView, model=Transaction):
    name = "Transaction"
    icon = "fa-solid fa-receipt"
    column_list = [
        Transaction.user,
        Transaction.type,
        Transaction.amount,
        Transaction.status,
        Transaction.source_type,
        Transaction.source_id,
        Transaction.created_at,
    ]
    column_labels = {
        Transaction.user: "User",
        Transaction.source_type: "Source",
        Transaction.source_id: "Source id",
    }
    column_searchable_list = [User.email]
    can_create = False
    can_edit = False
    can_delete = False  # ledger — append-only, read-only here


class GatewayMessageAdmin(AdminOnlyModelView, model=GatewayMessage):
    """Every Stripe / NOWPayments webhook as it arrived, and what handling it gave (DF-06)."""

    name = "Gateway Message"
    name_plural = "Gateway Messages"
    icon = "fa-solid fa-envelope-open-text"
    column_list = [
        GatewayMessage.received_at,
        GatewayMessage.provider,
        GatewayMessage.channel,
        GatewayMessage.event_key,
        GatewayMessage.outcome,
        GatewayMessage.handled_at,
    ]
    column_searchable_list = [GatewayMessage.event_key]
    column_default_sort = [(GatewayMessage.received_at, True)]
    # empty outcome: still running, or the handling ended without being saved (rolled back)
    column_labels = {GatewayMessage.outcome: "Outcome (empty: running, or not saved)"}
    can_create = False
    can_edit = False
    can_delete = False  # the record of what the gateways sent: kept as it is


class BankStatementImportAdmin(AdminOnlyModelView, model=BankStatementImport):
    """Imported statements of the platform's bank accounts (DF-07). Read-only."""

    name = "Bank Statement"
    name_plural = "Bank Statements"
    icon = "fa-solid fa-file-invoice-dollar"
    column_list = [
        BankStatementImport.imported_at,
        BankStatementImport.file_name,
        BankStatementImport.period_from,
        BankStatementImport.period_to,
        BankStatementImport.line_count,
    ]
    column_default_sort = [(BankStatementImport.imported_at, True)]
    can_create = False
    can_edit = False
    can_delete = False


class BankStatementLineAdmin(AdminOnlyModelView, model=BankStatementLine):
    """Every statement line as the bank wrote it, with its result (DF-07). Read-only."""

    name = "Bank Statement Line"
    name_plural = "Bank Statement Lines"
    icon = "fa-solid fa-list-check"
    column_list = [
        BankStatementLine.booked_on,
        BankStatementLine.amount,
        BankStatementLine.description,
        BankStatementLine.reference,
        BankStatementLine.status,
    ]
    column_searchable_list = [BankStatementLine.description, BankStatementLine.reference]
    column_default_sort = [(BankStatementLine.booked_on, True)]
    can_create = False
    can_edit = False
    can_delete = False


class ReconciliationMatchAdmin(AdminOnlyModelView, model=ReconciliationMatch):
    """Statement lines linked to deposits and withdrawals, undone ones kept (DF-07)."""

    name = "Reconciliation Match"
    name_plural = "Reconciliation Matches"
    icon = "fa-solid fa-link"
    column_list = [
        ReconciliationMatch.matched_at,
        ReconciliationMatch.target_type,
        ReconciliationMatch.target_id,
        ReconciliationMatch.amount,
        ReconciliationMatch.method,
        ReconciliationMatch.undone_at,
    ]
    column_default_sort = [(ReconciliationMatch.matched_at, True)]
    can_create = False
    can_edit = False
    can_delete = False


class PlatformSettingAdmin(AdminOnlyModelView, model=PlatformSetting):
    audits_itself = True  # writes its own audit rows (after_model_change)
    name = "Platform Setting"
    icon = "fa-solid fa-sliders"
    # The owner edits fee rates here (e.g. platform_fee_pct, management_fee_pct) —
    # the investment engine READS these, so a change takes effect with no deploy.
    column_list = [
        PlatformSetting.key,
        PlatformSetting.value,
        PlatformSetting.description,
        PlatformSetting.updated_at,
    ]
    column_searchable_list = [PlatformSetting.key]
    # the key IS the primary key: without this the create form never sends it (NOT NULL error)
    form_include_pk = True
    form_columns = [PlatformSetting.key, PlatformSetting.value, PlatformSetting.description]
    can_create = True
    can_edit = True  # change a rate
    can_delete = False

    async def on_model_change(self, data, model, is_created, request) -> None:
        # Phase 13: reject malformed/out-of-range values (no silent fallback). The
        # lp_passive_enabled flag is hard-locked to false here too.
        from app.services import settings_service

        key = (data.get("key") or getattr(model, "key", "") or "").strip()
        value = data.get("value")
        if value is None:
            value = getattr(model, "value", "")
        try:
            settings_service.validate_setting(key, str(value))
        except AppError as exc:
            raise ValueError(exc.message) from exc
        request.state.setting_before = None if is_created else getattr(model, "value", None)
        data["updated_at"] = dt.datetime.now(dt.UTC)

    async def after_model_change(self, data, model, is_created, request) -> None:
        # The assistant's switches are safety controls: every change is written to the audit
        # log with who flipped it and from what value. So is how far short of the amount due a
        # crypto purchase may arrive and still complete: a money rule.
        # Every other setting (fee rates, payout limits and switches...) is audited too (DF-21).
        key = (data.get("key") or getattr(model, "key", "") or "").strip()
        if key.startswith("assistant_"):
            action = "assistant.settings_changed"
        elif key.startswith("crypto_short_tolerance_"):
            action = "payments.settings_changed"
        else:
            action = "settings.changed"
        before = getattr(request.state, "setting_before", None)
        if not is_created and str(before) == str(data.get("value")):
            return  # saved with the same value: nothing changed
        actor = request.session.get("admin_id")
        async with session_scope() as session:
            await write_audit(
                session,
                action=action,
                entity_type="platform_setting",
                entity_id=key,
                actor_id=uuid.UUID(actor) if actor else None,
                before={"value": before},
                after={"value": data.get("value")},
                ip=request.client.host if request.client else None,
            )


class OwnershipLedgerAdmin(AdminOnlyModelView, model=OwnershipLedger):
    name = "Ownership Ledger"
    icon = "fa-solid fa-list-check"
    column_list = [
        OwnershipLedger.user_id,
        OwnershipLedger.property_id,
        OwnershipLedger.units,
        OwnershipLedger.unit_price,
        OwnershipLedger.reason,
        OwnershipLedger.source_type,
        OwnershipLedger.source_id,
        OwnershipLedger.created_at,
    ]
    column_labels = {
        OwnershipLedger.source_type: "Source",
        OwnershipLedger.source_id: "Source id",
    }
    can_create = False
    can_edit = False
    can_delete = False  # append-only — units are issued only by the audited service layer


class DistributionAdmin(AdminOnlyModelView, model=Distribution):
    name = "Distribution"
    name_plural = "Distributions"
    icon = "fa-solid fa-money-bill-trend-up"
    # Its create button opens /admin/distribution/new (AdminAuth redirect): the property by
    # name and a preview of every investor's share before the run. insert_model stays as
    # the same service call, should anything still post the raw form.
    column_list = [
        Distribution.property_id,
        Distribution.kind,
        Distribution.period_key,
        Distribution.period_start,
        Distribution.period_end,
        Distribution.gross_pool,
        Distribution.total_net,
        Distribution.total_management_fee,
        Distribution.status,
        Distribution.created_at,
    ]
    column_default_sort = [(Distribution.created_at, True)]
    form_columns = [
        Distribution.property_id,
        Distribution.kind,
        Distribution.period_key,
        Distribution.period_start,
        Distribution.period_end,
        Distribution.gross_pool,
    ]
    can_create = True
    can_edit = False
    can_delete = False

    async def insert_model(self, request: Request, data: dict):
        import decimal

        actor = request.session.get("admin_id")
        actor_uuid = uuid.UUID(actor) if actor else None
        async with session_scope() as session:
            try:
                result = await distribution_service.run_distribution(
                    session,
                    property_id=uuid.UUID(str(data["property_id"])),
                    kind=str(data.get("kind") or "rental"),
                    period_key=str(data["period_key"]),
                    period_start=data["period_start"],
                    period_end=data["period_end"],
                    gross_pool=decimal.Decimal(str(data["gross_pool"])),
                    created_by=actor_uuid,
                    idempotency_key=None,
                )
            except AppError as exc:
                # Surface a clean message in the admin form instead of a 500.
                raise ValueError(exc.message) from exc
            # expire_on_commit=False -> the fetched row stays usable after commit.
            return await session.get(Distribution, result["distribution_id"])


class DistributionItemAdmin(AdminOnlyModelView, model=DistributionItem):
    name = "Distribution Item"
    icon = "fa-solid fa-list-ol"
    column_list = [
        DistributionItem.distribution_id,
        DistributionItem.user_id,
        DistributionItem.units,
        DistributionItem.gross_amount,
        DistributionItem.management_fee,
        DistributionItem.net_amount,
        DistributionItem.created_at,
    ]
    can_create = False
    can_edit = False
    can_delete = False  # audit of who got paid what — read-only


class InvestmentCertificateAdmin(AdminOnlyModelView, model=InvestmentCertificate):
    name = "Investment Certificate"
    name_plural = "Investment Certificates"
    icon = "fa-solid fa-certificate"
    # Every certificate issued (client, 2026-10-28): its QR code opens /verify/{code} on the
    # site. Issued by the service when a holder downloads one; never typed in here.
    column_list = [
        InvestmentCertificate.number,
        InvestmentCertificate.holder_name,
        InvestmentCertificate.property_title,
        InvestmentCertificate.units,
        InvestmentCertificate.status,
        InvestmentCertificate.issued_at,
        InvestmentCertificate.verification_count,
        InvestmentCertificate.last_verified_at,
    ]
    column_details_exclude_list = [InvestmentCertificate.signature]
    column_searchable_list = [InvestmentCertificate.number, InvestmentCertificate.holder_name]
    column_sortable_list = [InvestmentCertificate.issued_at, InvestmentCertificate.status]
    column_default_sort = [(InvestmentCertificate.issued_at, True)]
    column_labels = {
        InvestmentCertificate.number: "Number",
        InvestmentCertificate.holder_name: "Holder",
        InvestmentCertificate.property_title: "Property",
        InvestmentCertificate.verification_count: "Times verified",
    }
    can_create = False
    can_edit = False
    can_delete = False

    @action(
        name="revoke_certificate",
        label="Revoke (its page shows it revoked)",
        confirmation_message=(
            "Revoke the selected certificate(s)? Their verification page will say they were "
            "revoked by Capimax PropShare. The holding is not touched: the holder's next "
            "download is a new certificate."
        ),
        add_in_detail=True,
        add_in_list=True,
    )
    async def revoke_certificate(self, request: Request) -> RedirectResponse:
        pks = [p for p in request.query_params.get("pks", "").split(",") if p]
        actor = request.session.get("admin_id")
        async with session_scope() as session:
            for pk in pks:
                await certificate_service.revoke(
                    session,
                    certificate_id=uuid.UUID(pk),
                    actor_id=uuid.UUID(actor) if actor else None,
                    reason="Withdrawn; the holder's current certificate replaces it",
                )
        return _back(request)


class WithdrawalAdmin(AdminOnlyModelView, model=Withdrawal):
    name = "Withdrawal"
    icon = "fa-solid fa-money-bill-transfer"
    column_list = [
        Withdrawal.reference,
        Withdrawal.user,
        Withdrawal.amount,
        Withdrawal.method,
        Withdrawal.status,
        Withdrawal.provider,
        Withdrawal.destination,
        Withdrawal.failure_reason,
        Withdrawal.created_at,
        Withdrawal.completed_at,
    ]
    column_labels = {
        Withdrawal.user: "User",
        Withdrawal.destination: "Pay to",
        Withdrawal.bank_account_id: "Saved bank account",
        Withdrawal.crypto_wallet_id: "Saved crypto wallet",
    }
    column_searchable_list = [User.email]
    column_sortable_list = [Withdrawal.created_at, Withdrawal.status, Withdrawal.amount]
    column_default_sort = [(Withdrawal.created_at, True)]
    can_create = False
    can_edit = False  # state changes go through the audited service layer only
    can_delete = False

    async def _decide(self, request: Request, approve: bool) -> RedirectResponse:
        pks = [p for p in request.query_params.get("pks", "").split(",") if p]
        actor = request.session.get("admin_id")
        actor_uuid = uuid.UUID(actor) if actor else None
        async with session_scope() as session:
            for pk in pks:
                try:
                    await withdrawal_service.admin_review(
                        session,
                        withdrawal_id=uuid.UUID(pk),
                        approve=approve,
                        actor_id=actor_uuid,
                        reason=None if approve else "Rejected by reviewer",
                    )
                except AppError:
                    continue  # not in pending_review — skip, don't fail the batch
        return _back(request)

    @action(
        name="approve_withdrawal",
        label="Approve (automated payout path)",
        confirmation_message="Approve the selected withdrawal(s) for the automated payout path?",
        add_in_detail=True,
        add_in_list=True,
    )
    async def approve_withdrawal(self, request: Request) -> RedirectResponse:
        return await self._decide(request, True)

    @action(
        name="mark_paid_withdrawal",
        label="Mark paid (manual payout)",
        confirmation_message=(
            "Confirm you have sent this payout by hand? This clears the hold and completes "
            "the withdrawal (the funds have already left the wallet at request time)."
        ),
        add_in_detail=True,
        add_in_list=True,
    )
    async def mark_paid_withdrawal(self, request: Request) -> RedirectResponse:
        """Manual settlement: the admin sent the money by hand (bank transfer / on-chain send)."""
        pks = [p for p in request.query_params.get("pks", "").split(",") if p]
        actor = request.session.get("admin_id")
        actor_uuid = uuid.UUID(actor) if actor else None
        async with session_scope() as session:
            for pk in pks:
                try:
                    await withdrawal_service.admin_mark_paid(
                        session, withdrawal_id=uuid.UUID(pk), actor_id=actor_uuid
                    )
                except AppError:
                    continue  # not in a payable state — skip, don't fail the batch
        return _back(request)

    @action(
        name="reject_withdrawal",
        label="Reject (→ refund wallet)",
        confirmation_message="Reject the selected withdrawal(s) and return funds to the wallet?",
        add_in_detail=True,
        add_in_list=True,
    )
    async def reject_withdrawal(self, request: Request) -> RedirectResponse:
        return await self._decide(request, False)


class PlatformBankAccountAdmin(AdminOnlyModelView, model=PlatformBankAccount):
    name = "Platform Bank Account"
    icon = "fa-solid fa-building-columns"
    # The RECEIVING accounts users transfer to for bank-transfer deposits. The owner
    # adds / edits / removes these freely; the ACTIVE ones are shown to depositing users.
    column_list = [
        PlatformBankAccount.bank_name,
        PlatformBankAccount.account_holder,
        PlatformBankAccount.iban,
        PlatformBankAccount.account_number,
        PlatformBankAccount.currency,
        PlatformBankAccount.is_active,
        PlatformBankAccount.sort_order,
    ]
    column_searchable_list = [PlatformBankAccount.bank_name, PlatformBankAccount.account_holder]
    column_default_sort = [(PlatformBankAccount.sort_order, False)]
    form_columns = [
        PlatformBankAccount.bank_name,
        PlatformBankAccount.account_holder,
        PlatformBankAccount.iban,
        PlatformBankAccount.account_number,
        PlatformBankAccount.swift_bic,
        PlatformBankAccount.currency,
        PlatformBankAccount.country,
        PlatformBankAccount.instructions,
        PlatformBankAccount.is_active,
        PlatformBankAccount.sort_order,
    ]
    can_create = True
    can_edit = True
    can_delete = True


class BankDepositClaimAdmin(AdminOnlyModelView, model=Payment):
    name = "Payment"
    name_plural = "Payments (deposits & purchases)"
    icon = "fa-solid fa-money-check-dollar"
    # Every money-in attempt: card/crypto deposits and purchases (provider stripe /
    # nowpayments, settled by webhook or by the provider lookup) and manual bank-transfer
    # CLAIMS (provider='manual_bank', confirmed by a person). Money moves only through the
    # audited service layer, never by editing a row. A card payment still 'pending' long
    # after it was made means Stripe's webhook did not reach us: "Check with Stripe" asks
    # Stripe directly and settles it the same way the webhook would (crypto: see the
    # NOWPayments dashboard — its payment id only arrives with the IPN).
    column_list = [
        Payment.user_id,
        Payment.provider,
        Payment.purpose,
        Payment.payment_method,
        Payment.amount,
        Payment.amount_captured,
        Payment.status,
        Payment.provider_payment_id,
        Payment.raw_payload,
        Payment.created_at,
    ]
    column_labels = {
        Payment.raw_payload: "Reference / account",
        Payment.user_id: "User",
        Payment.provider_payment_id: "Provider reference",
        Payment.payment_method: "Method",
        Payment.amount_captured: "Captured",
    }
    column_sortable_list = [
        Payment.created_at,
        Payment.status,
        Payment.amount,
        Payment.provider,
        Payment.purpose,
    ]
    column_searchable_list = [Payment.provider_payment_id]
    column_default_sort = [(Payment.created_at, True)]
    can_create = False
    can_edit = False  # money — credited only through the audited service layer
    can_delete = False

    @action(
        name="check_with_provider",
        label="Check with Stripe (card: settle if paid)",
        confirmation_message=(
            "Ask Stripe how the selected pending CARD payment(s) ended and settle them exactly "
            "as the webhook would (credit the wallet or confirm the units). Crypto payments, "
            "bank-transfer claims and settled payments are left untouched: check a crypto "
            "payment in the NOWPayments dashboard."
        ),
        add_in_detail=True,
        add_in_list=True,
    )
    async def check_with_provider(self, request: Request) -> RedirectResponse:
        from app.services import payment_service

        pks = [p for p in request.query_params.get("pks", "").split(",") if p]
        actor = request.session.get("admin_id")
        async with session_scope() as session:
            for pk in pks:
                payment = await session.get(Payment, uuid.UUID(pk))
                if payment is None:
                    continue
                try:
                    result = await payment_service.sync_payment(session, payment)
                except (AppError, httpx.HTTPError) as exc:
                    logger.warning(
                        "Admin %s: provider lookup for payment %s failed: %s", actor, pk, exc
                    )
                    continue
                await write_audit(
                    session,
                    action="payment.admin_check",
                    entity_type="payment",
                    entity_id=pk,
                    actor_id=uuid.UUID(actor) if actor else None,
                    after={"result": result},
                )
        return _back(request)

    @action(
        name="confirm_deposit",
        label="Confirm (→ credit wallet)",
        confirmation_message=(
            "Confirm the bank transfer arrived? This credits the user's wallet. Only a pending "
            "claim is affected."
        ),
        add_in_detail=True,
        add_in_list=True,
    )
    async def confirm_deposit(self, request: Request) -> RedirectResponse:
        pks = [p for p in request.query_params.get("pks", "").split(",") if p]
        actor = request.session.get("admin_id")
        actor_uuid = uuid.UUID(actor) if actor else None
        async with session_scope() as session:
            for pk in pks:
                try:
                    await manual_deposit_service.admin_confirm(
                        session, payment_id=uuid.UUID(pk), actor_id=actor_uuid
                    )
                except AppError:
                    continue  # not a pending bank claim — skip, don't fail the batch
        return _back(request)

    @action(
        name="reject_deposit",
        label="Reject claim",
        confirmation_message="Reject the selected bank-transfer claim(s)?",
        add_in_detail=True,
        add_in_list=True,
    )
    async def reject_deposit(self, request: Request) -> RedirectResponse:
        pks = [p for p in request.query_params.get("pks", "").split(",") if p]
        actor = request.session.get("admin_id")
        actor_uuid = uuid.UUID(actor) if actor else None
        async with session_scope() as session:
            for pk in pks:
                try:
                    await manual_deposit_service.admin_reject(
                        session,
                        payment_id=uuid.UUID(pk),
                        actor_id=actor_uuid,
                        reason="Rejected by admin",
                    )
                except AppError:
                    continue
        return _back(request)


class UserBankAccountAdmin(AdminOnlyModelView, model=UserBankAccount):
    name = "User Bank Account"
    icon = "fa-solid fa-piggy-bank"
    column_list = [
        UserBankAccount.user_id,
        UserBankAccount.account_holder,
        UserBankAccount.bank_name,
        UserBankAccount.iban,
        UserBankAccount.is_default,
        UserBankAccount.created_at,
    ]
    can_create = False
    can_edit = False
    can_delete = False


class UserCryptoWalletAdmin(AdminOnlyModelView, model=UserCryptoWallet):
    name = "User Crypto Wallet"
    icon = "fa-solid fa-wallet"
    column_list = [
        UserCryptoWallet.user_id,
        UserCryptoWallet.network,
        UserCryptoWallet.address,
        UserCryptoWallet.is_default,
        UserCryptoWallet.created_at,
    ]
    can_create = False
    can_edit = False
    can_delete = False


class SecondaryListingAdmin(AdminOnlyModelView, model=SecondaryListing):
    name = "Secondary Listing"
    icon = "fa-solid fa-tags"
    column_list = [
        SecondaryListing.seller,
        SecondaryListing.property_id,
        SecondaryListing.units_for_sale,
        SecondaryListing.units_remaining,
        SecondaryListing.price_per_unit,
        SecondaryListing.status,
        SecondaryListing.created_at,
    ]
    column_labels = {SecondaryListing.seller: "Seller"}
    column_searchable_list = [User.email]
    column_sortable_list = [SecondaryListing.created_at, SecondaryListing.status]
    column_default_sort = [(SecondaryListing.created_at, True)]
    can_create = False
    can_edit = False  # units move only through the audited service layer
    can_delete = False


class SecondaryTradeAdmin(AdminOnlyModelView, model=SecondaryTrade):
    name = "Secondary Trade"
    icon = "fa-solid fa-right-left"
    column_list = [
        SecondaryTrade.buyer,
        SecondaryTrade.seller_id,
        SecondaryTrade.property_id,
        SecondaryTrade.units,
        SecondaryTrade.gross,
        SecondaryTrade.resale_fee,
        SecondaryTrade.total_charged,
        SecondaryTrade.created_at,
    ]
    column_labels = {SecondaryTrade.buyer: "Buyer"}
    column_sortable_list = [SecondaryTrade.created_at]
    column_default_sort = [(SecondaryTrade.created_at, True)]
    can_create = False
    can_edit = False
    can_delete = False  # executed trades — append-only audit


class LpPoolTierAdmin(AdminOnlyModelView, model=LpPoolTier):
    name = "LP Pool Tier"
    icon = "fa-solid fa-layer-group"
    # PASSIVE config — admin-editable term/APY/minimum (the real, single source).
    column_list = [
        LpPoolTier.period_months,
        LpPoolTier.apy_pct,
        LpPoolTier.min_amount,
        LpPoolTier.active,
    ]
    can_create = True
    can_edit = True
    can_delete = False


class LpExitRequestAdmin(AdminOnlyModelView, model=LpExitRequest):
    name = "LP Exit Request"
    icon = "fa-solid fa-right-from-bracket"
    column_list = [
        LpExitRequest.seller,
        LpExitRequest.property_id,
        LpExitRequest.units,
        LpExitRequest.units_remaining,
        LpExitRequest.lp_price,
        LpExitRequest.seller_net,
        LpExitRequest.status,
        LpExitRequest.created_at,
    ]
    column_labels = {LpExitRequest.seller: "Seller"}
    column_searchable_list = [User.email]
    column_sortable_list = [LpExitRequest.created_at, LpExitRequest.status]
    column_default_sort = [(LpExitRequest.created_at, True)]
    can_create = False
    can_edit = False  # pricing/units move only through the audited service layer
    can_delete = False


class LpPositionAdmin(AdminOnlyModelView, model=LpPosition):
    name = "LP Position"
    icon = "fa-solid fa-droplet"
    # Append-only audit of committed LP capital; holdings live in ownership_ledger.
    column_list = [
        LpPosition.lp_user,
        LpPosition.classification,
        LpPosition.principal_amount,
        LpPosition.property_id,
        LpPosition.units,
        LpPosition.status,
        LpPosition.created_at,
    ]
    column_labels = {LpPosition.lp_user: "Liquidity Provider"}
    column_sortable_list = [LpPosition.created_at, LpPosition.classification]
    column_default_sort = [(LpPosition.created_at, True)]
    can_create = False
    can_edit = False
    can_delete = False


class ConnectAccountAdmin(AdminOnlyModelView, model=ConnectAccount):
    name = "Connect Account"
    icon = "fa-solid fa-building-columns"
    column_list = [
        ConnectAccount.user_id,
        ConnectAccount.stripe_account_id,
        ConnectAccount.payouts_enabled,
        ConnectAccount.details_submitted,
        ConnectAccount.status,
        ConnectAccount.updated_at,
    ]
    can_create = False
    can_edit = False
    can_delete = False


class FamilyGroupAdmin(AdminOnlyModelView, model=FamilyGroup):
    name = "Family Group"
    icon = "fa-solid fa-people-roof"
    column_list = [
        FamilyGroup.owner_id,
        FamilyGroup.name,
        FamilyGroup.total_returns,
        FamilyGroup.created_at,
    ]
    can_create = False
    can_edit = False
    can_delete = False


class FamilyMemberAdmin(AdminOnlyModelView, model=FamilyMember):
    name = "Family Member"
    icon = "fa-solid fa-user-group"
    column_list = [
        FamilyMember.family_group_id,
        FamilyMember.name,
        FamilyMember.relationship,
        FamilyMember.user_id,
        FamilyMember.is_verified,
        FamilyMember.allocated_units,
        FamilyMember.allocated_returns,
    ]
    can_create = False
    can_edit = False
    can_delete = False


class FamilyTransferAdmin(AdminOnlyModelView, model=FamilyTransfer):
    name = "Family Transfer"
    icon = "fa-solid fa-arrow-right-arrow-left"
    column_list = [
        FamilyTransfer.from_member_id,
        FamilyTransfer.to_member_id,
        FamilyTransfer.property_id,
        FamilyTransfer.units,
        FamilyTransfer.status,
        FamilyTransfer.created_at,
        FamilyTransfer.materialized_at,
    ]
    column_default_sort = [(FamilyTransfer.created_at, True)]
    can_create = False
    can_edit = False
    can_delete = False


class BrokerCodeAdmin(AdminOnlyModelView, model=BrokerCode):
    name = "Broker Code"
    icon = "fa-solid fa-ticket"
    column_list = [BrokerCode.broker_id, BrokerCode.code, BrokerCode.created_at]
    can_create = False
    can_edit = False
    can_delete = False


class BrokerReferralAdmin(AdminOnlyModelView, model=BrokerReferral):
    name = "Broker Referral"
    icon = "fa-solid fa-user-plus"
    column_list = [
        BrokerReferral.broker_id,
        BrokerReferral.client_id,
        BrokerReferral.code_id,
        BrokerReferral.created_at,
    ]
    column_default_sort = [(BrokerReferral.created_at, True)]
    can_create = False
    can_edit = False
    can_delete = False


class BrokerCommissionAdmin(AdminOnlyModelView, model=BrokerCommission):
    name = "Broker Commission"
    icon = "fa-solid fa-hand-holding-dollar"
    column_list = [
        BrokerCommission.broker_id,
        BrokerCommission.client_id,
        BrokerCommission.revenue_event_type,
        BrokerCommission.revenue_amount,
        BrokerCommission.commission_rate,
        BrokerCommission.commission_amount,
        BrokerCommission.status,
        BrokerCommission.paid_at,
        BrokerCommission.created_at,
    ]
    column_filters = [
        StaticValuesFilter(
            BrokerCommission.status, [(s, s) for s in ("accrued", "approved", "paid")], "Status"
        )
    ]
    column_default_sort = [(BrokerCommission.created_at, True)]
    can_create = False
    can_edit = False
    can_delete = False


class NotificationPreferenceAdmin(AdminOnlyModelView, model=NotificationPreference):
    name = "Notification Preference"
    icon = "fa-solid fa-sliders"
    column_list = [
        NotificationPreference.user_id,
        NotificationPreference.email_investment_updates,
        NotificationPreference.email_returns,
        NotificationPreference.email_security_alerts,
        NotificationPreference.email_new_properties,
        NotificationPreference.email_announcements,
    ]
    can_create = False
    can_edit = False
    can_delete = False


class SavedPaymentMethodAdmin(AdminOnlyModelView, model=SavedPaymentMethod):
    name = "Saved Payment Method"
    icon = "fa-solid fa-credit-card"
    # PCI-safe: tokens + safe display metadata only (never card data). Read-only here —
    # add/remove flows through the audited service so Stripe stays in sync.
    column_list = [
        SavedPaymentMethod.user_id,
        SavedPaymentMethod.type,
        SavedPaymentMethod.brand,
        SavedPaymentMethod.last4,
        SavedPaymentMethod.exp_month,
        SavedPaymentMethod.exp_year,
        SavedPaymentMethod.is_default,
        SavedPaymentMethod.created_at,
    ]
    column_default_sort = [(SavedPaymentMethod.created_at, True)]
    can_create = False
    can_edit = False
    can_delete = False


class PaymentCustomerAdmin(AdminOnlyModelView, model=PaymentCustomer):
    name = "Payment Customer"
    icon = "fa-solid fa-id-card-clip"
    column_list = [
        PaymentCustomer.user_id,
        PaymentCustomer.provider,
        PaymentCustomer.customer_id,
        PaymentCustomer.created_at,
    ]
    can_create = False
    can_edit = False
    can_delete = False


class EstateBeneficiaryAdmin(AdminOnlyModelView, model=EstateBeneficiary):
    name = "Estate Beneficiary"
    icon = "fa-solid fa-people-arrows"
    column_list = [
        EstateBeneficiary.owner_id,
        EstateBeneficiary.full_name,
        EstateBeneficiary.relationship,
        EstateBeneficiary.allocation_pct,
        EstateBeneficiary.status,
        EstateBeneficiary.beneficiary_user_id,
        # the number on the person's certificate (what a claim is matched by), and its version
        EstateBeneficiary.certificate_no,
        EstateBeneficiary.version,
        EstateBeneficiary.created_at,
    ]
    column_searchable_list = [EstateBeneficiary.full_name, EstateBeneficiary.certificate_no]
    can_create = False
    can_edit = False
    can_delete = False


class EstateEventAdmin(AdminOnlyModelView, model=EstateEvent):
    name = "Estate Event (Death)"
    icon = "fa-solid fa-file-shield"
    # Audit of admin-verified deaths + execution status (manual-admin only).
    column_list = [
        EstateEvent.subject_user_id,
        EstateEvent.status,
        EstateEvent.reason,
        EstateEvent.date_of_death,
        EstateEvent.claim_id,
        EstateEvent.death_certificate_document_id,
        EstateEvent.verified_by,
        EstateEvent.verified_at,
        EstateEvent.executed_at,
    ]
    column_default_sort = [(EstateEvent.created_at, True)]
    can_create = False
    can_edit = False
    can_delete = False


class EstateTransferAdmin(AdminOnlyModelView, model=EstateTransfer):
    name = "Estate Transfer"
    icon = "fa-solid fa-right-left"
    column_list = [
        EstateTransfer.estate_event_id,
        EstateTransfer.beneficiary_id,
        EstateTransfer.property_id,
        EstateTransfer.units,
        EstateTransfer.status,
        EstateTransfer.materialized_at,
        EstateTransfer.created_at,
    ]
    can_create = False
    can_edit = False
    can_delete = False


class ScheduledGiftAdmin(AdminOnlyModelView, model=ScheduledGift):
    name = "Scheduled Gift"
    icon = "fa-solid fa-gift"
    # Inter-vivos gifts (Group 5) — append-only-ish audit of scheduled/executed transfers.
    column_list = [
        ScheduledGift.giver_id,
        ScheduledGift.recipient_name,
        ScheduledGift.recipient_user_id,
        ScheduledGift.asset_type,
        ScheduledGift.units,
        ScheduledGift.amount,
        ScheduledGift.scheduled_for,
        ScheduledGift.recurring,
        ScheduledGift.status,
        ScheduledGift.failure_reason,
    ]
    column_default_sort = [(ScheduledGift.scheduled_for, True)]
    can_create = False
    can_edit = False
    can_delete = False


class InstallmentPlanAdmin(AdminOnlyModelView, model=InstallmentPlan):
    name = "Installment Plan"
    icon = "fa-solid fa-calendar-days"
    column_list = [
        InstallmentPlan.investor_id,
        InstallmentPlan.property_id,
        InstallmentPlan.units_total,
        InstallmentPlan.vested_units,
        InstallmentPlan.down_payment_pct,
        InstallmentPlan.duration_months,
        InstallmentPlan.fee_rate,
        InstallmentPlan.status,
        InstallmentPlan.created_at,
        InstallmentPlan.completed_at,
    ]
    column_default_sort = [(InstallmentPlan.created_at, True)]
    can_create = False
    can_edit = False
    can_delete = False


class InstallmentPaymentAdmin(AdminOnlyModelView, model=InstallmentPayment):
    name = "Installment Payment"
    icon = "fa-solid fa-money-check-dollar"
    column_list = [
        InstallmentPayment.plan_id,
        InstallmentPayment.seq,
        InstallmentPayment.kind,
        InstallmentPayment.due_date,
        InstallmentPayment.total_amount,
        InstallmentPayment.vest_units,
        InstallmentPayment.status,
        InstallmentPayment.paid_at,
    ]
    column_default_sort = [(InstallmentPayment.due_date, False)]
    can_create = False
    can_edit = False
    can_delete = False


class DocumentAdmin(AdminOnlyModelView, model=Document):
    audits_itself = True  # on_model_delete writes document.deleted
    name = "Document"
    icon = "fa-solid fa-file-lines"
    # Property/user documents (storage seam). Read-only here — files live in the
    # storage provider; uploads go through the audited service/route.
    column_list = [
        Document.property_id,
        Document.user_id,
        Document.title,
        Document.type,
        Document.file_url,
        Document.created_at,
    ]
    column_default_sort = [(Document.created_at, True)]
    can_create = False
    can_edit = False
    can_delete = True  # allow removing a stale/incorrect document row

    async def on_model_delete(self, model: Document, request: Request) -> None:
        """Deleting the row must also delete the stored file (it used to orphan it)."""
        actor = request.session.get("admin_id")
        async with session_scope() as session:
            await write_audit(
                session,
                action="document.deleted",
                entity_type="document",
                entity_id=str(model.id),
                actor_id=uuid.UUID(actor) if actor else None,
                before={"title": model.title, "key": model.file_url},
            )
        storage.delete(model.file_url)


class DeveloperUpdateAdmin(AdminOnlyModelView, model=DeveloperUpdate):
    name = "Investor Update"
    icon = "fa-solid fa-bullhorn"
    # Sent investor communications (Phase 15c) — append-only audit of what went out.
    column_list = [
        DeveloperUpdate.property_id,
        DeveloperUpdate.subject,
        DeveloperUpdate.recipient_count,
        DeveloperUpdate.created_by,
        DeveloperUpdate.created_at,
    ]
    column_default_sort = [(DeveloperUpdate.created_at, True)]
    can_create = False
    can_edit = False
    can_delete = False


class DeveloperUpdateRecipientAdmin(AdminOnlyModelView, model=DeveloperUpdateRecipient):
    name = "Investor Update Recipient"
    icon = "fa-solid fa-users-line"
    column_list = [
        DeveloperUpdateRecipient.update_id,
        DeveloperUpdateRecipient.user_id,
        DeveloperUpdateRecipient.notification_id,
        DeveloperUpdateRecipient.created_at,
    ]
    can_create = False
    can_edit = False
    can_delete = False


class EmailOutboxAdmin(AdminOnlyModelView, model=EmailOutbox):
    name = "Email Outbox"
    icon = "fa-solid fa-envelope"
    column_list = [
        EmailOutbox.to_email,
        EmailOutbox.category,
        EmailOutbox.subject,
        EmailOutbox.status,
        EmailOutbox.attempts,
        EmailOutbox.created_at,
        EmailOutbox.sent_at,
    ]
    column_default_sort = [(EmailOutbox.created_at, True)]
    can_create = False
    can_edit = False
    can_delete = False


# Single source of truth lives in document_service (validated server-side on every upload).
_DOC_CATEGORIES = list(document_service.DOC_CATEGORIES)

_UPLOAD_PAGE = """<!doctype html><html><head><meta charset="utf-8">
<title>Upload Document - Capimax Admin</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
 body{{font-family:-apple-system,Segoe UI,Roboto,Arial,sans-serif;
   background:#f4f5f3;margin:0;padding:32px;color:#23302a}}
 .card{{max-width:560px;margin:0 auto;background:#fff;border:1px solid #e8e6e1;
   border-radius:14px;padding:28px 32px;box-shadow:0 6px 22px rgba(20,40,30,.06)}}
 h1{{font-size:20px;margin:0 0 4px}}
 p.sub{{color:#6b726c;margin:0 0 20px;font-size:14px}}
 label{{display:block;font-weight:600;font-size:13px;margin:14px 0 5px}}
 input,select{{width:100%;box-sizing:border-box;padding:10px 12px;
   border:1px solid #d9dcd8;border-radius:8px;font-size:14px}}
 button{{margin-top:22px;width:100%;padding:12px;border:0;border-radius:9px;
   background:#198653;color:#fff;font-weight:600;font-size:15px;cursor:pointer}}
 a.back{{display:inline-block;margin-top:16px;color:#198653;
   font-size:13px;text-decoration:none}}
 .ok{{background:#e7f5ec;border:1px solid #b7e0c6;color:#0f6e4e;padding:10px 12px;
   border-radius:8px;margin-bottom:16px;font-size:14px}}
 .err{{background:#fdeaea;border:1px solid #f2c2c2;color:#b00;padding:10px 12px;
   border-radius:8px;margin-bottom:16px;font-size:14px}}
</style></head><body>
<div class="card">
 <h1>Upload Property Document</h1>
 <p class="sub">Add SPV papers, valuations, agreements, insurance, audit reports, etc. for
   any property. It appears in the investor Documents Center and on the public property page.</p>
 {message}
 <form method="post" enctype="multipart/form-data">
  <label>Property</label>
  <select name="property_id" required>{options}</select>
  <label>Document title</label>
  <input name="title" placeholder="e.g. SPV Shareholders Agreement" required>
  <label>Category</label>
  <select name="doc_type">{cats}</select>
  <label>File</label>
  <input type="file" name="file" required>
  <button type="submit">Upload document</button>
 </form>
 <a class="back" href="/admin">&larr; Back to admin</a>
</div></body></html>"""


class TwoFactorView(BaseView):
    """Second sign-in step for panel users with two-factor authentication on."""

    name = "Two-factor sign-in"
    icon = "fa-solid fa-shield-halved"

    def is_visible(self, request: Request) -> bool:
        return False

    def is_accessible(self, request: Request) -> bool:
        return bool(request.session.get("admin_id"))

    @expose("/two-factor", methods=["GET", "POST"])
    async def two_factor(self, request: Request):
        actor = request.session.get("admin_id")
        if not actor:
            return RedirectResponse("/admin/login", status_code=302)
        if not request.session.get("admin_mfa_pending"):
            return RedirectResponse("/admin/", status_code=302)
        error = ""
        if request.method == "POST":
            form = await request.form()
            code = str(form.get("code") or "").strip()
            # A plain session (not session_scope): the service commits the failure counter
            # itself before raising, so a wrong code still counts toward the lockout.
            async with get_sessionmaker()() as session:
                user = await session.get(User, uuid.UUID(actor))
                if user is None:
                    return RedirectResponse("/admin/logout", status_code=302)
                try:
                    await mfa_service.verify_second_factor(session, user, code)
                    await session.commit()
                except AppError as exc:
                    await session.rollback()
                    error = exc.message
            await audit_second_factor(request, ok=not error)
            if not error:
                request.session["admin_mfa_pending"] = False
                must_change = request.session.get("admin_must_change")
                nxt = "/admin/change-password" if must_change else "/admin/"
                return RedirectResponse(nxt, status_code=303)
        page = TWO_FACTOR_PAGE.replace(
            "__ERR__", f'<div class="err">{_html.escape(error)}</div>' if error else ""
        )
        return HTMLResponse(page, status_code=400 if error else 200)


class PasswordChangeView(BaseView):
    """Change the signed-in panel user's password. Mandatory (nothing else opens) while the
    account still carries a staff-issued one-time password."""

    name = "Change password"
    icon = "fa-solid fa-key"

    def is_visible(self, request: Request) -> bool:
        return bool(request.session.get("admin_id"))

    def is_accessible(self, request: Request) -> bool:
        return bool(request.session.get("admin_id"))

    @expose("/change-password", methods=["GET", "POST"])
    async def change(self, request: Request):
        actor = request.session.get("admin_id")
        if not actor:
            return RedirectResponse("/admin/login", status_code=302)
        forced = bool(request.session.get("admin_must_change"))
        error = ""
        if request.method == "POST":
            form = await request.form()
            new = str(form.get("new_password") or "")
            try:
                if new != str(form.get("confirm_password") or ""):
                    raise ValueError("Repeat new password: the two new passwords do not match.")
                async with session_scope() as session:
                    user = await session.get(User, uuid.UUID(actor))
                    if user is None:
                        return RedirectResponse("/admin/logout", status_code=302)
                    await auth_service.force_change_password(
                        session,
                        user=user,
                        current_password=str(form.get("current_password") or ""),
                        new_password=new,
                    )
                request.session["admin_must_change"] = False
                return RedirectResponse("/admin/", status_code=303)
            except (AppError, ValueError) as exc:
                error = getattr(exc, "message", None) or str(exc)
        lead = (
            "You signed in with a one-time password. Choose your own now — the one-time "
            "password stops working immediately."
            if forced
            else "Enter your current password, then the new one."
        )
        page = PW_PAGE.replace("__LEAD__", _html.escape(lead)).replace(
            "__ERR__", f'<div class="err">{_html.escape(error)}</div>' if error else ""
        )
        return HTMLResponse(page, status_code=400 if error else 200)


class DocumentUploadView(BaseView):
    """Upload a property document (SPV, valuation, agreement, insurance, audit, …) for ANY
    property, straight from the admin panel — no owner account needed. Admin-gated like the
    rest of /admin; the file lands in the storage seam via the audited service layer."""

    name = "Upload Document"
    icon = "fa-solid fa-file-arrow-up"

    def is_visible(self, request: Request) -> bool:
        return self.is_accessible(request)

    def is_accessible(self, request: Request) -> bool:
        return bool(request.session.get("admin_id")) and is_full_admin(request)

    @expose("/upload-document", methods=["GET", "POST"])
    async def upload(self, request: Request):
        if not request.session.get("admin_id"):
            return RedirectResponse("/admin/login", status_code=302)
        if not is_full_admin(request):
            return HTMLResponse("Forbidden", status_code=403)
        message = ""
        if request.method == "POST":
            form = await request.form()
            prop_id = str(form.get("property_id") or "").strip()
            title = str(form.get("title") or "").strip()
            doc_type = str(form.get("doc_type") or "other").strip()
            upload = form.get("file")
            try:
                if not prop_id or not title or upload is None or not hasattr(upload, "read"):
                    raise ValueError("Property, title and a file are all required.")
                data = await upload.read()
                # size cap + allow-list + category are enforced inside the service (same
                # rules as the owner API) — AppError is rendered as the form error below.
                async with session_scope() as session:
                    await document_service.admin_create_property_document(
                        session,
                        prop_id=uuid.UUID(prop_id),
                        title=title,
                        doc_type=doc_type,
                        filename=getattr(upload, "filename", "file") or "file",
                        data=data,
                    )
                message = (
                    f'<div class="ok">Uploaded <b>{_html.escape(title)}</b> '
                    f"({_html.escape(doc_type)}).</div>"
                )
            except (ValueError, AppError) as exc:
                msg = getattr(exc, "message", None) or str(exc)
                message = f'<div class="err">Upload failed: {_html.escape(msg)}</div>'

        async with session_scope() as session:
            rows = (
                await session.execute(select(Property.id, Property.title).order_by(Property.title))
            ).all()
        options = "".join(
            f'<option value="{r[0]}">{_html.escape(r[1] or str(r[0]))}</option>' for r in rows
        )
        cats = "".join(
            f'<option value="{v}">{_html.escape(label)}</option>' for v, label in _DOC_CATEGORIES
        )
        return HTMLResponse(_UPLOAD_PAGE.format(message=message, options=options, cats=cats))


def _fmt_application_list(model, _attr) -> str:
    app = getattr(model, "application", None) or {}
    nf = len(app.get("fields", {}) or {})
    nd = len(app.get("documents", []) or [])
    return f"{nf} fields · {nd} docs" if (nf or nd) else "—"


def _fmt_application_detail(model, _attr) -> Markup:
    app = getattr(model, "application", None) or {}
    fields = app.get("fields", {}) or {}
    docs = app.get("documents", []) or []
    parts: list[str] = []
    if fields:
        parts.append("<b>Application fields</b><ul style='margin:4px 0 12px'>")
        for k, v in fields.items():
            parts.append(f"<li>{_html.escape(str(k))}: <b>{_html.escape(str(v))}</b></li>")
        parts.append("</ul>")
    if docs:
        parts.append("<b>Documents</b><ul style='margin:4px 0'>")
        for i, d in enumerate(docs):
            label = _html.escape(str(d.get("label") or d.get("filename") or f"Document {i + 1}"))
            href = f"/admin/role-application-doc?req={model.id}&i={i}"
            parts.append(f'<li><a href="{href}" target="_blank">{label}</a></li>')
        parts.append("</ul>")
    return Markup("".join(parts) or "—")


class RoleGrantRequestAdmin(AdminOnlyModelView, model=RoleGrantRequest):
    name = "Role Application"
    name_plural = "Role Applications"
    icon = "fa-solid fa-user-shield"
    # Broker / Liquidity-Provider activation requests (Task 12) — the applicant's join-form
    # data + documents. Approving GRANTS the role (auto-activation).
    column_list = [
        RoleGrantRequest.user_id,
        RoleGrantRequest.role,
        RoleGrantRequest.status,
        RoleGrantRequest.application,
        RoleGrantRequest.created_at,
        RoleGrantRequest.decided_at,
    ]
    column_labels = {
        RoleGrantRequest.user_id: "User ID",
        RoleGrantRequest.application: "Application",
    }
    column_default_sort = [(RoleGrantRequest.created_at, True)]
    column_formatters = {RoleGrantRequest.application: _fmt_application_list}
    column_formatters_detail = {RoleGrantRequest.application: _fmt_application_detail}
    can_create = False
    can_edit = False
    can_delete = False

    async def _decide(self, request: Request, approve: bool) -> RedirectResponse:
        pks = [p for p in request.query_params.get("pks", "").split(",") if p]
        actor = request.session.get("admin_id")
        actor_uuid = uuid.UUID(actor) if actor else None
        async with session_scope() as session:
            for pk in pks:
                try:
                    await auth_service.decide_role_request(
                        session, request_id=uuid.UUID(pk), approve=approve, actor_id=actor_uuid
                    )
                except AppError:
                    pass  # already decided / not found — skip, best-effort batch
        return _back(request)

    @action(
        name="approve_role",
        label="Approve (grant role)",
        confirmation_message="Approve and grant the role to the selected applicant(s)?",
        add_in_detail=True,
        add_in_list=True,
    )
    async def approve_role(self, request: Request) -> RedirectResponse:
        return await self._decide(request, True)

    @action(
        name="reject_role",
        label="Reject",
        confirmation_message="Reject the selected role application(s)?",
        add_in_detail=True,
        add_in_list=True,
    )
    async def reject_role(self, request: Request) -> RedirectResponse:
        return await self._decide(request, False)


class RoleDocView(BaseView):
    """Session-authed download of a role-application document (linked from the detail view).
    Hidden from the sidebar — it's a link target, not a menu item."""

    name = "Role Application Document"

    def is_visible(self, request: Request) -> bool:
        return False

    def is_accessible(self, request: Request) -> bool:
        return bool(request.session.get("admin_id")) and is_full_admin(request)

    @expose("/role-application-doc", methods=["GET"])
    async def download(self, request: Request):
        if not request.session.get("admin_id"):
            return RedirectResponse("/admin/login", status_code=302)
        if not is_full_admin(request):
            return HTMLResponse("Forbidden", status_code=403)
        try:
            rid = uuid.UUID(request.query_params.get("req", ""))
            i = int(request.query_params.get("i", "0"))
        except (ValueError, TypeError):
            return HTMLResponse("Bad request", status_code=400)
        async with session_scope() as session:
            req = await session.get(RoleGrantRequest, rid)
            docs = (req.application or {}).get("documents", []) if req else []
        if not docs or i < 0 or i >= len(docs):
            return HTMLResponse("Not found", status_code=404)
        doc = docs[i]
        try:
            data = storage.load(doc["key"])
        except Exception:  # noqa: BLE001 — any storage error → not found
            return HTMLResponse("File missing", status_code=404)
        filename = doc.get("filename") or "document"
        await audit_read(
            request,
            kind="role_application",
            entity_id=rid,
            detail={"document": i, "filename": filename},
        )
        return Response(
            content=data,
            media_type=doc.get("content_type") or "application/octet-stream",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )


def setup_admin(app) -> Admin:
    backend = AdminAuth(secret_key=get_settings().jwt_secret)
    admin = Admin(
        app,
        engine=get_engine(),
        authentication_backend=backend,
        base_url="/admin",
        title="Capimax Admin",
        # absolute path: our template overrides must load whatever the server's working dir is
        templates_dir=str(ADMIN_TEMPLATES_DIR),
    )
    for view in (
        PropertyAdmin,
        ProjectAdmin,
        PropertyMilestoneAdmin,
        UserAdmin,
        UserRoleAdmin,
        RoleGrantRequestAdmin,
        KycAdmin,
        InvestmentAdmin,
        WalletAdmin,
        TransactionAdmin,
        GatewayMessageAdmin,
        BankStatementImportAdmin,
        BankStatementLineAdmin,
        ReconciliationMatchAdmin,
        PlatformSettingAdmin,
        OwnershipLedgerAdmin,
        DistributionAdmin,
        DistributionItemAdmin,
        WithdrawalAdmin,
        InvestmentCertificateAdmin,
        PlatformBankAccountAdmin,
        BankDepositClaimAdmin,
        UserBankAccountAdmin,
        UserCryptoWalletAdmin,
        ConnectAccountAdmin,
        SecondaryListingAdmin,
        SecondaryTradeAdmin,
        LpPoolTierAdmin,
        LpExitRequestAdmin,
        LpPositionAdmin,
        FamilyGroupAdmin,
        FamilyMemberAdmin,
        FamilyTransferAdmin,
        BrokerCodeAdmin,
        BrokerReferralAdmin,
        BrokerCommissionAdmin,
        NotificationPreferenceAdmin,
        EmailOutboxAdmin,
        DeveloperUpdateAdmin,
        DeveloperUpdateRecipientAdmin,
        DocumentAdmin,
        SavedPaymentMethodAdmin,
        PaymentCustomerAdmin,
        EstateBeneficiaryAdmin,
        EstateEventAdmin,
        EstateTransferAdmin,
        ScheduledGiftAdmin,
        InstallmentPlanAdmin,
        InstallmentPaymentAdmin,
        DocumentUploadView,
        ListingEditorView,
        *DEVELOPER_VIEWS,
        *CARD_VIEWS,
        *OWNER_VIEWS,
        *BROKER_LEAD_VIEWS,
        *ESTATE_VIEWS,
        *DISTRIBUTION_VIEWS,
        *WITHDRAWAL_VIEWS,
        *MESSAGE_VIEWS,
        *TRANSFER_VIEWS,
        *SUKUK_VIEWS,
        *PRICING_VIEWS,
        PasswordChangeView,
        TwoFactorView,
        RoleDocView,
        *ASSISTANT_VIEWS,
        *TEST_DATA_VIEWS,
    ):
        admin.add_view(view)
    return admin
