"""0066 — staff roles and their rights in the Control Center (DF-18, client answer Q-03).

Three tables, so the matrix is data and can be changed from the Control Center (S-54), not code:

* ``staff_roles``       the eight approved roles, and which kinds of data each sees unmasked
                        (personal details, bank details, identity documents)
* ``staff_role_areas``  per role and area: ``none`` / ``view`` / ``act``, and whether it may
                        download from that area
* ``staff_members``     who holds which role, granted by whom and when

The platform admin role is not granted here: whoever holds the platform's ``admin`` role is the
platform admin (one source, nothing to keep in step), so ``staff_members`` refuses it. There is
no second approver anywhere (client answer Q-04).

``refresh_tokens.mfa_at``: when a session passed the second sign-in step. The Control Center
asks for a session that passed it, not only an account that has it on: a session opened before
two-factor sign-in was turned on never counts (it carries over when the session is refreshed).
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0066"
down_revision = "0065"
branch_labels = None
depends_on = None

AREAS = (
    "overview",  # executive dashboard and its numbers
    "reports",  # report centre and funding pack
    "parties",  # investor, owner, broker and provider files
    "properties",  # listings, projects, developers, owners
    "finance",  # payments, wallets, withdrawals, reconciliation, revenue, commissions
    "after_sales",  # installments, certificates, transfers, secondary and LP markets
    "compliance",  # verification status and documents
    "support",  # tickets and operational cases
    "audit",  # the audit log
    "staff",  # roles and rights
)

# key, English name, Arabic name, sees personal / bank / documents, {area: (access, export)}
ROLES = (
    (
        "platform_admin",
        "Platform admin",
        "مدير المنصة",
        True,
        True,
        True,
        {a: ("act", True) for a in AREAS},
    ),
    (
        "executive",
        "Executive management",
        "الإدارة التنفيذية",
        False,
        False,
        False,
        {"overview": ("view", True), "reports": ("view", True)},
    ),
    (
        "finance",
        "Finance",
        "المالية",
        True,
        True,
        False,
        {"finance": ("act", True), "parties": ("view", False)},
    ),
    (
        "compliance",
        "Compliance and verification",
        "الامتثال والتحقق",
        True,
        False,
        True,
        {"compliance": ("act", True), "parties": ("view", False), "audit": ("view", False)},
    ),
    (
        "after_sales",
        "After-sales operations",
        "عمليات ما بعد البيع",
        True,
        False,
        False,
        {"after_sales": ("act", True), "parties": ("view", False), "support": ("view", False)},
    ),
    (
        "customer_service",
        "Customer service",
        "خدمة العملاء",
        True,
        False,
        False,
        {"support": ("act", True), "parties": ("view", False)},
    ),
    (
        "listings",
        "Properties and listings",
        "العقارات والإدراج",
        True,
        False,
        False,
        {"properties": ("act", True)},
    ),
    (
        "auditor",
        "Reviewer / auditor",
        "المراجع / المدقق",
        True,
        True,
        True,
        {a: ("view", True) for a in AREAS},
    ),
)


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '15s'")
    op.create_table(
        "staff_roles",
        sa.Column("key", sa.Text(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("name_ar", sa.Text(), nullable=False),
        sa.Column("sort", sa.SmallInteger(), nullable=False),
        sa.Column("sees_personal", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("sees_bank", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("sees_documents", sa.Boolean(), nullable=False, server_default="false"),
        # the platform admin's rights are fixed: it manages the others
        sa.Column("locked", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_table(
        "staff_role_areas",
        sa.Column(
            "role_key",
            sa.Text(),
            sa.ForeignKey("staff_roles.key", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("area", sa.Text(), primary_key=True),
        sa.Column("access", sa.Text(), nullable=False),
        sa.Column("can_export", sa.Boolean(), nullable=False, server_default="false"),
        sa.CheckConstraint("access IN ('none', 'view', 'act')", name="staff_role_areas_access"),
        sa.CheckConstraint("access <> 'none' OR NOT can_export", name="staff_role_areas_export"),
        sa.CheckConstraint(
            "area IN (" + ", ".join(f"'{a}'" for a in AREAS) + ")", name="staff_role_areas_area"
        ),
        # giving roles and changing rights is the platform admin's alone (no self-widening)
        sa.CheckConstraint(
            "area <> 'staff' OR access <> 'act' OR role_key = 'platform_admin'",
            name="staff_role_areas_staff_act",
        ),
    )
    op.create_table(
        "staff_members",
        sa.Column("id", sa.UUID(), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column(
            "user_id",
            sa.UUID(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "role_key",
            sa.Text(),
            # a role with people in it cannot be deleted by accident (their grants would go)
            sa.ForeignKey("staff_roles.key", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("granted_by", sa.UUID(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("user_id", "role_key", name="staff_members_once"),
        sa.CheckConstraint("role_key <> 'platform_admin'", name="staff_members_not_admin"),
    )
    op.create_index("ix_staff_members_role", "staff_members", ["role_key"])
    op.add_column("refresh_tokens", sa.Column("mfa_at", sa.DateTime(timezone=True)))
    seed(op.get_bind())


def seed(conn) -> None:
    for sort, (key, name, name_ar, personal, bank, docs, areas) in enumerate(ROLES):
        conn.execute(
            sa.text(
                "INSERT INTO staff_roles (key, name, name_ar, sort, sees_personal, sees_bank,"
                " sees_documents, locked) VALUES (:k, :n, :a, :s, :p, :b, :d, :l)"
            ),
            {
                "k": key,
                "n": name,
                "a": name_ar,
                "s": sort,
                "p": personal,
                "b": bank,
                "d": docs,
                "l": key == "platform_admin",
            },
        )
        for area in AREAS:
            access, export = areas.get(area, ("none", False))
            conn.execute(
                sa.text(
                    "INSERT INTO staff_role_areas (role_key, area, access, can_export)"
                    " VALUES (:k, :a, :x, :e)"
                ),
                {"k": key, "a": area, "x": access, "e": export},
            )


def downgrade() -> None:
    op.drop_column("refresh_tokens", "mfa_at")
    op.drop_index("ix_staff_members_role", table_name="staff_members")
    op.drop_table("staff_members")
    op.drop_table("staff_role_areas")
    op.drop_table("staff_roles")
