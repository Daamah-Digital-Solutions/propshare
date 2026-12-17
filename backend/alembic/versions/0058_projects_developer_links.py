"""0058 — projects, and each listing linked to its developer and project (Control Center DF-11).

* ``projects``: a developer's project (name, value, currency, stage), entered by the team:
  nothing held projects before, so the table starts empty.
* ``properties.developer_id`` -> ``saved_developers``: backfilled from the developer each listing
  names (``content.developer.name``), matched by the slug the public developer page uses. A
  listing whose developer is not saved stays unlinked. From now on app.models.listing_links
  keeps it.
* ``properties.project_id`` -> ``projects``: empty until the team files a listing under one.

Deleting a saved developer or a project unlinks (SET NULL); listings keep their own text.
"""

from __future__ import annotations

import re
import unicodedata

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0058"
down_revision = "0057"
branch_labels = None
depends_on = None


def slug(name: str | None) -> str | None:
    """A frozen copy of app.core.slugs.developer_slug as of this migration."""
    if not name:
        return None
    norm = unicodedata.normalize("NFKC", name).casefold()
    out = re.sub(r"[^\w]+", "-", norm, flags=re.UNICODE).replace("_", "-").strip("-")
    return out[:80] or None


def backfill(conn) -> int:
    """Link every listing to the saved developer it names. Returns how many were linked."""
    conn.execute(sa.text("ALTER TABLE properties DISABLE TRIGGER update_properties_updated_at"))
    saved = dict(conn.execute(sa.text("SELECT slug, id FROM saved_developers")).all())
    rows = conn.execute(
        sa.text("SELECT id, content -> 'developer' ->> 'name' FROM properties")
    ).all()
    linked = 0
    for prop_id, name in rows:
        dev_id = saved.get(slug(str(name).strip()) if name else None)
        if dev_id is not None:
            conn.execute(
                sa.text("UPDATE properties SET developer_id = :d WHERE id = :p"),
                {"d": dev_id, "p": prop_id},
            )
            linked += 1
    conn.execute(sa.text("ALTER TABLE properties ENABLE TRIGGER update_properties_updated_at"))
    return linked


# properties has a BEFORE UPDATE trigger (0001) that stamps updated_at = now(); a backfill is not
# an edit, so it is switched off around the backfill (same transaction) and every listing keeps
# its own updated_at.


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '15s'")
    op.create_table(
        "projects",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "developer_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("saved_developers.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("value", sa.Numeric(18, 2), nullable=True),
        sa.Column("currency", sa.Text(), nullable=False, server_default="USD"),
        sa.Column("stage", sa.Text(), nullable=False, server_default="planned"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint(
            "stage IN ('planned', 'under_construction', 'completed', 'ready')",
            name="projects_stage",
        ),
        sa.CheckConstraint("value IS NULL OR value > 0", name="projects_value_positive"),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name="projects_currency"),
        sa.CheckConstraint("btrim(name) <> ''", name="projects_name"),
    )
    # one project of a name per developer (and among projects with no developer)
    op.execute(
        "CREATE UNIQUE INDEX uq_projects_developer_name ON projects "
        "(coalesce(developer_id, '00000000-0000-0000-0000-000000000000'::uuid), lower(name))"
    )
    op.add_column(
        "properties",
        sa.Column(
            "developer_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("saved_developers.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.add_column(
        "properties",
        sa.Column(
            "project_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("projects.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.create_index("ix_properties_developer_id", "properties", ["developer_id"])
    op.create_index("ix_properties_project_id", "properties", ["project_id"])
    backfill(op.get_bind())


def downgrade() -> None:
    op.drop_index("ix_properties_project_id", table_name="properties")
    op.drop_index("ix_properties_developer_id", table_name="properties")
    op.drop_column("properties", "project_id")
    op.drop_column("properties", "developer_id")
    op.drop_table("projects")
