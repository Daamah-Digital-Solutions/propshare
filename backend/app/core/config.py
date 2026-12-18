"""Application settings, loaded from environment / .env (pydantic-settings).

Phase 0 established DB + Redis + app basics. Phase 1 adds identity/auth config
(JWT, refresh-cookie, email, OAuth). Provider secrets for later phases (Stripe,
OnePayments, KYC) remain placeholders. NEVER hardcode real secrets.
"""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict

# Scenario-B role policy (D12): how a user acquires a NEW role.
#   self-serve -> granted immediately on request
#   approval   -> creates a role_grant_request an admin must approve
SELF_SERVE_ROLES: frozenset[str] = frozenset({"investor", "owner"})
APPROVAL_ROLES: frozenset[str] = frozenset({"broker", "liquidity_provider", "admin"})
# Granted only by an admin from the panel (User Roles); can never be requested by a user.
ADMIN_GRANTED_ROLES: frozenset[str] = frozenset({"content_editor"})


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Core
    environment: str = "local"
    log_level: str = "INFO"
    frontend_origin: str = "http://localhost:5173"
    # Shared secret for system-cron to call the idempotent admin job endpoints via the
    # X-Cron-Secret header (no embedded admin password). Empty => header auth disabled
    # (only an authenticated admin can call those endpoints). Set on the VPS.
    cron_secret: str = ""
    # Public URL of the SPA (used to build email verify/reset links).
    app_base_url: str = "http://localhost:5173"
    # Public URL of THIS API (where /admin lives), for links in staff emails. Empty: derived
    # from app_base_url as https://api.<site host> (the production layout).
    admin_base_url: str = ""

    # Datastores. Defaults point at the local docker-compose services so the app
    # boots without a .env; /healthz will report "down" if they are unreachable.
    database_url: str = "postgresql+asyncpg://capimax:capimax@localhost:5432/capimax"
    redis_url: str = "redis://localhost:6379/0"

    # Sync URL for Alembic (psycopg). If blank, env.py derives it from database_url.
    alembic_database_url: str = ""

    # --- Auth / JWT (Phase 1) ---
    # JWT_SECRET MUST be overridden in staging/production. The default is a clearly
    # non-production value used only for local boot/tests.
    jwt_secret: str = "dev-insecure-change-me"
    jwt_algorithm: str = "HS256"
    access_token_ttl_seconds: int = 900  # 15 min — short, per owner mandate
    refresh_token_ttl_seconds: int = 60 * 60 * 24 * 30  # 30 days

    # Refresh token cookie (httpOnly; access token stays in memory client-side).
    refresh_cookie_name: str = "capimax_refresh"
    cookie_secure: bool = False  # True in staging/production (HTTPS)
    cookie_samesite: str = "lax"
    cookie_domain: str = ""  # set in prod if API/SPA share a parent domain

    # Email-token lifetimes
    email_verify_ttl_seconds: int = 60 * 60 * 24  # 24h
    password_reset_ttl_seconds: int = 60 * 60  # 1h

    # --- Email (Phase 1: verification + password reset ONLY) ---
    # provider: "console" (dev — logs the link), "resend", or "smtp"
    email_provider: str = "console"
    email_from: str = "Capimax <no-reply@capimax.local>"
    resend_api_key: str = ""
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""

    # --- KYC / Sumsub (Phase 2). Empty app token/secret => provider disabled (503). ---
    sumsub_base_url: str = "https://api.sumsub.com"
    sumsub_app_token: str = ""  # X-App-Token for the Sumsub REST API
    sumsub_secret_key: str = ""  # signs outbound API requests (HMAC)
    sumsub_webhook_secret: str = ""  # verifies inbound webhook X-Payload-Digest
    sumsub_level_name: str = "basic-kyc-level"
    # the applicant's page in the Sumsub dashboard ({id} = the applicant id); staff open it
    # from the Control Center's verification register (S-13 / S-17)
    sumsub_applicant_page: str = "https://cockpit.sumsub.com/checkus#/applicant/{id}/basicInfo"

    @property
    def sumsub_configured(self) -> bool:
        return bool(self.sumsub_app_token and self.sumsub_secret_key)

    # --- Payments / deposits (Phase 4). Empty creds => provider disabled (503). ---
    # Wallet currency (USD). Crypto deposits are credited as the USD-equivalent the
    # provider settles; the original asset/amount is kept in payments.raw_payload.
    wallet_currency: str = "USD"

    # Stripe (cards / Apple Pay / Google Pay) — D2.
    stripe_secret_key: str = ""  # sk_... or a restricted rk_... key (server-side API calls)
    stripe_webhook_secret: str = ""  # whsec_... of the "Your account" endpoint (deposits)
    # Stripe signs every webhook endpoint with its own secret, and it sends events that happen
    # on investors' connected accounts (account.updated, their payouts) only to an endpoint
    # listening to "Connected accounts" — a second endpoint, so a second secret.
    stripe_connect_webhook_secret: str = ""  # whsec_... of the "Connected accounts" endpoint
    stripe_publishable_key: str = ""  # pk_... (exposed to the SPA)

    # NOWPayments (crypto) — D4. IPN signed HMAC-SHA512 in the x-nowpayments-sig header.
    nowpayments_api_key: str = ""
    nowpayments_ipn_secret: str = ""  # signs/verifies inbound IPN callbacks
    nowpayments_sandbox: bool = True  # api-sandbox.nowpayments.io vs api.nowpayments.io

    # NOWPayments PAYOUTS (Phase 7, crypto withdrawals). The payout API needs a JWT
    # (auth with the account email+password) + 2FA + an IP-whitelisted server.
    nowpayments_email: str = ""
    nowpayments_password: str = ""

    # Stripe Connect (Phase 7, bank withdrawals): payouts to investors' connected
    # accounts. Reuses stripe_secret_key; its webhook is verified with
    # stripe_connect_webhook_secret (see above).

    def admin_url(self, path: str) -> str:
        """Absolute link to an admin page for an email; the bare path when no host is known
        (local development)."""
        base = self.admin_base_url.rstrip("/")
        if not base:
            from urllib.parse import urlparse

            site = urlparse(self.app_base_url)
            host = site.hostname or ""
            if "." in host and not host.startswith("api.") and host != "localhost":
                base = f"{site.scheme or 'https'}://api.{host}"
        return f"{base}{path}" if base else path

    @property
    def stripe_configured(self) -> bool:
        return bool(self.stripe_secret_key and self.stripe_webhook_secret)

    @property
    def stripe_livemode(self) -> bool:
        """True when the configured Stripe key is a LIVE key (real money), not a test key.
        A restricted key (rk_live_) is as live as a secret key (sk_live_)."""
        return self.stripe_secret_key.startswith(("sk_live_", "rk_live_"))

    @property
    def stripe_customer_ready(self) -> bool:
        """Whether the card rail may be offered to CUSTOMERS. In production this REQUIRES a
        live key — test keys would send a real customer to a checkout that only accepts
        Stripe test cards, so the rail honestly reports itself unavailable ("Coming soon")
        until live keys are on the box. Outside production, test keys are fine (dev/QA).
        Webhook verification is NOT gated here (it only needs the webhook secret)."""
        if not self.stripe_configured:
            return False
        return self.stripe_livemode or self.environment != "production"

    @property
    def nowpayments_configured(self) -> bool:
        return bool(self.nowpayments_api_key and self.nowpayments_ipn_secret)

    @property
    def nowpayments_payout_configured(self) -> bool:
        # Crypto withdrawals: payout API (JWT) + IPN verification.
        return bool(
            self.nowpayments_api_key
            and self.nowpayments_email
            and self.nowpayments_password
            and self.nowpayments_ipn_secret
        )

    @property
    def stripe_connect_configured(self) -> bool:
        # Bank withdrawals via Connect reuse the Stripe keys. Money never waits on the Connect
        # webhook (a transfer is final when Stripe accepts it and onboarding is re-read live),
        # so its secret is not required here; without it investors just miss the payout notices.
        return self.stripe_configured

    @property
    def nowpayments_base_url(self) -> str:
        return (
            "https://api-sandbox.nowpayments.io/v1"
            if self.nowpayments_sandbox
            else "https://api.nowpayments.io/v1"
        )

    # --- Storage (documents / certificates / images). provider: "local" (dev) | "s3" (prod). ---
    # local writes REAL files under storage_dir (gitignored) served by the app; s3 uses
    # presigned URLs (boto3, lazily imported — prod only). No fake/placeholder files either way.
    storage_provider: str = "local"
    storage_dir: str = "var/storage"  # local provider root (relative to backend/ cwd)
    storage_max_upload_mb: int = 25
    # Control Center downloads prepared in the background (0069): kept on this disk, deleted
    # after the days below; never served without the asker's sign-in
    cc_export_dir: str = "var/cc-exports"
    cc_export_keep_days: int = 30
    # the Control Center asks for a two-factor session too (off: staff sign in with their
    # password and land in the center; an account with two-factor on is still asked its code)
    cc_require_mfa: bool = False
    # the virus scanner for the records sections' attachments: "host:port" of a clamd daemon
    # (ClamAV); empty: no scanner, a file's type and content are checked only, and it says so
    clamav_address: str = ""
    s3_bucket: str = ""
    s3_region: str = ""
    s3_endpoint_url: str = ""  # MinIO / custom endpoint; empty => AWS default
    s3_public_base_url: str = ""  # optional CDN/base; empty => presigned GET URLs

    @property
    def storage_max_upload_bytes(self) -> int:
        return self.storage_max_upload_mb * 1024 * 1024

    # --- OAuth (Phase 1: Google + Apple). Empty => provider disabled (clear 503). ---
    google_client_id: str = ""
    google_client_secret: str = ""
    apple_client_id: str = ""  # Services ID
    apple_team_id: str = ""
    apple_key_id: str = ""
    apple_private_key: str = ""  # contents of the .p8

    # --- AI assistant (plan Phase 1). Every switch defaults OFF: the assistant only runs
    # when a key, an encryption key file and an HMAC secret are all present AND the admin
    # turns it on in platform settings. No secret material ever lives in these fields
    # except the provider key itself. ---
    openai_api_key: str = ""
    assistant_enabled: bool = False  # deploy-level kill switch (the DB setting gates rollout)
    assistant_timeout_seconds: float = 90.0
    support_inbox_email: str = ""
    # Path to the key file (outside the app tree AND outside the backup tree) plus the id of
    # the key new rows are written with. The key material itself is never in .env.
    assistant_encryption_keys_file: str = ""
    assistant_encryption_active_key: str = ""
    # Dedicated secret for the provider's safety identifier (HMAC of the user id). Never the
    # JWT secret: an unkeyed hash of a UUID is reversible by enumeration against our own DB.
    assistant_hmac_secret: str = ""
    # Bumped whenever the privacy policy changes; consent is recorded per user per version.
    assistant_policy_version: str = "2026-10"

    @property
    def assistant_configured(self) -> bool:
        """True only when the assistant can run safely: provider key, kill switch on,
        readable encryption key file and HMAC secret."""
        from app.core import crypto

        return bool(
            self.openai_api_key
            and self.assistant_enabled
            and self.assistant_hmac_secret
            and crypto.is_configured()
        )

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.frontend_origin.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
