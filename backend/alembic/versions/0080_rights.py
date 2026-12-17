"""0080 — ownership, rights and their documents (client letter 2026-12-15, R4: RGT-1 … RGT-10).

* ``rights_records``       a right (RGT-) over a platform, site, app, source code and its
                           repository, smart contract, database, design, content, trademark or
                           name, domain, server / hosting / email / cloud account, software, AI
                           service, certificate, licence or subscription (RGT-1, RGT-2): the kind of
                           right, the legal holder, the contracting party and the delegate
                           (RGT-3); the asset and provider it concerns, the document's number,
                           date, version and state, its scope, term and expiry (RGT-4); the
                           repository and version a code handover covers, the backup and its
                           custodian, the handover minutes (RGT-6); what the contract allows
                           (modify / operate / transfer), its limits, obligations and third-party
                           components, and the authorised reviewer's check (RGT-7); who completes
                           the file (RGT-8)
* ``rights_required_docs`` the documents a file of each subject needs: the file is complete when
                           each has an approved, unexpired current version (RGT-8)

The documents themselves are ``cc_files`` (section ``right``), with versions and approval dates.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID

from alembic import op

revision = "0080"
down_revision = "0079"
branch_labels = None
depends_on = None

SUBJECTS = (
    "platform",
    "website",
    "app",
    "source_code",
    "smart_contract",
    "database",
    "design",
    "content",
    "trademark",
    "domain",
    "hosting",
    "email",
    "cloud",
    "software",
    "ai_service",
    "certificate",
    "licence",
    "subscription",
)
RIGHT_TYPES = ("ownership", "licence", "subscription", "account_admin")
YES_NO = ("yes", "no", "limited", "unknown")

# subject -> required document types
REQUIRED = {
    "platform": ("development_contract", "rights_assignment", "handover_minutes"),
    "website": ("development_contract", "rights_assignment"),
    "app": ("development_contract", "rights_assignment", "handover_minutes"),
    "source_code": ("development_contract", "rights_assignment", "handover_minutes"),
    "smart_contract": ("development_contract", "rights_assignment", "handover_minutes"),
    "database": ("handover_minutes",),
    "design": ("rights_assignment",),
    "content": ("rights_assignment",),
    "trademark": ("registration_certificate",),
    "domain": ("registration_certificate", "invoice"),
    "hosting": ("account_transfer_proof", "invoice"),
    "email": ("account_transfer_proof", "invoice"),
    "cloud": ("account_transfer_proof", "invoice"),
    "software": ("licence_agreement", "invoice"),
    "ai_service": ("licence_agreement", "invoice"),
    "certificate": ("registration_certificate",),
    "licence": ("licence_agreement",),
    "subscription": ("invoice",),
}


def _in(col: str, values: tuple[str, ...]) -> str:
    return f"{col} IN (" + ", ".join(f"'{v}'" for v in values) + ")"


def _who(name: str) -> sa.Column:
    return sa.Column(name, UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"))


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '15s'")
    op.execute("CREATE SEQUENCE cc_right_ref")
    op.create_table(
        "rights_records",
        sa.Column(
            "id", UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()
        ),
        sa.Column(
            "ref",
            sa.Text(),
            nullable=False,
            unique=True,
            server_default=sa.text("'RGT-' || lpad(nextval('cc_right_ref')::text, 6, '0')"),
        ),
        sa.Column("subject_type", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("description", sa.Text()),
        sa.Column("right_type", sa.Text(), nullable=False),
        sa.Column("holder", sa.Text()),  # the legal holder of the right
        sa.Column("contracting_party", sa.Text()),
        sa.Column("delegate", sa.Text()),  # who is authorised to manage it
        sa.Column("asset_id", UUID(as_uuid=True), sa.ForeignKey("tech_assets.id")),
        sa.Column("provider_id", UUID(as_uuid=True), sa.ForeignKey("providers.id")),
        sa.Column("platform_id", UUID(as_uuid=True), sa.ForeignKey("cc_lists.id")),
        sa.Column("document_no", sa.Text()),
        sa.Column("document_date", sa.Date()),
        sa.Column("document_version", sa.Text()),
        sa.Column("status", sa.Text(), nullable=False, server_default="active"),
        sa.Column("scope", sa.Text()),
        sa.Column("term", sa.Text()),
        sa.Column("starts_on", sa.Date()),
        sa.Column("expires_on", sa.Date()),
        sa.Column("renews_on", sa.Date()),
        sa.Column("repository", sa.Text()),
        sa.Column("code_version", sa.Text()),
        sa.Column("backup_location", sa.Text()),
        sa.Column("backup_custodian", sa.Text()),
        sa.Column("handover_ref", sa.Text()),
        sa.Column("may_modify", sa.Text(), nullable=False, server_default="unknown"),
        sa.Column("may_operate", sa.Text(), nullable=False, server_default="unknown"),
        sa.Column("may_transfer", sa.Text(), nullable=False, server_default="unknown"),
        sa.Column("restrictions", sa.Text()),
        sa.Column("obligations", sa.Text()),
        sa.Column("third_party", sa.Text()),
        # the authorised reviewer's check of what the right really covers
        sa.Column("review_status", sa.Text(), nullable=False, server_default="not_sent"),
        sa.Column(
            "reviewer_id", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL")
        ),
        sa.Column("review_note", sa.Text()),
        sa.Column("reviewed_at", sa.DateTime(timezone=True)),
        sa.Column(
            "responsible_id", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL")
        ),
        sa.Column("notes", sa.Text()),
        # the expiry alerts already sent ({"mark": "30" | "overdue" | "doc:<id>:30", "on": day})
        sa.Column("alerts_sent", JSONB(), nullable=False, server_default="[]"),
        _who("created_by"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint(_in("subject_type", SUBJECTS), name="rights_records_subject"),
        sa.CheckConstraint(_in("right_type", RIGHT_TYPES), name="rights_records_type"),
        sa.CheckConstraint(
            _in("status", ("draft", "active", "expired", "ended")), name="rights_records_status"
        ),
        sa.CheckConstraint(
            _in("review_status", ("not_sent", "pending", "verified", "issues")),
            name="rights_records_review",
        ),
        sa.CheckConstraint(
            _in("may_modify", YES_NO)
            + " AND "
            + _in("may_operate", YES_NO)
            + " AND "
            + _in("may_transfer", YES_NO),
            name="rights_records_may",
        ),
        sa.CheckConstraint("btrim(title) <> ''", name="rights_records_named"),
    )
    op.create_index("ix_rights_records_asset", "rights_records", ["asset_id"])

    op.create_table(
        "rights_required_docs",
        sa.Column("subject_type", sa.Text(), primary_key=True),
        sa.Column("doc_type", sa.Text(), primary_key=True),
        sa.CheckConstraint(_in("subject_type", SUBJECTS), name="rights_required_subject"),
    )
    seed(op.get_bind())


def seed(conn) -> None:
    """The documents each subject's file needs (safe to run again)."""
    for subject, docs in REQUIRED.items():
        for doc in docs:
            conn.execute(
                sa.text(
                    "INSERT INTO rights_required_docs (subject_type, doc_type) VALUES (:s, :d)"
                    " ON CONFLICT DO NOTHING"
                ),
                {"s": subject, "d": doc},
            )


def downgrade() -> None:
    op.drop_table("rights_required_docs")
    op.drop_table("rights_records")
    op.execute("DROP SEQUENCE IF EXISTS cc_right_ref")
