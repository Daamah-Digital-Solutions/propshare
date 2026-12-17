"""Country of residence and sign-up source (Control Center DF-01, client 2026-12-07).

The sign-up form asks for the country of residence; it is stored as an ISO alpha-2 code. An
account without one (older accounts, Google sign-ups, an old cached page) is asked once after
sign-in: answering stores the country, putting it aside stores nothing, and either way the
question does not come back. The country can still be given later. ``signup_source`` says how
the account was opened, and migration 0051 fills it for older accounts only where the data
tells it apart.
"""

from __future__ import annotations

import importlib.util
import pathlib

import pytest

from app.services import auth_service
from app.services.integrations import oauth

PW = "Passw0rd!23"


async def _register(client, email: str, **extra) -> str:
    r = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": PW, "full_name": "T", **extra},
    )
    assert r.status_code == 201, r.text
    return r.json()["access_token"]


async def _me(client, tok: str) -> dict:
    r = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 200, r.text
    return r.json()


async def _answer(client, tok: str, country):
    return await client.post(
        "/api/v1/auth/me/residence",
        json={"country": country},
        headers={"Authorization": f"Bearer {tok}"},
    )


@pytest.mark.asyncio
async def test_sign_up_stores_the_country_code_and_does_not_ask_again(client, db):
    tok = await _register(client, "res1@ex.com", country_of_residence="ae")
    me = await _me(client, tok)
    assert me["country_of_residence"] == "AE"
    assert me["residence_prompt"] is False
    row = db(
        "SELECT country_of_residence, signup_source, residence_asked_at IS NOT NULL "
        "FROM users WHERE email='res1@ex.com'"
    )[0]
    assert tuple(row) == ("AE", "email", True)


@pytest.mark.asyncio
async def test_a_country_not_on_the_list_refuses_the_sign_up(client, db):
    r = await client.post(
        "/api/v1/auth/register",
        json={"email": "res2@ex.com", "password": PW, "country_of_residence": "Egypt"},
    )
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "INVALID_COUNTRY"
    assert db("SELECT count(*) FROM users WHERE email='res2@ex.com'")[0][0] == 0


@pytest.mark.asyncio
async def test_an_account_without_a_country_is_asked_once(client, db):
    tok = await _register(client, "res3@ex.com")  # an old cached page sends no country
    assert (await _me(client, tok))["residence_prompt"] is True

    r = await _answer(client, tok, None)  # "later"
    assert r.status_code == 200, r.text
    assert r.json()["residence_prompt"] is False
    assert r.json()["country_of_residence"] is None
    assert (await _me(client, tok))["residence_prompt"] is False  # not asked again

    # it can still be given afterwards, and the change is audited
    r = await _answer(client, tok, "eg")
    assert r.json()["country_of_residence"] == "EG"
    audit = db(
        "SELECT before, after FROM audit_log WHERE action='user.residence_set' "
        "ORDER BY created_at DESC LIMIT 1"
    )[0]
    assert audit[0] == {"country_of_residence": None}
    assert audit[1] == {"country_of_residence": "EG"}


@pytest.mark.asyncio
async def test_a_bad_answer_is_refused_and_the_question_stays(client):
    tok = await _register(client, "res4@ex.com")
    r = await _answer(client, tok, "XX")
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "INVALID_COUNTRY"
    assert (await _me(client, tok))["residence_prompt"] is True


@pytest.mark.asyncio
async def test_putting_it_aside_keeps_a_country_already_given(client, db):
    tok = await _register(client, "res5@ex.com", country_of_residence="SA")
    r = await _answer(client, tok, None)
    assert r.json()["country_of_residence"] == "SA"


@pytest.mark.asyncio
async def test_google_sign_up_is_marked_and_asked_for_the_country(client, db, monkeypatch):
    async def exchange(provider, code, redirect_uri):
        return oauth.OAuthProfile(subject="g-res6", email="res6@ex.com", full_name="R")

    monkeypatch.setattr(oauth, "exchange", exchange)
    client.cookies.clear()
    r = await client.post(
        "/api/v1/auth/oauth/google", json={"code": "c", "redirect_uri": "https://x/cb"}
    )
    assert r.status_code == 200, r.text
    tok = r.json()["access_token"]
    assert (await _me(client, tok))["residence_prompt"] is True
    assert db("SELECT signup_source FROM users WHERE email='res6@ex.com'")[0][0] == "google"


@pytest.mark.asyncio
async def test_staff_provisioned_account_is_marked_staff(asession, db):
    await auth_service.provision_panel_user(
        asession, email="res7@ex.com", role="content_editor", full_name="Ed"
    )
    await asession.commit()
    assert db("SELECT signup_source FROM users WHERE email='res7@ex.com'")[0][0] == "staff"


def _migration():
    path = (
        pathlib.Path(__file__).resolve().parents[2]
        / "alembic"
        / "versions"
        / "0051_user_residence_signup_source.py"
    )
    spec = importlib.util.spec_from_file_location("m0051", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.asyncio
async def test_backfill_fills_only_what_the_data_tells_apart(client, db, asession, monkeypatch):
    # an email sign-up, a Google sign-up, a staff account, and an email account that linked
    # Google long after it was opened
    await _register(client, "bf-email@ex.com")
    await _register(client, "bf-linked@ex.com")

    async def exchange(provider, code, redirect_uri):
        return oauth.OAuthProfile(subject="g-bf", email="bf-google@ex.com", full_name="G")

    monkeypatch.setattr(oauth, "exchange", exchange)
    client.cookies.clear()
    r = await client.post(
        "/api/v1/auth/oauth/google", json={"code": "c", "redirect_uri": "https://x/cb"}
    )
    assert r.status_code == 200, r.text
    await _register(client, "bf-staff@ex.com")
    db(
        "INSERT INTO user_roles (user_id, role) SELECT id, 'admin' FROM users "
        "WHERE email='bf-staff@ex.com'"
    )
    db(
        "INSERT INTO oauth_identities (user_id, provider, provider_subject, created_at) "
        "SELECT id, 'google', 'g-late', created_at + interval '3 days' FROM users "
        "WHERE email='bf-linked@ex.com'"
    )
    # an editor our team created, whose editor role was later taken away
    await auth_service.provision_panel_user(
        asession, email="bf-provisioned@ex.com", role="content_editor", full_name="Ed"
    )
    await asession.commit()
    db(
        "DELETE FROM user_roles WHERE role = 'content_editor' AND user_id = "
        "(SELECT id FROM users WHERE email='bf-provisioned@ex.com')"
    )
    db("UPDATE users SET signup_source = NULL")

    m = _migration()
    db(m.BACKFILL_STAFF)
    db(m.BACKFILL_OAUTH)
    db(m.BACKFILL_EMAIL)

    got = dict(db("SELECT email, signup_source FROM users WHERE email LIKE 'bf-%'"))
    assert got == {
        "bf-email@ex.com": "email",
        "bf-linked@ex.com": "email",
        "bf-google@ex.com": "google",
        "bf-staff@ex.com": None,
        "bf-provisioned@ex.com": "staff",
    }
