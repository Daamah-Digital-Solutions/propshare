"""R2, service providers' fees (FEE-1 … FEE-7): entered by hand, read from a file (dry run first,
each row once), read from Stripe, estimated from our own records; posted to one expense; set
against the revenue lines each provider serves."""

from __future__ import annotations

import datetime as dt

from app.services.control import rec_fees
from app.tests.cc_helpers import staff

R = "/api/v1/cc/records"


def _prov(db, name: str) -> str:
    return str(db("SELECT id FROM providers WHERE name=:n", n=name)[0][0])


async def _fin(client, db):
    hf, fid = await staff(client, db, "fin-f@x.com", roles=("finance",))
    hf2, _ = await staff(client, db, "fin-g@x.com", roles=("finance",))
    return hf, hf2, fid


async def test_manual_fee_refund_adjustment_void_and_payment_link(client, db):
    hf, _hf2, _ = await _fin(client, db)
    inv = db(
        "INSERT INTO users (email, full_name) VALUES ('payer@x.com', 'Payer One') RETURNING id"
    )[0][0]
    prop = db(
        "INSERT INTO properties (title, location, property_type, total_value, unit_price, slug,"
        " status, total_units, available_units) VALUES ('Tower A', 'Dubai', 'residential', 10000,"
        " 100, 'tower-a', 'active', 100, 80) RETURNING id"
    )[0][0]
    i = db(
        "INSERT INTO investments (user_id, property_id, units, amount, status, confirmed_at)"
        " VALUES (:u, :p, 1, 100, 'confirmed', now()) RETURNING id",
        u=inv,
        p=prop,
    )[0][0]
    pay = db(
        "INSERT INTO payments (user_id, provider, amount, currency, status, purpose,"
        " related_investment_id, provider_payment_id) "
        "VALUES (:u, 'paypal', 100, 'USD', 'succeeded', 'investment', :i, 'PP-1') RETURNING id",
        u=inv,
        i=i,
    )[0][0]
    paypal = _prov(db, "PayPal")
    f = await client.post(
        f"{R}/fees",
        headers=hf,
        json={
            "provider_id": paypal,
            "service": "Payments",
            "amount": "3.20",
            "gross_amount": "100",
            "payment_id": str(pay),
            "source_ref": "PP-TX-1",
            "payment_status": "deducted",
        },
    )
    assert f.status_code == 200, f.text
    d = f.json()
    assert d["ref"].startswith("FEE-") and d["net_amount"] == "96.80" and d["cost_usd"] == "3.20"
    assert d["investor"]["name"] == "Payer One" and d["property"]["title"] == "Tower A"
    # the same reference for the provider is refused
    dup = await client.post(
        f"{R}/fees",
        headers=hf,
        json={"provider_id": paypal, "amount": "1", "source_ref": "PP-TX-1"},
    )
    assert dup.status_code == 409 and dup.json()["error"]["code"] == "CC_FEE_DUPLICATE"
    # a refund lowers the cost; only an adjustment is negative
    assert (
        await client.post(
            f"{R}/fees", headers=hf, json={"provider_id": paypal, "kind": "refund", "amount": "-1"}
        )
    ).status_code == 422
    await client.post(
        f"{R}/fees", headers=hf, json={"provider_id": paypal, "kind": "refund", "amount": "1.20"}
    )
    adj = await client.post(
        f"{R}/fees",
        headers=hf,
        json={"provider_id": paypal, "kind": "adjustment", "amount": "-0.50"},
    )
    assert adj.status_code == 200 and adj.json()["cost_usd"] == "-0.50"
    lst = (await client.get(f"{R}/fees?provider={paypal}", headers=hf)).json()
    assert lst["total"] == 3 and lst["totals"]["cost_usd"] == "1.50"
    # voided with its reason: kept, counted nowhere
    assert (
        await client.post(f"{R}/fees/{adj.json()['id']}/void", headers=hf, json={})
    ).status_code == 422
    v = await client.post(
        f"{R}/fees/{adj.json()['id']}/void", headers=hf, json={"reason": "Entered twice"}
    )
    assert v.status_code == 200 and v.json()["void_reason"] == "Entered twice"
    assert (await client.get(f"{R}/fees?provider={paypal}", headers=hf)).json()["totals"][
        "cost_usd"
    ] == "2.00"
    assert (await client.get(f"{R}/fees?provider={paypal}&void=all", headers=hf)).json()[
        "total"
    ] == 3
    # an executive sees the payer masked
    he, _ = await staff(client, db, "exe-f@x.com", roles=("executive",))
    seen = (await client.get(f"{R}/fees/{d['id']}", headers=he)).json()
    assert seen["investor"]["email"] != "payer@x.com"
    # changes are audited with before and after
    ch = await client.patch(f"{R}/fees/{d['id']}", headers=hf, json={"invoice_date": "2026-12-05"})
    assert ch.status_code == 200
    hist = [h for h in ch.json()["history"] if h["action"] == "cc.fee_changed"]
    assert hist and hist[0]["after"] == {"invoice_date": "2026-12-05"}


