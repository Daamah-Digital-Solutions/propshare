"""0051 — country of residence and sign-up source on users (Control Center DF-01).

* ``country_of_residence``: ISO alpha-2, asked at sign-up (client, 2026-12-07). Existing
  accounts start empty and are asked once after they sign in; ``residence_asked_at`` records
  that the question was answered or put aside. Nothing is guessed for older accounts.
* ``signup_source``: how the account was opened (email | google | apple | staff). Filled for
  existing accounts only where the data tells it apart:
    - an account our team created (its "auth.panel_user_provisioned" audit row) -> staff;
    - an OAuth identity created within a minute of the account -> that provider;
    - otherwise an account with a password and no staff role -> email;
    - anything else (staff accounts, which may have been provisioned or promoted) stays NULL,
      shown as "not known".
  Accepted edge: an unconfirmed email account taken over by a Google sign-in within its first
  minute reads "google" (the live code keeps "email"); such accounts are rare and only labelled.
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0051"
down_revision = "0050"
branch_labels = None
depends_on = None


BACKFILL_STAFF = """
        UPDATE users u
           SET signup_source = 'staff'
         WHERE u.signup_source IS NULL
           AND EXISTS (SELECT 1 FROM audit_log a
                        WHERE a.action = 'auth.panel_user_provisioned'
                          AND a.entity_id = u.id::text
                          AND a.after ->> 'created' = 'true')
"""

BACKFILL_OAUTH = """
        UPDATE users u
           SET signup_source = first_oauth.provider
          FROM (SELECT DISTINCT ON (o.user_id) o.user_id, o.provider, o.created_at
                  FROM oauth_identities o
                 ORDER BY o.user_id, o.created_at) first_oauth
         WHERE first_oauth.user_id = u.id
           AND u.signup_source IS NULL
           AND first_oauth.provider IN ('google', 'apple')
           AND first_oauth.created_at <= u.created_at + interval '1 minute'
"""

BACKFILL_EMAIL = """
        UPDATE users u
           SET signup_source = 'email'
         WHERE u.signup_source IS NULL
           AND u.password_hash IS NOT NULL
           AND NOT EXISTS (SELECT 1 FROM user_roles r
                            WHERE r.user_id = u.id AND r.role IN ('admin', 'content_editor'))
"""


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '15s'")
    op.add_column("users", sa.Column("country_of_residence", sa.Text(), nullable=True))
    op.add_column(
        "users", sa.Column("residence_asked_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("users", sa.Column("signup_source", sa.Text(), nullable=True))
    op.execute(BACKFILL_STAFF)
    op.execute(BACKFILL_OAUTH)
    op.execute(BACKFILL_EMAIL)


def downgrade() -> None:
    op.drop_column("users", "signup_source")
    op.drop_column("users", "residence_asked_at")
    op.drop_column("users", "country_of_residence")
