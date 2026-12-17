"""DB-backed integration test harness (pre-Phase-4 hardening).

Builds a throwaway ``<db>_test`` database from the REAL Alembic migrations,
points the FastAPI app's ``get_session`` at it, and hands tests an httpx
``AsyncClient`` plus a synchronous SQL helper (``db``) for arrange/assert.

If Postgres is unreachable (e.g. CI without a DB), the whole integration layer
is SKIPPED — the DB-free unit tests still run everywhere. The test DB is derived
from the app's configured ``DATABASE_URL`` (so it follows your local .env, port
and credentials), with ``_test`` appended to the database name.
"""

from __future__ import annotations

import functools
import importlib.util
import os
import pathlib
import subprocess
import sys
from collections.abc import AsyncIterator, Callable, Iterator

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import get_settings
from app.core.db import get_session
from app.main import app

BACKEND_DIR = pathlib.Path(__file__).resolve().parents[2]


def _render(url) -> str:
    # SQLAlchemy's str(URL) masks the password as "***" — render the real one.
    return url.render_as_string(hide_password=False)


def _derive_urls() -> tuple[str, str, str, str]:
    base = make_url(get_settings().database_url)
    test_db = f"{base.database}_test"
    async_url = base.set(database=test_db)
    sync_url = async_url.set(drivername="postgresql+psycopg")
    maint_url = base.set(drivername="postgresql+psycopg", database="postgres")
    return _render(async_url), _render(sync_url), _render(maint_url), test_db