async def test_file_import_dry_run_then_once(client, db):
    hf, _hf2, _ = await _fin(client, db)
    tpl = await client.get(f"{R}/fees/template.csv", headers=hf)
    assert tpl.status_code == 200 and tpl.content.decode("utf-8-sig").startswith(
        "provider,service,kind"
    )
    body = (
        b"provider,service,kind,fee_date,currency,amount,tax,reference\n"
        b"PayPal,Payments,fee,2026-12-01,USD,3.20,0,PP-A\n"
        b"PayPal,Payments,fee,2026-12-02,USD,2.10,0,PP-B\n"
        b"PayPal,Payments,fee,2026-12-02,USD,2.10,0,PP-B\n"
        b"Nobody,Payments,fee,2026-12-02,USD,2.10,0,X-1\n"
        b"PayPal,Payments,fee,2026-12-03,USD,abc,0,PP-C\n"
    )
    dry = await client.post(
        f"{R}/fees/import",
        headers=hf,
        files={"file": ("fees.csv", body, "text/csv")},
        data={"commit": "false"},
    )
    assert dry.status_code == 200, dry.text
    assert dry.json()["summary"] == {"new": 2, "added": 0, "already_recorded": 1, "error": 2}
    assert db("SELECT count(*) FROM provider_fees")[0][0] == 0
    go = await client.post(
        f"{R}/fees/import",
        headers=hf,
        files={"file": ("fees.csv", body, "text/csv")},
        data={"commit": "true"},
    )
    assert go.json()["summary"] == {"new": 0, "added": 2, "already_recorded": 1, "error": 2}
    again = await client.post(
        f"{R}/fees/import",
        headers=hf,
        files={"file": ("fees.csv", body, "text/csv")},
        data={"commit": "true"},
    )
    assert (
        again.json()["summary"]["added"] == 0 and again.json()["summary"]["already_recorded"] == 3
    )
    assert db("SELECT count(*) FROM provider_fees WHERE source='file'")[0][0] == 2
    assert (
        await client.post(
            f"{R}/fees/import", headers=hf, files={"file": ("fees.txt", body, "text/plain")}
        )
    ).status_code == 415


