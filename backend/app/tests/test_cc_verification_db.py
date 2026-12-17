"""S-13 / S-15 / S-17: the verification register (P4-1)."""

from __future__ import annotations

import pytest

from app.tests.cc_helpers import staff
from app.tests.test_cc_markets_db import _get, _register


def _kyc(db, uid, status, *, days_ago=1, applicant=None, manual=False, reason=None) -> None:
    db(
        "UPDATE kyc_verifications SET status = CAST(:s AS kyc_status),"
        " created_at = now() - make_interval(days => CAST(:d AS int)),"
        " submitted_at = CASE WHEN CAST(:s AS text) = 'pending' THEN NULL"
        "  ELSE now() - make_interval(days => CAST(:d AS int)) END,"
        " verified_at = CASE WHEN CAST(:s AS text) = 'verified' THEN now() END,"
        " provider = 'sumsub', provider_applicant_id = CAST(:a AS text),"
        " manual_review_required = :m, rejection_reason = CAST(:r AS text)"
        " WHERE user_id = :u",
        s=status,
        d=days_ago,
        a=applicant,
        m=manual,
        r=reason,
        u=uid,
    )


async def _seed(client, db) -> dict:
    ids = {}
    for key, email, name in (
        ("laila", "laila@inv.com", "Laila Hassan"),
        ("omar", "omar@inv.com", "Omar Said"),
        ("sara", "sara@brk.com", "Sara Broker"),
        ("nour", "nour@inv.com", "Nour Ali"),
        ("tess", "tess@inv.com", "Tess Test"),
        ("old", "old@inv.com", "Old Account"),
        ("ali", "ali@inv.com", "Ali Left"),
        ("rita", "rita@inv.com", "Rita Retry"),
    ):
        ids[key] = await _register(client, db, email, name)
    db("INSERT INTO user_roles (user_id, role) VALUES (:u, 'broker')", u=ids["sara"])
    db("UPDATE users SET is_test = true WHERE id = :u", u=ids["tess"])
    _kyc(db, ids["laila"], "verified", applicant="APP-L")
    _kyc(db, ids["omar"], "rejected", applicant="APP-O", reason="Document unreadable")
    _kyc(db, ids["sara"], "submitted", days_ago=10, applicant="APP-S")
    # Sumsub got Sara's documents 9 days ago and has not decided: stuck
    db(
        "INSERT INTO kyc_webhook_events (event_key, provider, applicant_id, type, created_at)"
        " VALUES ('k1', 'sumsub', 'APP-S', 'applicantPending', now() - interval '9 days')"
    )
    # Ali opened Sumsub 20 days ago and never sent anything: waits on him, not stuck
    _kyc(db, ids["ali"], "submitted", days_ago=20, applicant="APP-A")
    # Rita's documents reached Sumsub 31 days ago and were rejected; she retried yesterday and
    # has sent nothing new: not stuck
    _kyc(db, ids["rita"], "submitted", days_ago=1, applicant="APP-R")
    db(
        "INSERT INTO kyc_webhook_events (event_key, provider, applicant_id, type, created_at)"
        " VALUES ('k2', 'sumsub', 'APP-R', 'applicantPending', now() - interval '31 days')"
    )
    _kyc(db, ids["nour"], "submitted", days_ago=1, applicant="APP-N", manual=True)
    # an account from before verification rows were made at sign-up
    db("DELETE FROM kyc_verifications WHERE user_id = :u", u=ids["old"])
    return ids


