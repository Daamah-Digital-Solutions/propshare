"""Control Center DF-20 — each withdrawal keeps the saved payout account it was paid to.

* a manual withdrawal links the saved bank account or crypto wallet its details were copied from
  (the chosen one, or the member's default); deleting the saved account clears the link and
  keeps the copy;
* 0063 links the withdrawals already made, only when exactly one of the member's own saved
  accounts has the copied details;
* a withdrawal never names both kinds.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy.exc import IntegrityError

from app.tests.conftest import _migration
from app.tests.test_manual_withdrawals_db import _ask, _bank, _h, _member


def _links(db, wid) -> tuple:
    return tuple(
        db("SELECT bank_account_id, crypto_wallet_id FROM withdrawals WHERE id=:w", w=wid)[0]
    )


async def _wallet(client, tok, address="TQn9Y2khEsLJW1ChVWFMSMeRDow5KcbLSE", network="USDT-TRC20"):
    r = await client.post(
        "/api/v1/wallet/crypto-wallets",
        json={"network": network, "address": address, "label": "Main"},
        headers=_h(tok),
    )
    assert r.status_code in (200, 201), r.text
    return r.json()


@pytest.mark.asyncio
async def test_a_withdrawal_links_the_saved_account_it_was_copied_from(client, db):
    tok, _uid = await _member(client, db, "linked@w.com")
    first = await _bank(client, tok)
    r = await _ask(client, tok, 50, payout_method_id=first["id"])
    assert r.status_code == 200, r.text
    by_id = r.json()["withdrawal_id"]
    assert _links(db, by_id) == (uuid.UUID(first["id"]), None)

    # nothing chosen: the default crypto wallet
    wallet = await _wallet(client, tok)
    r = await _ask(client, tok, 40, method="crypto")
    assert r.status_code == 200, r.text
    assert r.json()["provider"] == "manual"
    by_default = r.json()["withdrawal_id"]
    assert _links(db, by_default) == (None, uuid.UUID(wallet["id"]))

    # the member deletes the saved account: the link goes, the copy stays what is paid to
    await client.delete(f"/api/v1/wallet/bank-accounts/{first['id']}", headers=_h(tok))
    assert _links(db, by_id) == (None, None)
    assert db("SELECT destination->>'iban' FROM withdrawals WHERE id=:w", w=by_id)[0][0].endswith(
        "4321"
    )


@pytest.mark.asyncio
async def test_the_migration_links_only_an_unambiguous_saved_account(db, asession):
    def user(email):
        return db("INSERT INTO users (email, full_name) VALUES (:e,'W') RETURNING id", e=email)[0][
            0
        ]

    def bank(uid, iban, number=None):
        return db(
            "INSERT INTO user_bank_accounts (user_id, account_holder, bank_name, iban, "
            "account_number) VALUES (:u, 'W', 'CIB', :i, :n) RETURNING id",
            u=uid,
            i=iban,
            n=number,
        )[0][0]

    def wallet(uid, address, network="USDT-TRC20"):
        return db(
            "INSERT INTO user_crypto_wallets (user_id, network, address) "
            "VALUES (:u, :n, :a) RETURNING id",
            u=uid,
            n=network,
            a=address,
        )[0][0]

    def withdrawal(uid, method, destination, provider="manual"):
        return db(
            "INSERT INTO withdrawals (user_id, amount, method, provider, destination, status) "
            "VALUES (:u, 10, :m, :pr, CAST(:d AS jsonb), 'completed') RETURNING id",
            u=uid,
            m=method,
            pr=provider,
            d=destination,
        )[0][0]

    a, b = user("mig-a@w.com"), user("mig-b@w.com")
    one = bank(a, "EG11")
    bank(a, "EG22")
    bank(a, "EG22")  # the same account saved twice: nothing tells which
    bank(b, "EG33")  # another member's account with the copied details
    by_number = bank(a, None, "100200300")
    trc = wallet(a, "TADDR")
    wallet(a, "EADDR", "USDT-ERC20")
    cases = {
        "bank": (withdrawal(a, "bank", '{"type":"bank","iban":"EG11"}'), (one, None)),
        "twice": (withdrawal(a, "bank", '{"type":"bank","iban":"EG22"}'), (None, None)),
        "not_theirs": (withdrawal(a, "bank", '{"type":"bank","iban":"EG33"}'), (None, None)),
        "connect": (withdrawal(a, "bank", '{"connect_account_id":"acct_1"}'), (None, None)),
        "crypto": (
            withdrawal(a, "crypto", '{"type":"crypto","network":"USDT-TRC20","address":"TADDR"}'),
            (None, trc),
        ),
        "other_network": (
            withdrawal(a, "crypto", '{"type":"crypto","network":"BTC","address":"EADDR"}'),
            (None, None),
        ),
        "number_only": (
            withdrawal(a, "bank", '{"type":"bank","iban":null,"account_number":"100200300"}'),
            (by_number, None),
        ),
        # the copy an older release made of a typed-in address: no network
        "old_typed": (
            withdrawal(a, "crypto", '{"type":"crypto","network":null,"address":"TADDR"}'),
            (None, trc),
        ),
        # an automatic payout never came from a saved account, even to the same address
        "automatic": (
            withdrawal(a, "crypto", '{"address":"TADDR"}', provider="nowpayments"),
            (None, None),
        ),
    }
    for sql in _migration("0063").BACKFILL:
        db(sql)
    assert {k: _links(db, w) for k, (w, _) in cases.items()} == {
        k: want for k, (_, want) in cases.items()
    }
    # one kind at most
    with pytest.raises(IntegrityError):
        db(
            "UPDATE withdrawals SET bank_account_id=:b, crypto_wallet_id=:c WHERE id=:w",
            b=one,
            c=trc,
            w=cases["bank"][0],
        )