async def test_estimates_post_and_cost_report(client, db, monkeypatch):
    hf, hf2, _ = await _fin(client, db)
    np_id, sumsub = _prov(db, "NOWPayments"), _prov(db, "Sumsub")
    u = db("INSERT INTO users (email) VALUES ('c@x.com') RETURNING id")[0][0]
    for n in range(2):
        db(
            "INSERT INTO payments (user_id, provider, amount, currency, status, purpose,"
            " provider_payment_id) VALUES (:u, 'nowpayments', 200, 'USD', 'succeeded', 'deposit',"
            " :p)",
            u=u,
            p=f"np{n}",
        )
    # no agreed rate: nothing estimated, and said so
    first = await client.post(f"{R}/fees/estimate/nowpayments", headers=hf, json={})
    assert first.json()["without_rate"] == 2 and first.json()["added"] == 0
    await client.post(
        f"{R}/providers/{np_id}/rates",
        headers=hf,
        json={
            "service": "Crypto payments",
            "basis": "transaction",
            "percent": "0.5",
            "price": "0",
            "effective_from": "2026-01-01",
        },
    )
    est = await client.post(f"{R}/fees/estimate/nowpayments", headers=hf, json={})
    assert est.json()["added"] == 2
    assert (await client.post(f"{R}/fees/estimate/nowpayments", headers=hf, json={})).json()[
        "already_recorded"
    ] == 2
    rows = (await client.get(f"{R}/fees?provider={np_id}", headers=hf)).json()["rows"]
    assert {r["amount"] for r in rows} == {"1.00"} and all(r["estimated"] for r in rows)
    # Sumsub: the month's reviewed applicants x the price
    month = dt.date.today().strftime("%Y-%m")
    for a in ("a1", "a2", "a2"):
        db(
            "INSERT INTO kyc_webhook_events (event_key, provider, applicant_id, type) VALUES (:k,"
            " 'sumsub', :a, 'applicantReviewed')",
            k=f"{a}-{db('SELECT gen_random_uuid()')[0][0]}",
            a=a,
        )
    assert (
        await client.post(f"{R}/fees/estimate/sumsub", headers=hf, json={"month": month})
    ).json()["error"]["code"] == "CC_NO_RATE"
    await client.post(
        f"{R}/providers/{sumsub}/rates",
        headers=hf,
        json={
            "service": "Verification",
            "basis": "verification",
            "price": "1.50",
            "effective_from": "2026-01-01",
        },
    )
    s1 = (await client.post(f"{R}/fees/estimate/sumsub", headers=hf, json={"month": month})).json()
    assert (s1["verifications"], s1["amount"], s1["result"]) == (2, "3.00", "added")
    db(
        "INSERT INTO kyc_webhook_events (event_key, provider, applicant_id, type) VALUES ('k3',"
        " 'sumsub', 'a3', 'applicantReviewed')"
    )
    s2 = (await client.post(f"{R}/fees/estimate/sumsub", headers=hf, json={"month": month})).json()
    assert (s2["amount"], s2["result"], s2["fee"]) == ("4.50", "updated", s1["fee"])
    # post the NOWPayments fees to one expense; they then count through it
    ids = [r["id"] for r in rows]
    mixed = await client.post(
        f"{R}/fees/post",
        headers=hf,
        json={
            "fee_ids": ids
            + [db("SELECT id FROM provider_fees WHERE provider_id=:p", p=sumsub)[0][0].__str__()]
        },
    )
    assert mixed.status_code == 422 and mixed.json()["error"]["code"] == "CC_FEE_MIXED"
    e = await client.post(f"{R}/fees/post", headers=hf, json={"fee_ids": ids})
    assert e.status_code == 200, e.text
    assert (e.json()["source"], e.json()["total"], e.json()["status"]) == ("fee", "2.00", "draft")
    assert e.json()["category"]["name"] == "Service provider fees"
    assert (
        await client.post(f"{R}/fees/post", headers=hf, json={"fee_ids": ids})
    ).status_code == 409
    assert (
        await client.patch(f"{R}/fees/{ids[0]}", headers=hf, json={"amount": "5"})
    ).status_code == 409
    assert (
        await client.post(f"{R}/fees/{ids[0]}/void", headers=hf, json={"reason": "x"})
    ).status_code == 409
    posted = (await client.get(f"{R}/fees?posted=yes", headers=hf)).json()
    assert posted["total"] == 2 and all(
        r["expense"]["id"] == e.json()["id"] for r in posted["rows"]
    )
    # cost against revenue: NOWPayments serves the purchase fee line
    await client.patch(
        f"{R}/providers/{np_id}", headers=hf, json={"revenue_kinds": ["purchase_fee"]}
    )
    prop = db(
        "INSERT INTO properties (title, location, property_type, total_value, unit_price, slug,"
        " status, total_units, available_units) VALUES ('Tower B', 'Dubai', 'residential', 10000,"
        " 100, 'tower-b', 'active', 100, 80) RETURNING id"
    )[0][0]
    db(
        "INSERT INTO investments (user_id, property_id, units, amount, platform_fee_amount,"
        " status, confirmed_at) VALUES (:u, :p, 1, 100, 5, 'confirmed', now())",
        u=u,
        p=prop,
    )
    rep = (await client.get(f"{R}/fees/costs", headers=hf)).json()
    np_row = next(g for g in rep["providers"] if g["provider"]["name"] == "NOWPayments")
    assert (np_row["cost_usd"], np_row["revenue_usd"], np_row["margin_usd"]) == (
        "2.00",
        "5.00",
        "3.00",
    )
    csvr = await client.get(f"{R}/fees/costs.csv", headers=hf)
    assert csvr.status_code == 200 and "NOWPayments" in csvr.content.decode("utf-8-sig")
    assert (await client.get(f"{R}/fees/export.csv", headers=hf)).status_code == 200


