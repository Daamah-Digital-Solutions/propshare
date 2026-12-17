"""S-32 / S-37: bank accounts and the withdrawals desk, to read (P4-4)."""

from __future__ import annotations

import json

import pytest

from app.tests.cc_helpers import staff
from app.tests.test_cc_markets_db import _get, _register


async def _seed(client, db) -> dict:
    laila = await _register(client, db, "laila@inv.com", "Laila Hassan")
    tess = await _register(client, db, "tess@inv.com", "Tess Test")
    db("UPDATE users SET is_test = true WHERE id = :u", u=tess)
    acct = db(
        "INSERT INTO platform_bank_accounts (bank_name, account_holder, iban) VALUES"
        " ('Emirates NBD', 'Capimax', 'AE070331234567890123456') RETURNING id"
    )[0][0]
    for status, amount in (("succeeded", 1000), ("pending", 300)):
        db(
            "INSERT INTO payments (user_id, provider, amount, currency, status, purpose,"
            " payment_method, raw_payload) VALUES (:u, 'manual_bank', :a, 'USD', :s, 'deposit',"
            " 'bank_transfer', CAST(:r AS jsonb))",
            u=laila,
            a=amount,
            s=status,
            r=json.dumps({"platform_account_id": str(acct), "reference": "R1"}),
        )
    bank = db(
        "INSERT INTO user_bank_accounts (user_id, account_holder, bank_name, iban) VALUES"
        " (:u, 'Laila Hassan', 'ADCB', 'AE450030000123456789012') RETURNING id",
        u=laila,
    )[0][0]
    coin = db(
        "INSERT INTO user_crypto_wallets (user_id, network, address) VALUES"
        " (:u, 'USDT-TRC20', 'TXyz1234567890abcdef') RETURNING id",
        u=laila,
    )[0][0]
    db(
        "INSERT INTO user_bank_accounts (user_id, account_holder, bank_name, iban) VALUES"
        " (:u, 'Tess Test', 'Test Bank', 'XX00') ",
        u=tess,
    )
    rows = {}
    for key, status, amount, fee, extra in (
        ("paid", "completed", 500, 5, {"bank_account_id": bank, "transfer_reference": "FT-77"}),
        ("review", "pending_review", 200, 0, {"crypto_wallet_id": coin}),
        ("failed", "failed", 50, 0, {}),
    ):
        rows[key] = db(
            "INSERT INTO withdrawals (user_id, amount, fee, method, provider, status, reference,"
            " bank_account_id, crypto_wallet_id, transfer_reference, destination, completed_at)"
            " VALUES (:u, :a, :f, :m, 'manual', :s, :ref, :b, :c, :t, CAST(:dest AS jsonb),"
            " CASE WHEN CAST(:s AS text) = 'completed' THEN now() END) RETURNING id",
            u=laila,
            a=amount,
            f=fee,
            m="crypto" if "crypto_wallet_id" in extra else "bank",
            s=status,
            ref=f"WD-{key.upper()}",
            b=extra.get("bank_account_id"),
            c=extra.get("crypto_wallet_id"),
            t=extra.get("transfer_reference"),
            # the details copied from the saved account, as a manual payout keeps them
            dest=json.dumps(
                {"iban": "AE450030000123456789012"}
                if "bank_account_id" in extra
                else {"address": "TXyz1234567890abcdef", "network": "USDT-TRC20"}
                if "crypto_wallet_id" in extra
                else {}
            ),
        )[0][0]
    db(
        "INSERT INTO withdrawals (user_id, amount, method, provider, status)"
        " VALUES (:u, 9, 'bank', 'manual', 'pending_review')",
        u=tess,
    )
    return {"laila": laila, "acct": acct, "bank": bank, "coin": coin, **rows}


@pytest.mark.asyncio
async def test_accounts_show_where_money_came_in_and_went_out(client, db):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    ids = await _seed(client, db)
    r = (await _get(client, admin, "/bank/accounts")).json()
    [p] = r["platform"]
    assert (p["deposits_claimed"], p["deposits_confirmed"], p["confirmed_amount"]) == (
        2,
        1,
        "1000.00",
    )
    assert p["number"] == "AE070331234567890123456"
    assert r["party_banks_total"] == 1 and r["party_wallets_total"] == 1  # Tess left out
    [b] = r["party_banks"]
    assert (b["id"], b["withdrawals"], b["party"]["name"]) == (str(ids["bank"]), 1, "Laila Hassan")
    assert r["party_wallets"][0]["withdrawals"] == 0  # its withdrawal is not paid yet
    t = (await _get(client, admin, "/bank/accounts", include_test="true")).json()
    assert t["party_banks_total"] == 2