@pytest.mark.asyncio
async def test_the_register_counts_each_state_and_what_needs_a_person(client, db):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    ids = await _seed(client, db)

    r = (await _get(client, admin, "/verification")).json()
    # staff accounts and the test account are not in it
    assert r["counts"] == {"verified": 1, "rejected": 1, "submitted": 4, "none": 1}
    assert r["needs_attention"] == {"none": 1, "rejected": 1, "manual_review": 1, "stuck": 1}
    by = {x["name"]: x for x in r["rows"]}
    assert set(by) == {
        "Laila Hassan", "Omar Said", "Sara Broker", "Nour Ali", "Old Account", "Ali Left",
        "Rita Retry",
    }  # fmt: skip
    assert by["Rita Retry"]["why"] == []
    assert by["Ali Left"]["why"] == [] and by["Sara Broker"]["documents_sent_at"]
    assert by["Sara Broker"]["roles"] == ["investor", "broker"]
    assert by["Sara Broker"]["why"] == ["stuck"]
    assert by["Omar Said"]["rejection_reason"] == "Document unreadable"
    assert by["Old Account"]["state"] == "none" and by["Old Account"]["why"] == ["none"]
    assert by["Laila Hassan"]["why"] == [] and r["opens_sumsub"] is True

    brokers = (await _get(client, admin, "/verification", role="broker")).json()
    assert brokers["total"] == 1
    any_ = (await _get(client, admin, "/verification", attention="any")).json()
    assert any_["total"] == 4
    sub = (await _get(client, admin, "/verification", state="submitted")).json()
    assert sub["total"] == 4
    # each list counted within the state picked
    assert sub["needs_attention"] == {"none": 0, "rejected": 0, "manual_review": 1, "stuck": 1}
    t = (await _get(client, admin, "/verification", include_test="true")).json()
    assert t["counts"]["pending"] == 1  # Tess, still pending
    for bad in ({"role": "admin"}, {"state": "lost"}, {"attention": "x"}):
        assert (await _get(client, admin, "/verification", **bad)).status_code == 422, bad

    csv = await _get(client, admin, "/verification/export.csv", attention="any")
    assert csv.status_code == 200
    assert (
        "documents sent more than 7 days ago, undecided" in csv.text
        and "Laila Hassan" not in csv.text
    )

    # S-17: opening the Sumsub file is logged before the address is given
    o = await client.post(f"/api/v1/cc/verification/{ids['laila']}/sumsub", headers=admin)
    assert o.status_code == 200 and "APP-L" in o.json()["url"]
    assert db("SELECT entity_id FROM audit_log WHERE action = 'cc.sumsub_opened'") == [
        (str(ids["laila"]),)
    ]
    none = await client.post(f"/api/v1/cc/verification/{ids['old']}/sumsub", headers=admin)
    assert none.status_code == 404
    # a staff account is not in the register: its file is not opened from here
    staff_id = db("SELECT id FROM users WHERE email = 'admin@x.com'")[0][0]
    db(
        "UPDATE kyc_verifications SET provider_applicant_id = 'APP-ADMIN' WHERE user_id = :u",
        u=staff_id,
    )
    st = await client.post(f"/api/v1/cc/verification/{staff_id}/sumsub", headers=admin)
    assert st.status_code == 404


@pytest.mark.asyncio
async def test_the_register_needs_compliance_and_the_sumsub_file_needs_document_sight(client, db):
    await staff(client, db, "admin@x.com", admin=True)
    ids = await _seed(client, db)
    comp, _ = await staff(client, db, "comp@x.com", roles=("compliance",))
    assert (await _get(client, comp, "/verification")).status_code == 200
    o = await client.post(f"/api/v1/cc/verification/{ids['laila']}/sumsub", headers=comp)
    assert o.status_code == 200  # compliance sees documents

    db("INSERT INTO staff_roles (key, name, name_ar, sort) VALUES ('kv', 'Kv', 'تحقق', 99)")
    db("INSERT INTO staff_role_areas (role_key, area, access) VALUES ('kv', 'compliance', 'view')")
    kv, _ = await staff(client, db, "kv@x.com", roles=("kv",))
    r = (await _get(client, kv, "/verification")).json()
    assert r["opens_sumsub"] is False and "Laila" not in str(r)  # names hidden too
    # the applicant reference and the reviewer's words are identity-file data
    assert "APP-L" not in str(r) and "Document unreadable" not in str(r)
    o = await client.post(f"/api/v1/cc/verification/{ids['laila']}/sumsub", headers=kv)
    assert o.status_code == 403
    assert (await _get(client, kv, "/verification/export.csv")).status_code == 403

    fin, _ = await staff(client, db, "fin@x.com", roles=("finance",))
    assert (await _get(client, fin, "/verification")).status_code == 403