async def test_stripe_balance_transactions(client, db, monkeypatch):
    from app.core.config import get_settings

    hf, _hf2, _ = await _fin(client, db)
    u = db("INSERT INTO users (email) VALUES ('s@x.com') RETURNING id")[0][0]
    pay = db(
        "INSERT INTO payments (user_id, provider, amount, currency, status, purpose,"
        " provider_payment_id) VALUES (:u, 'stripe', 100, 'USD', 'succeeded', 'deposit', 'cs_1')"
        " RETURNING id",
        u=u,
    )[0][0]
    monkeypatch.setattr(get_settings(), "stripe_secret_key", "sk_test_x")
    pages = [
        {
            "has_more": True,
            "data": [
                {
                    "id": "txn_1",
                    "type": "charge",
                    "amount": 10000,
                    "fee": 320,
                    "net": 9680,
                    "currency": "usd",
                    "created": 1765000000,
                    "fee_details": [],
                    "source": {
                        "id": "ch_1",
                        "payment_intent": {"id": "pi_1", "metadata": {"payment_id": str(pay)}},
                    },
                },
                {
                    "id": "txn_2",
                    "type": "payout",
                    "amount": -5000,
                    "fee": 0,
                    "net": -5000,
                    "currency": "usd",
                    "created": 1765000000,
                    "source": "po_1",
                },
            ],
        },
        {
            "has_more": False,
            "data": [
                {
                    "id": "txn_3",
                    "type": "refund",
                    "amount": -10000,
                    "fee": -20,
                    "net": -9980,
                    "currency": "usd",
                    "created": 1765100000,
                    "fee_details": [],
                    "source": {"id": "re_1"},
                },
                {
                    "id": "txn_4",
                    "type": "stripe_fee",
                    "amount": -200,
                    "fee": 0,
                    "net": -200,
                    "currency": "usd",
                    "created": 1765100000,
                    "source": None,
                },
            ],
        },
    ]
    calls = []

    async def fake(params):
        calls.append(dict(params))
        return pages[len(calls) - 1] if len(calls) <= 2 else {"has_more": False, "data": []}

    monkeypatch.setattr(rec_fees, "_stripe_page", fake)
    r = await client.post(f"{R}/fees/stripe", headers=hf, json={"since": "2025-12-01"})
    assert r.status_code == 200, r.text
    assert r.json() == {"added": 3, "already_recorded": 0, "no_fee": 1}
    assert calls[1]["starting_after"] == "txn_2"
    got = {
        x[0]: x[1:]
        for x in db(
            "SELECT source_ref, kind, amount, gross_amount, net_amount, payment_id FROM"
            " provider_fees"
        )
    }
    assert (
        got["txn_1"][0] == "fee"
        and str(got["txn_1"][1]) == "3.20"
        and str(got["txn_1"][3]) == "96.80"
        and got["txn_1"][4] == pay
    )
    assert got["txn_3"][0] == "refund" and str(got["txn_3"][1]) == "0.20"
    assert got["txn_4"][0] == "fee" and str(got["txn_4"][1]) == "2.00"
    calls.clear()
    again = await client.post(f"{R}/fees/stripe", headers=hf, json={"since": "2025-12-01"})
    assert again.json()["already_recorded"] == 3 and again.json()["added"] == 0