@pytest.mark.asyncio
async def test_the_withdrawals_desk_counts_states_and_names_the_account_paid_to(client, db):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    ids = await _seed(client, db)
    r = (await _get(client, admin, "/bank/withdrawals")).json()
    assert r["counts"] == {"completed": 1, "pending_review": 1, "failed": 1}
    assert (r["in_flight"], r["paid_out"]) == ("200.00", "495.00")
    by = {x["reference"]: x for x in r["rows"]}
    paid = by["WD-PAID"]
    assert (paid["net"], paid["transfer_reference"]) == ("495.00", "FT-77")
    assert "AE450030000123456789012" in paid["account"]
    assert "TXyz1234567890abcdef" in by["WD-REVIEW"]["account"]

    fl = (await _get(client, admin, "/bank/withdrawals", state="in_flight")).json()
    assert [x["reference"] for x in fl["rows"]] == ["WD-REVIEW"]
    assert (await _get(client, admin, "/bank/withdrawals", method="crypto")).json()["total"] == 1
    p = (await _get(client, admin, "/bank/withdrawals", party=str(ids["laila"]))).json()
    assert p["total"] == 3
    for bad in ({"state": "x"}, {"method": "cash"}, {"party": "nope"}):
        assert (await _get(client, admin, "/bank/withdrawals", **bad)).status_code == 422, bad

    csv = await _get(client, admin, "/bank/withdrawals/export.csv", state="completed")
    assert csv.status_code == 200 and "WD-PAID" in csv.text and "WD-REVIEW" not in csv.text


@pytest.mark.asyncio
async def test_bank_data_is_masked_for_a_role_that_does_not_see_it(client, db):
    await staff(client, db, "admin@x.com", admin=True)
    await _seed(client, db)
    db("INSERT INTO staff_roles (key, name, name_ar, sort) VALUES ('fv', 'Fv', 'مالية', 99)")
    db("INSERT INTO staff_role_areas (role_key, area, access) VALUES ('fv', 'finance', 'view')")
    fv, _ = await staff(client, db, "fv@x.com", roles=("fv",))
    a = str((await _get(client, fv, "/bank/accounts")).json())
    w = str((await _get(client, fv, "/bank/withdrawals")).json())
    for secret in ("AE070331234567890123456", "AE450030000123456789012", "TXyz1234567890abcdef",
                   "Laila", "FT-77"):  # fmt: skip
        assert secret not in a and secret not in w, secret
    assert (await _get(client, fv, "/bank/withdrawals/export.csv")).status_code == 403

    cs, _ = await staff(client, db, "cs@x.com", roles=("customer_service",))
    for path in ("/bank/accounts", "/bank/withdrawals"):
        assert (await _get(client, cs, path)).status_code == 403, path