@pytest.fixture(scope="session")
def _test_db() -> Iterator[tuple[str, str]]:
    async_url, sync_url, maint_url, test_db = _derive_urls()
    try:
        eng = create_engine(maint_url, isolation_level="AUTOCOMMIT")
        with eng.connect() as c:
            c.execute(text(f'DROP DATABASE IF EXISTS "{test_db}" WITH (FORCE)'))
            c.execute(text(f'CREATE DATABASE "{test_db}"'))
        eng.dispose()
    except Exception as exc:  # Postgres unreachable -> skip the whole integration layer
        pytest.skip(f"integration DB unavailable: {exc}")

    alembic_exe = pathlib.Path(sys.prefix) / (
        "Scripts/alembic.exe" if os.name == "nt" else "bin/alembic"
    )
    res = subprocess.run(
        [str(alembic_exe), "upgrade", "head"],
        cwd=str(BACKEND_DIR),
        env={**os.environ, "ALEMBIC_DATABASE_URL": sync_url},
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        pytest.skip(f"alembic upgrade failed on test DB: {res.stderr[-400:]}")

    yield async_url, sync_url

    eng = create_engine(maint_url, isolation_level="AUTOCOMMIT")
    with eng.connect() as c:
        c.execute(text(f'DROP DATABASE IF EXISTS "{test_db}" WITH (FORCE)'))
    eng.dispose()


@pytest.fixture(scope="session")
def _sync_engine(_test_db):
    _async_url, sync_url = _test_db
    eng = create_engine(sync_url)
    yield eng
    eng.dispose()


# NOTE: these are NOT autouse — they only run for tests that request `client`/`db`,
# so the DB-free unit tests never touch Postgres (and never skip when it's absent).
@pytest.fixture(scope="session")
def _override_session(_test_db):
    async_url, _sync = _test_db
    engine = create_async_engine(async_url, poolclass=NullPool)
    sessionmaker = async_sessionmaker(engine, expire_on_commit=False)

    async def _get_session() -> AsyncIterator:
        # the same steps as app.core.db.get_session, on the test database
        from app.core.db import _before_commit

        async with sessionmaker() as session:
            try:
                yield session
                await _before_commit(session)
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    app.dependency_overrides[get_session] = _get_session
    # Code outside the request dependency (the SQLAdmin panel, `session_scope()` callers)
    # goes through app.core.db's module-level engine — point it at the test DB too, so
    # admin-panel integration tests see the same data as the API.
    import app.core.db as dbmod

    prev_engine, prev_maker = dbmod._engine, dbmod._sessionmaker
    dbmod._engine, dbmod._sessionmaker = engine, sessionmaker
    # SQLAdmin captured its own engine at app import — rebind every view to the test DB.
    admin = getattr(app.state, "admin", None)
    prev_admin_makers = []
    if admin is not None:
        prev_admin_makers = [
            (v, v.session_maker) for v in admin.views if hasattr(v, "session_maker")
        ]
        prev_admin_makers.append((admin, admin.session_maker))
        for v, _ in prev_admin_makers:
            v.session_maker = sessionmaker
    yield engine, sessionmaker
    for v, maker in prev_admin_makers:
        v.session_maker = maker
    dbmod._engine, dbmod._sessionmaker = prev_engine, prev_maker
    app.dependency_overrides.pop(get_session, None)


@pytest.fixture
def _clean(_sync_engine):
    """Truncate all data tables before each integration test for isolation."""
    with _sync_engine.connect() as c:
        rows = c.execute(
            text(
                "SELECT tablename FROM pg_tables "
                "WHERE schemaname='public' AND tablename <> 'alembic_version'"
            )
        ).all()
        names = ", ".join(f'"{r[0]}"' for r in rows)
        if names:
            # the audit log refuses TRUNCATE unless the transaction says it is meant (0068)
            c.execute(text("SET LOCAL capimax.audit_truncate = 'allowed'"))
            c.execute(text(f"TRUNCATE {names} RESTART IDENTITY CASCADE"))
            # reference data a migration seeds, as on a live database (DF-18 staff roles)
            _migration("0066").seed(c)
            # the records sections' roles, lists, providers and required documents (0076, 0080)
            _migration("0076").seed(c)
            _migration("0080").seed(c)
            c.commit()
    yield
    _assert_sources_resolve(_sync_engine)


def _assert_sources_resolve(sync_engine) -> None:
    """DF-03 / DF-04, checked after every database test, for wallet entries (``transactions``)
    and unit movements (``ownership_ledger``): each row that names its source points at a row
    that exists in that source's table, and the 0052 + 0053 backfills, run on the same rows
    with their sources wiped (rolled back after), never name a different source than the live
    code wrote. (Rows without a source are the ones tests insert by hand to fund a wallet or
    grant units; nothing in app/ can write one.)"""
    from app.core.sources import SOURCES, UNIT_SOURCES

    tables = {"transactions": set(SOURCES), "ownership_ledger": set(UNIT_SOURCES)}
    problems: list[str] = []
    with sync_engine.connect() as c:
        # first: the ledger checks below rewrite ledger sources (rolled back at the end)
        problems += _certificate_sources(c)
        problems += _withdrawal_accounts(c)
        before = {}
        for name, known in tables.items():
            unknown = c.execute(
                text(
                    f"SELECT id, source_type FROM {name} WHERE source_type IS NOT NULL "
                    "AND source_type <> ALL(:known)"
                ),
                {"known": sorted(known)},
            ).all()
            dangling = c.execute(
                text(
                    " UNION ALL ".join(
                        f"SELECT r.id, r.source_type FROM {name} r "
                        f"WHERE r.source_type = '{source}' AND NOT EXISTS "
                        f"(SELECT 1 FROM {SOURCES[source]} x WHERE x.id = r.source_id)"
                        for source in sorted(known)
                    )
                )
            ).all()
            if unknown:
                problems.append(f"{name}: unknown source {unknown}")
            if dangling:
                problems.append(f"{name}: source row does not exist {dangling}")
            before[name] = _sources(c, name)
        if any(before.values()):
            for name in tables:
                c.execute(text(f"UPDATE {name} SET source_type = NULL, source_id = NULL"))
            for sql in [*_migration("0052").BACKFILL, *_migration("0053").BACKFILL]:
                c.execute(text(sql))
            for name in tables:
                after = _sources(c, name)
                # a row left NULL reads "not known" (allowed); a different source is a bug
                wrong = [(k, v, after[k]) for k, v in before[name].items() if after.get(k, v) != v]
                if wrong:
                    problems.append(f"{name}: backfill names another source {wrong}")
        c.rollback()
    assert not problems, "; ".join(problems)


def _withdrawal_accounts(c) -> list[str]:
    """DF-20: a withdrawal's saved payout account is the member's own, and its details are the
    ones copied onto the withdrawal; the 0063 backfill, run on the same withdrawals with their
    links wiped, never names a different account than the live code did (NULL is allowed)."""
    problems: list[str] = []
    wrong = c.execute(
        text(
            "SELECT w.id FROM withdrawals w "
            "LEFT JOIN user_bank_accounts a ON a.id = w.bank_account_id "
            "LEFT JOIN user_crypto_wallets k ON k.id = w.crypto_wallet_id "
            "WHERE (a.id IS NOT NULL AND (a.user_id <> w.user_id "
            "   OR a.iban IS DISTINCT FROM w.destination ->> 'iban' "
            "   OR a.account_number IS DISTINCT FROM w.destination ->> 'account_number')) "
            "OR (k.id IS NOT NULL AND (k.user_id <> w.user_id "
            "   OR k.address IS DISTINCT FROM w.destination ->> 'address' "
            "   OR k.network <> coalesce(w.destination ->> 'network', k.network)))"
        )
    ).all()
    if wrong:
        problems.append(f"withdrawals: saved account does not match the copy {wrong}")
    live = {
        r[0]: (r[1], r[2], r[3])
        for r in c.execute(
            text("SELECT id, bank_account_id, crypto_wallet_id, provider FROM withdrawals")
        ).all()
    }
    if live:
        c.execute(text("UPDATE withdrawals SET bank_account_id = NULL, crypto_wallet_id = NULL"))
        for sql in _migration("0063").BACKFILL:
            c.execute(text(sql))
        again = {
            r[0]: (r[1], r[2])
            for r in c.execute(
                text("SELECT id, bank_account_id, crypto_wallet_id FROM withdrawals")
            ).all()
        }
        moved = [
            (k, v, again.get(k))
            for k, v in live.items()
            if again.get(k) not in ((None, None), v[:2])
            # only a manual withdrawal ever copies a saved account
            or (v[2] != "manual" and again.get(k) != (None, None))
        ]
        if moved:
            problems.append(f"withdrawals: backfill names another saved account {moved}")
    return problems


def _certificate_sources(c) -> list[str]:
    """DF-14: a certificate names a unit movement of its own holding and carries that movement's
    source; the 0061 backfill, run on the same certificates with their links wiped, never names
    a different movement than the live code did (NULL, "not known", is allowed)."""
    problems: list[str] = []
    wrong = c.execute(
        text(
            "SELECT c.id FROM investment_certificates c JOIN ownership_ledger o "
            "ON o.id = c.ledger_entry_id WHERE o.user_id <> c.user_id "
            "OR o.property_id <> c.property_id "
            "OR o.source_type IS DISTINCT FROM c.source_type "
            "OR o.source_id IS DISTINCT FROM c.source_id"
        )
    ).all()
    if wrong:
        problems.append(f"investment_certificates: link does not match its movement {wrong}")
    live = dict(
        c.execute(
            text(
                "SELECT id, ledger_entry_id FROM investment_certificates "
                "WHERE ledger_entry_id IS NOT NULL"
            )
        ).all()
    )
    if live:
        c.execute(
            text(
                "UPDATE investment_certificates "
                "SET ledger_entry_id = NULL, source_type = NULL, source_id = NULL"
            )
        )
        for sql in _migration("0061").BACKFILL:
            c.execute(text(sql))
        again = dict(
            c.execute(text("SELECT id, ledger_entry_id FROM investment_certificates")).all()
        )
        moved = [(k, v, again.get(k)) for k, v in live.items() if again.get(k) not in (None, v)]
        if moved:
            detail = c.execute(
                text(
                    "SELECT c.issued_at, o.id, o.created_at, o.units, o.reason, o.source_type "
                    "FROM investment_certificates c JOIN ownership_ledger o "
                    "ON o.user_id = c.user_id AND o.property_id = c.property_id "
                    "WHERE c.id = ANY(:ids) ORDER BY o.created_at, o.id"
                ),
                {"ids": [m[0] for m in moved]},
            ).all()
            problems.append(
                f"investment_certificates: backfill names another movement {moved} {detail}"
            )
    return problems


def _sources(c, table: str) -> dict:
    rows = c.execute(
        text(f"SELECT id, source_type, source_id FROM {table} WHERE source_type IS NOT NULL")
    )
    return {r[0]: (r[1], r[2]) for r in rows}


@functools.cache
def _migration(revision: str):
    folder = pathlib.Path(__file__).parents[2] / "alembic/versions"
    path = next(folder.glob(f"{revision}_*.py"))
    spec = importlib.util.spec_from_file_location(f"m{revision}_conftest", path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(autouse=True)
def _clear_provider_secrets(monkeypatch):
    """Make the test env deterministic regardless of the developer's local .env:
    all external providers start UNconfigured. Tests that need a provider
    configured monkeypatch its secret explicitly (and that wins for that test)."""
    # Rate limiting OFF by default so the register/login-heavy suites aren't throttled;
    # the dedicated rate-limit test flips it on for its own assertions.
    from app.core.ratelimit import limiter

    limiter.enabled = False
    settings = get_settings()
    for attr in (
        "stripe_secret_key",
        "stripe_webhook_secret",
        "stripe_connect_webhook_secret",
        "nowpayments_api_key",
        "nowpayments_ipn_secret",
        "nowpayments_email",
        "nowpayments_password",
        "sumsub_app_token",
        "sumsub_secret_key",
        "sumsub_webhook_secret",
        "openai_api_key",
        "assistant_hmac_secret",
        "assistant_encryption_keys_file",
        "assistant_encryption_active_key",
        "support_inbox_email",
    ):
        monkeypatch.setattr(settings, attr, "", raising=False)
    monkeypatch.setattr(settings, "assistant_enabled", False, raising=False)
    from app.core import crypto

    crypto.reset_cache()
    yield
    crypto.reset_cache()


@pytest_asyncio.fixture
async def client(_override_session, _clean) -> AsyncIterator[AsyncClient]:
    # The *_wired tests run the app lifespan through `TestClient(app)`; its shutdown calls
    # `dispose_engine()`, which nulls app.core.db's module engine. Without re-binding here,
    # every later `session_scope()` caller (SQLAdmin login, moderation actions) would silently
    # reconnect to the DEV database and the admin-panel tests would fail order-dependently.
    import app.core.db as dbmod

    engine, sessionmaker = _override_session
    dbmod._engine, dbmod._sessionmaker = engine, sessionmaker
    # raise_app_exceptions=False -> an unhandled app error becomes a 500 response
    # (as a real HTTP client sees it) instead of propagating into the test.
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


@pytest_asyncio.fixture
async def asession(_test_db, _clean) -> AsyncIterator:
    """A raw AsyncSession on the test DB — for exercising service functions (e.g. the
    reservation-expiry sweep) directly, without going through an HTTP route."""
    async_url, _sync = _test_db
    engine = create_async_engine(async_url, poolclass=NullPool)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        yield session
    await engine.dispose()


@pytest.fixture
def db(_sync_engine) -> Callable[..., list]:
    """Run raw SQL against the test DB for arrange/assert (commits each call)."""

    def run(sql: str, **params) -> list:
        with _sync_engine.connect() as c:
            res = c.execute(text(sql), params)
            rows = res.fetchall() if res.returns_rows else []
            c.commit()
            return rows

    return run
