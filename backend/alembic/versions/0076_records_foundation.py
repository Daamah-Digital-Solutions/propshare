"""0076 — the records sections' foundation (client letter 2026-12-15, phase R0).

Three new Control Center areas, each opened per role like the others:

* ``costs``  expenses and service providers' fees
* ``tech``   technical assets, subscriptions and renewals
* ``rights`` ownership, rights and their documents

and two more rights per role and area, beside view / act / download:

* ``can_approve``  approve (an expense, a rights document); for amounts, up to the role's limit
  in ``approval_limits`` (no row or an empty limit: no ceiling)
* ``can_preview``  open an attached file on screen (downloading it is the download right)

Two new roles: Technology (acts on ``tech``) and Rights documents review (approves in
``rights``). Finance acts on ``costs`` and approves up to 5,000 USD; executive management
approves any amount.

New tables:

* ``cc_settings``      a few switches (entry and approval kept apart, renewal alert days)
* ``cc_lists``         the lists staff extend from the screen: platforms, legal entities,
                       departments, categories, payment methods, each named in English and Arabic
* ``fx_rates``         a currency's rate to USD on a date, kept by finance (no outside source)
* ``providers``        service providers (PRV-), the five the letter names to start with
* ``cc_files``         every attachment of the four sections, with its versions (DOC-)
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID

from alembic import op

revision = "0076"
down_revision = "0075"
branch_labels = None
depends_on = None

OLD_AREAS = (
    "overview",
    "reports",
    "parties",
    "properties",
    "finance",
    "after_sales",
    "compliance",
    "support",
    "audit",
    "staff",
)
NEW_AREAS = ("costs", "tech", "rights")
AREAS = OLD_AREAS + NEW_AREAS

# role -> {area: (access, export, approve)} for the new areas
GRANTS = {
    "executive": {
        "costs": ("view", True, True),
        "tech": ("view", True, False),
        "rights": ("view", True, False),
    },
    "finance": {
        "costs": ("act", True, True),
        "tech": ("view", True, False),
    },
    "auditor": {
        "costs": ("view", True, False),
        "tech": ("view", True, False),
        "rights": ("view", True, False),
    },
}
NEW_ROLES = (
    (
        "technology",
        "Technology",
        "التقنية",
        {
            "tech": ("act", True, False),
            "rights": ("view", False, False),
            "costs": ("view", False, False),
        },
    ),
    (
        "rights_review",
        "Rights documents review",
        "مراجعة مستندات الحقوق",
        {
            "rights": ("view", True, True),
            "tech": ("view", False, False),
        },
    ),
)

# kind, key, English, Arabic
LISTS = (
    ("platform", "propshare", "PropShare", "PropShare"),
    ("platform", "brx", "BRX", "BRX"),
    ("platform", "shared", "Shared", "مشترك"),
    ("entity", "operating_company", "Operating company", "الشركة المشغّلة"),
    ("department", "management", "Management", "الإدارة"),
    ("department", "finance", "Finance", "المالية"),
    ("department", "technology", "Technology", "التقنية"),
    ("department", "marketing", "Marketing", "التسويق"),
    ("department", "operations", "Operations", "العمليات"),
    ("department", "legal", "Legal", "الشؤون القانونية"),
    ("expense_category", "technology", "Technology", "التقنية"),
    ("expense_category", "marketing", "Marketing", "التسويق"),
    ("expense_category", "salaries", "Salaries", "الرواتب"),
    ("expense_category", "legal", "Legal services", "الخدمات القانونية"),
    ("expense_category", "accounting", "Accounting services", "الخدمات المحاسبية"),
    ("expense_category", "administrative", "Administrative expenses", "المصروفات الإدارية"),
    ("expense_category", "provider_fees", "Service provider fees", "رسوم مزودي الخدمات"),
    ("expense_category", "other", "Other", "أخرى"),
    ("service_category", "payments", "Payments", "المدفوعات"),
    ("service_category", "verification", "Identity verification", "التحقق من الهوية"),
    ("service_category", "bank_transfers", "Bank transfers", "التحويلات البنكية"),
    ("service_category", "tech_subscriptions", "Technical subscriptions", "الاشتراكات التقنية"),
    ("service_category", "ai", "Artificial intelligence services", "خدمات الذكاء الاصطناعي"),
    ("service_category", "software", "Software and licences", "البرامج والتراخيص"),
    ("asset_category", "domain", "Domain name", "اسم نطاق"),
    ("asset_category", "vps", "Virtual server", "خادم افتراضي"),
    ("asset_category", "hosting", "Hosting", "استضافة"),
    ("asset_category", "database", "Database", "قاعدة بيانات"),
    ("asset_category", "storage", "Storage", "تخزين"),
    ("asset_category", "backup", "Backup", "نسخ احتياطي"),
    ("asset_category", "email", "Email", "بريد إلكتروني"),
    ("asset_category", "software", "Software", "برامج"),
    ("asset_category", "development", "Development and maintenance", "البرمجة والتطوير والصيانة"),
    ("asset_category", "ai", "Artificial intelligence service", "خدمة ذكاء اصطناعي"),
    ("asset_category", "certificate", "Security certificate", "شهادة أمنية"),
    ("asset_category", "licence", "Licence", "ترخيص"),
    ("payment_method", "bank_transfer", "Bank transfer", "تحويل بنكي"),
    ("payment_method", "card", "Card", "بطاقة"),
    ("payment_method", "cash", "Cash", "نقدًا"),
    ("payment_method", "crypto", "Cryptocurrency", "عملة رقمية"),
    ("payment_method", "provider_deduction", "Deducted by the provider", "خصم من المزود"),
)

# name, services, service category key
PROVIDERS = (
    ("Sumsub", "Identity verification (KYC)", "verification"),
    ("Stripe", "Card payments and payouts", "payments"),
    ("PayPal", "Payments", "payments"),
    ("NOWPayments", "Cryptocurrency payments", "payments"),
    ("Bank transfers", "Bank transfer charges", "bank_transfers"),
)


def _ref(prefix: str, seq: str) -> sa.TextClause:
    return sa.text(f"'{prefix}-' || lpad(nextval('{seq}')::text, 6, '0')")


def _area_check(areas: tuple[str, ...]) -> str:
    return "area IN (" + ", ".join(f"'{a}'" for a in areas) + ")"


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '15s'")
    conn = op.get_bind()

    # --- the matrix: three areas, approve and preview -------------------------------------- #
    op.drop_constraint("staff_role_areas_area", "staff_role_areas", type_="check")
    op.create_check_constraint("staff_role_areas_area", "staff_role_areas", _area_check(AREAS))
    op.add_column(
        "staff_role_areas",
        sa.Column("can_approve", sa.Boolean(), nullable=False, server_default="false"),
    )
    op.add_column(
        "staff_role_areas",
        sa.Column("can_preview", sa.Boolean(), nullable=False, server_default="false"),
    )
    # approve / preview count only where the role views the area (checked in access.Staff)
    op.create_table(
        "approval_limits",
        sa.Column(
            "role_key",
            sa.Text(),
            sa.ForeignKey("staff_roles.key", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("area", sa.Text(), primary_key=True),
        # the largest total (in USD) this role approves; NULL: no ceiling
        sa.Column("max_usd", sa.Numeric(18, 2)),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("max_usd IS NULL OR max_usd >= 0", name="approval_limits_positive"),
        sa.CheckConstraint(_area_check(AREAS), name="approval_limits_area"),
    )
    op.create_table(
        "cc_settings",
        sa.Column("key", sa.Text(), primary_key=True),
        sa.Column("value", JSONB(), nullable=False),
        sa.Column("updated_by", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_table(
        "cc_lists",
        sa.Column(
            "id", UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()
        ),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("key", sa.Text()),  # the seeded entries' fixed key; NULL for added ones
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("name_ar", sa.Text(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("sort", sa.SmallInteger(), nullable=False, server_default="0"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint(
            "kind IN ('platform', 'entity', 'department', 'expense_category',"
            " 'service_category', 'asset_category', 'payment_method')",
            name="cc_lists_kind",
        ),
        sa.CheckConstraint("btrim(name) <> '' AND btrim(name_ar) <> ''", name="cc_lists_named"),
    )
    op.create_index("uq_cc_lists_name", "cc_lists", ["kind", sa.text("lower(name)")], unique=True)
    op.create_index(
        "uq_cc_lists_name_ar", "cc_lists", ["kind", sa.text("lower(name_ar)")], unique=True
    )
    op.create_index(
        "uq_cc_lists_key",
        "cc_lists",
        ["kind", "key"],
        unique=True,
        postgresql_where=sa.text("key IS NOT NULL"),
    )
    op.create_table(
        "fx_rates",
        sa.Column(
            "id", UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()
        ),
        sa.Column("currency", sa.String(3), nullable=False),
        # how many USD one unit of the currency is worth on that date
        sa.Column("rate_to_usd", sa.Numeric(18, 8), nullable=False),
        sa.Column("rate_date", sa.Date(), nullable=False),
        sa.Column("source", sa.Text()),
        sa.Column("created_by", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("currency", "rate_date", name="fx_rates_once_a_day"),
        sa.CheckConstraint("rate_to_usd > 0", name="fx_rates_positive"),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$' AND currency <> 'USD'", name="fx_rates_code"),
    )

    for seq in ("cc_provider_ref", "cc_file_ref"):
        op.execute(f"CREATE SEQUENCE {seq}")
    op.create_table(
        "providers",
        sa.Column(
            "id", UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()
        ),
        sa.Column(
            "ref",
            sa.Text(),
            nullable=False,
            unique=True,
            server_default=_ref("PRV", "cc_provider_ref"),
        ),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("services", sa.Text()),
        sa.Column("category_id", UUID(as_uuid=True), sa.ForeignKey("cc_lists.id")),
        sa.Column("account_ref", sa.Text()),  # the account or customer number with the provider
        sa.Column("platform_id", UUID(as_uuid=True), sa.ForeignKey("cc_lists.id")),
        sa.Column("entity_id", UUID(as_uuid=True), sa.ForeignKey("cc_lists.id")),
        sa.Column("contact_name", sa.Text()),
        sa.Column("contact_email", sa.Text()),
        sa.Column("contact_phone", sa.Text()),
        sa.Column("admin_url", sa.Text()),
        # the platform revenue lines this provider's cost is set against (fee report, FEE-7)
        sa.Column("revenue_kinds", JSONB(), nullable=False, server_default="[]"),
        sa.Column("notes", sa.Text()),
        sa.Column("active", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("created_by", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("btrim(name) <> ''", name="providers_named"),
    )
    op.create_index("uq_providers_name", "providers", [sa.text("lower(name)")], unique=True)
    op.create_table(
        "cc_files",
        sa.Column(
            "id", UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()
        ),
        sa.Column(
            "ref", sa.Text(), nullable=False, unique=True, server_default=_ref("DOC", "cc_file_ref")
        ),
        # which record it is attached to
        sa.Column("section", sa.Text(), nullable=False),
        sa.Column("record_id", UUID(as_uuid=True), nullable=False),
        # a payment of an expense, when the file proves it
        sa.Column("payment_id", UUID(as_uuid=True)),
        # the versions of one document share a group; the newest is current
        sa.Column("doc_group", UUID(as_uuid=True), nullable=False),
        sa.Column("version", sa.SmallInteger(), nullable=False, server_default="1"),
        sa.Column("is_current", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("doc_type", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("doc_number", sa.Text()),
        sa.Column("doc_date", sa.Date()),
        sa.Column("expires_on", sa.Date()),
        sa.Column("filename", sa.Text(), nullable=False),
        sa.Column("content_type", sa.Text(), nullable=False),
        sa.Column("size", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("storage_key", sa.Text(), nullable=False),
        # 'clean': the virus scanner passed it; 'type_checked': no scanner yet, type and content
        # were checked only
        sa.Column("scan_status", sa.Text(), nullable=False),
        # documents that need approving (rights): pending / approved / rejected; else not_needed
        sa.Column("review_status", sa.Text(), nullable=False, server_default="not_needed"),
        sa.Column(
            "reviewed_by", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL")
        ),
        sa.Column("reviewed_at", sa.DateTime(timezone=True)),
        sa.Column("review_note", sa.Text()),
        sa.Column("note", sa.Text()),
        sa.Column(
            "uploaded_by", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL")
        ),
        sa.Column(
            "uploaded_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint(
            "section IN ('expense', 'fee', 'provider', 'asset', 'renewal', 'right')",
            name="cc_files_section",
        ),
        sa.CheckConstraint("scan_status IN ('clean', 'type_checked')", name="cc_files_scan"),
        sa.CheckConstraint(
            "review_status IN ('not_needed', 'pending', 'approved', 'rejected')",
            name="cc_files_review",
        ),
        sa.UniqueConstraint("doc_group", "version", name="cc_files_version_once"),
    )
    op.create_index("ix_cc_files_record", "cc_files", ["section", "record_id"])
    op.create_index(
        "uq_cc_files_current",
        "cc_files",
        ["doc_group"],
        unique=True,
        postgresql_where=sa.text("is_current"),
    )
    # a file is kept for good: its row is never deleted (a newer version supersedes it)
    op.execute(
        """
        CREATE FUNCTION cc_files_keep() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          RAISE EXCEPTION 'cc_files rows are kept: upload a new version instead';
        END $$;
        CREATE TRIGGER cc_files_no_delete BEFORE DELETE ON cc_files
          FOR EACH ROW EXECUTE FUNCTION cc_files_keep();
        """
    )
    seed(conn)


def seed(conn) -> None:
    """Reference data: the new roles and their rights, approval limits, settings, lists and the
    five providers the letter names. Safe to run again (tests re-seed after emptying tables)."""
    # whoever opens an area may open its files on screen
    conn.execute(
        sa.text(
            "UPDATE staff_role_areas SET can_preview = (access <> 'none')"
            " WHERE area IN (" + ", ".join(f"'{a}'" for a in OLD_AREAS) + ")"
        )
    )
    sort = conn.scalar(sa.text("SELECT coalesce(max(sort), 0) FROM staff_roles"))
    for i, (key, name, name_ar, _areas) in enumerate(NEW_ROLES, start=1):
        conn.execute(
            sa.text(
                "INSERT INTO staff_roles (key, name, name_ar, sort) VALUES (:k, :n, :a, :s)"
                " ON CONFLICT (key) DO NOTHING"
            ),
            {"k": key, "n": name, "a": name_ar, "s": sort + i},
        )
    every = {key: areas for key, _n, _a, areas in NEW_ROLES} | GRANTS
    roles = [r[0] for r in conn.execute(sa.text("SELECT key FROM staff_roles")).all()]
    for role in roles:
        for area in NEW_AREAS:
            if role == "platform_admin":
                access, export, approve = "act", True, True
            else:
                access, export, approve = every.get(role, {}).get(area, ("none", False, False))
            conn.execute(
                sa.text(
                    "INSERT INTO staff_role_areas (role_key, area, access, can_export,"
                    " can_approve, can_preview) VALUES (:k, :a, :x, :e, :p, :v)"
                    " ON CONFLICT (role_key, area) DO NOTHING"
                ),
                {
                    "k": role,
                    "a": area,
                    "x": access,
                    "e": export,
                    "p": approve,
                    "v": access != "none",
                },
            )
    # the new roles see nothing of the old areas
    for key, _n, _a, _areas in NEW_ROLES:
        for area in OLD_AREAS:
            conn.execute(
                sa.text(
                    "INSERT INTO staff_role_areas (role_key, area, access) VALUES (:k, :a, 'none')"
                    " ON CONFLICT (role_key, area) DO NOTHING"
                ),
                {"k": key, "a": area},
            )
    conn.execute(
        sa.text("UPDATE staff_role_areas SET can_approve = true WHERE role_key = 'platform_admin'")
    )

    conn.execute(
        sa.text(
            "INSERT INTO approval_limits (role_key, area, max_usd) VALUES"
            " ('finance', 'costs', 5000), ('executive', 'costs', NULL)"
            " ON CONFLICT (role_key, area) DO NOTHING"
        )
    )

    conn.execute(
        sa.text(
            "INSERT INTO cc_settings (key, value) VALUES"
            " ('costs.separate_entry_approval', 'true'::jsonb),"
            " ('tech.alert_days', '[30, 15, 7]'::jsonb),"
            " ('records.last_daily_run', 'null'::jsonb)"
            " ON CONFLICT (key) DO NOTHING"
        )
    )

    for n, (kind, key, name, name_ar) in enumerate(LISTS):
        conn.execute(
            sa.text(
                "INSERT INTO cc_lists (kind, key, name, name_ar, sort)"
                " VALUES (:kind, :key, :n, :a, :s) ON CONFLICT DO NOTHING"
            ),
            {"kind": kind, "key": key, "n": name, "a": name_ar, "s": n},
        )

    for name, services, cat in PROVIDERS:
        conn.execute(
            sa.text(
                "INSERT INTO providers (name, services, category_id, platform_id, entity_id)"
                " SELECT :n, :s,"
                " (SELECT id FROM cc_lists WHERE kind = 'service_category' AND key = :c),"
                " (SELECT id FROM cc_lists WHERE kind = 'platform' AND key = 'propshare'),"
                " (SELECT id FROM cc_lists WHERE kind = 'entity' AND key = 'operating_company')"
                " ON CONFLICT DO NOTHING"
            ),
            {"n": name, "s": services, "c": cat},
        )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS cc_files_no_delete ON cc_files")
    op.execute("DROP FUNCTION IF EXISTS cc_files_keep()")
    op.drop_table("cc_files")
    op.drop_table("providers")
    op.drop_table("fx_rates")
    op.drop_table("cc_lists")
    op.drop_table("cc_settings")
    op.drop_table("approval_limits")
    for seq in ("cc_provider_ref", "cc_file_ref"):
        op.execute(f"DROP SEQUENCE IF EXISTS {seq}")
    op.execute(
        "DELETE FROM staff_role_areas WHERE area IN ("
        + ", ".join(f"'{a}'" for a in NEW_AREAS)
        + ")"
    )
    op.execute("DELETE FROM staff_members WHERE role_key IN ('technology', 'rights_review')")
    op.execute("DELETE FROM staff_role_areas WHERE role_key IN ('technology', 'rights_review')")
    op.execute("DELETE FROM staff_roles WHERE key IN ('technology', 'rights_review')")
    op.drop_column("staff_role_areas", "can_preview")
    op.drop_column("staff_role_areas", "can_approve")
    op.drop_constraint("staff_role_areas_area", "staff_role_areas", type_="check")
    op.create_check_constraint("staff_role_areas_area", "staff_role_areas", _area_check(OLD_AREAS))