# --- the Withdrawals desk in the Control Center (R6: replaces the English-only admin page) ----
@pytest.mark.asyncio
async def test_finance_closes_a_withdrawal_in_the_control_center(client, db):
    from app.tests.test_manual_withdrawals_db import _ask, _bank, _member, _refunds, _wallet

    tok, uid = await _member(client, db, "wdcc@w.com")
    await _bank(client, tok)
    one = (await _ask(client, tok, 70)).json()
    two = (await _ask(client, tok, 30)).json()
    admin, _ = await staff(client, db, "admin@x.com", admin=True)

    f = (await _get(client, admin, f"/bank/withdrawals/{one['withdrawal_id']}")).json()
    assert f["reference"] == one["reference"] and f["state"] == "pending_review"
    pay_to = {x["key"]: x["value"] for x in f["pay_to"]}
    assert pay_to["swift_bic"] == "CIBEEGCX" and pay_to["account_holder"] == "Mona Ali"
    assert f["steps"] == {"processing": True, "paid": True, "failed": True}

    async def step(headers, wid, name, **body):
        return await client.post(
            f"/api/v1/cc/bank/withdrawals/{wid}/{name}", headers=headers, json=body
        )

    # a role that only views finance sees the file, masked, and cannot act
    db("INSERT INTO staff_roles (key, name, name_ar, sort) VALUES ('fv', 'Fv', 'مالية', 99)")
    db("INSERT INTO staff_role_areas (role_key, area, access) VALUES ('fv', 'finance', 'view')")
    fv, _ = await staff(client, db, "fv@x.com", roles=("fv",))
    seen = (await _get(client, fv, f"/bank/withdrawals/{one['withdrawal_id']}")).json()
    assert "CIBEEGCX" not in str(seen) and "Mona Ali" not in str(seen)
    assert seen["steps"] == {"processing": False, "paid": False, "failed": False}
    assert (await step(fv, one["withdrawal_id"], "processing")).status_code == 403
    cs, _ = await staff(client, db, "cs@x.com", roles=("customer_service",))
    assert (await _get(client, cs, f"/bank/withdrawals/{one['withdrawal_id']}")).status_code == 403

    # processing, then paid with the transfer number
    r = await step(admin, one["withdrawal_id"], "processing")
    assert r.status_code == 200 and r.json()["state"] == "processing"
    assert r.json()["steps"]["processing"] is False
    bad = await step(admin, one["withdrawal_id"], "paid", reference=" x ")
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "REFERENCE_REQUIRED"
    r = await step(admin, one["withdrawal_id"], "paid", reference="FT-77")
    paid = r.json()
    assert (paid["state"], paid["transfer_reference"]) == ("completed", "FT-77")
    assert paid["steps"] == {"processing": False, "paid": False, "failed": False}
    assert paid["reviewed_by"] == "admin@x.com"
    assert len(paid["history"]) >= 2 and all(h["by"] for h in paid["history"][-2:])

    # failed: the amount goes back to the wallet, once
    r = await step(admin, two["withdrawal_id"], "failed", reason="The IBAN was refused")
    assert r.status_code == 200 and r.json()["state"] == "failed"
    again = await step(admin, two["withdrawal_id"], "failed", reason="Twice")
    assert again.status_code == 200 and again.json()["state"] == "failed"  # nothing more
    reason = db("SELECT failure_reason FROM withdrawals WHERE id=:w", w=two["withdrawal_id"])
    assert reason[0][0] == "The IBAN was refused"
    assert _refunds(db, two["withdrawal_id"]) == 1
    assert _wallet(db, uid) == (430, 0)
    # given back already: it is not marked paid afterwards
    late = await step(admin, two["withdrawal_id"], "paid", reference="FT-78")
    assert late.status_code == 409

    assert (await step(admin, two["withdrawal_id"], "approve")).status_code == 422
    assert (await _get(client, admin, "/bank/withdrawals/nope")).status_code == 404
    missing = "00000000-0000-0000-0000-000000000000"
    assert (await _get(client, admin, f"/bank/withdrawals/{missing}")).status_code == 404


async def test_a_step_reads_the_withdrawal_under_its_lock_not_an_earlier_copy(client, db, asession):
    """Two people on one withdrawal: the second one's check sees what the first one did, even
    when its session read the row before (a paid withdrawal is never also given back)."""
    import uuid

    from app.core.errors import AppError
    from app.models.withdrawals import Withdrawal
    from app.services import withdrawal_service
    from app.tests.test_manual_withdrawals_db import _ask, _bank, _member, _refunds

    tok, _uid = await _member(client, db, "race@x.com")
    await _bank(client, tok)
    w = (await _ask(client, tok, 50)).json()
    wid = uuid.UUID(w["withdrawal_id"])
    db("UPDATE withdrawals SET status = 'processing' WHERE id = :w", w=wid)  # being paid by hand
    seen = await asession.get(Withdrawal, wid)  # this session holds a copy now
    assert seen.status == "processing"  # a copy on which "failed" would pass
    db("UPDATE withdrawals SET status = 'completed', completed_at = now() WHERE id = :w", w=wid)
    try:
        await withdrawal_service.admin_mark_failed(
            asession, withdrawal_id=wid, actor_id=None, reason="Too late"
        )
    except AppError as e:
        assert e.status_code == 409
    await asession.commit()  # as the route does: whatever the step wrote is kept
    assert _refunds(db, w["withdrawal_id"]) == 0
    assert db("SELECT status FROM withdrawals WHERE id=:w", w=wid)[0][0] == "completed"
