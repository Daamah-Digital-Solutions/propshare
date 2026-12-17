"""The client's five acceptance criteria for the records sections (letter 2026-12-15), one
end-to-end walk each. The sections' own tests go deeper; these follow the criteria's words.

ACC-1  a fee imported or entered by hand, linked to its transaction and to an expense, and
       counted once.
ACC-2  a technical asset with a subscription and a renewal, its documents, and the alert
       before the due date.
ACC-3  an expense with several documents, through review and approval, paid in part then in full.
ACC-4  a rights record for an asset, with its documents, their versions, who is responsible,
       and who may reach it.
ACC-5  the sections' reports and the executive summary match the records; search, filters,
       downloads and the audit log.
"""

from __future__ import annotations

import datetime as dt

from app.services.control import rec_assets
from app.tests.cc_helpers import staff

CC = "/api/v1/cc"
R = f"{CC}/records"
PDF = b"%PDF-1.4\n%%EOF\n"


def _list(db, kind: str, key: str) -> str:
    return str(db("SELECT id FROM cc_lists WHERE kind=:k AND key=:y", k=kind, y=key)[0][0])


def _usd(card_value) -> str:
    """A money card's figure in USD (a card holds one value per currency)."""
    return next(v["value"] for v in card_value if v["currency"] in ("", "USD"))


def _upload(client, headers, section, rid, doc_type, name="doc.pdf", **data):
    return client.post(
        f"{R}/files/{section}/{rid}",
        headers=headers,
        data={"doc_type": doc_type, **data},
        files={"file": (name, PDF, "application/pdf")},
    )


def _store(monkeypatch, tmp_path):
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "storage_dir", str(tmp_path))


async def test_acc_1_a_fee_is_linked_to_its_transaction_and_expense_and_counted_once(client, db):
    hf, _ = await staff(client, db, "acc1-a@x.com", roles=("finance",))
    hf2, _ = await staff(client, db, "acc1-b@x.com", roles=("finance",))
    today = dt.date.today().isoformat()
    paypal = str(db("SELECT id FROM providers WHERE name='PayPal'")[0][0])
    prop = _list(db, "platform", "propshare")
    u = db("INSERT INTO users (email, full_name) VALUES ('payer-1@x.com', 'Payer') RETURNING id")[
        0
    ][0]
    pay = db(
        "INSERT INTO payments (user_id, provider, amount, currency, status, purpose,"
        " provider_payment_id) VALUES (:u, 'paypal', 100, 'USD', 'succeeded', 'deposit', 'PP-9')"
        " RETURNING id",
        u=u,
    )[0][0]
    # by hand, linked to the payment it was taken from
    manual = await client.post(
        f"{R}/fees",
        headers=hf,
        json={"provider_id": paypal, "amount": "3.00", "gross_amount": "100",
              "payment_id": str(pay), "source_ref": "PP-FEE-1", "platform_id": prop,
              "fee_date": today},
    )  # fmt: skip
    assert manual.status_code == 200, manual.text
    linked = db(
        "SELECT payment_id, investor_id FROM provider_fees WHERE id = :f", f=manual.json()["id"]
    )
    assert linked[0] == (pay, u)  # the transaction it was taken from, and who paid it
    # from the provider's statement: the same reference twice is one fee
    body = (
        "provider,service,kind,fee_date,currency,amount,tax,reference\n"
        f"PayPal,Payments,fee,{today},USD,2.00,0,PP-FEE-2\n"
        f"PayPal,Payments,fee,{today},USD,2.00,0,PP-FEE-2\n"
        f"PayPal,Payments,fee,{today},USD,3.00,0,PP-FEE-1\n"
    ).encode()
    imp = await client.post(
        f"{R}/fees/import", headers=hf, files={"file": ("fees.csv", body, "text/csv")},
        data={"commit": "true"},
    )  # fmt: skip
    assert imp.json()["summary"] == {"new": 0, "added": 1, "already_recorded": 2, "error": 0}
    fees = (await client.get(f"{R}/fees", headers=hf, params={"provider": paypal})).json()
    assert fees["total"] == 2 and fees["totals"]["cost_usd"] == "5.00"
    db("UPDATE provider_fees SET platform_id = :p", p=prop)
    before = (
        await client.get(f"{R}/result", headers=hf, params={"start": today, "end": today})
    ).json()
    assert (before["fees"]["usd"], before["expenses"]["usd"]) == ("5.00", "0.00")

    # posted to one expense: then counted through the expense, never twice
    e = await client.post(
        f"{R}/fees/post", headers=hf, json={"fee_ids": [r["id"] for r in fees["rows"]]}
    )
    assert e.status_code == 200, e.text
    eid = e.json()["id"]
    await client.patch(
        f"{R}/expenses/{eid}", headers=hf, json={"platform_id": prop, "expense_date": today}
    )
    await client.post(f"{R}/expenses/{eid}/submit", headers=hf, json={})
    ok = await client.post(f"{R}/expenses/{eid}/approve", headers=hf2, json={})
    assert ok.status_code == 200 and ok.json()["status"] == "approved", ok.text
    after = (
        await client.get(f"{R}/result", headers=hf, params={"start": today, "end": today})
    ).json()
    assert (after["fees"]["usd"], after["expenses"]["usd"]) == ("0.00", "5.00")
    assert after["result_usd"] == before["result_usd"]  # the same 5, counted once
    linked = (await client.get(f"{R}/expenses/{eid}", headers=hf)).json()
    assert {f["id"] for f in linked["fees"]} == {r["id"] for r in fees["rows"]}
    # a posted fee is changed through its expense only
    again = await client.post(
        f"{R}/fees/post", headers=hf, json={"fee_ids": [fees["rows"][0]["id"]]}
    )
    assert again.status_code == 409


async def test_acc_2_an_asset_subscription_and_renewal_alert_before_it_is_due(
    client, db, asession, monkeypatch, tmp_path
):
    _store(monkeypatch, tmp_path)
    ht, tid = await staff(client, db, "acc2@x.com", roles=("technology",))
    on = dt.date.today()
    a = await client.post(
        f"{R}/assets",
        headers=ht,
        json={"name": "Hostinger VPS", "category_id": _list(db, "asset_category", "vps"),
              "platform_ids": [_list(db, "platform", "propshare")], "owner_id": str(tid),
              "subscription_no": "VPS-187", "billing_cycle": "monthly", "cost": "20",
              "start_date": "2026-01-01", "end_date": (on + dt.timedelta(days=12)).isoformat(),
              "secret_vault": "Company password manager", "secret_ref": "vault://ops/vps"},
    )  # fmt: skip
    assert a.status_code == 200, a.text
    d = a.json()
    assert d["subscription_no"] == "VPS-187" and d["next_renewal"]["ref"].startswith("RNW-")
    for kind in ("contract", "invoice"):
        up = await _upload(client, ht, "asset", d["id"], kind, f"{kind}.pdf")
        assert up.status_code == 200, up.text
    assert len((await client.get(f"{R}/files/asset/{d['id']}", headers=ht)).json()) == 2
    # 12 days before the due date: the 15-day alert goes to the asset's owner, once
    assert await rec_assets.run_alerts(asession, on) == 1
    await asession.commit()
    assert await rec_assets.run_alerts(asession, on) == 0
    await asession.commit()  # the alert run holds the renewal row until it commits
    n = db("SELECT count(*) FROM notifications WHERE user_id=:u AND type='cc_renewal_due'", u=tid)
    assert n[0][0] == 1
    up = (await client.get(f"{R}/assets/renewals", headers=ht)).json()
    assert [r["days_left"] for r in up["rows"]] == [12]
    # renewed: the next one is opened
    done = await client.post(
        f"{R}/renewals/{d['next_renewal']['id']}/done", headers=ht,
        json={"new_end_date": (on + dt.timedelta(days=42)).isoformat()},
    )  # fmt: skip
    assert done.status_code == 200 and done.json()["shown_status"] == "active", done.text


async def test_acc_3_an_expense_with_documents_review_approval_and_payments(
    client, db, monkeypatch, tmp_path
):
    _store(monkeypatch, tmp_path)
    hf, _ = await staff(client, db, "acc3-a@x.com", roles=("finance",))
    hf2, _ = await staff(client, db, "acc3-b@x.com", roles=("finance",))
    today = dt.date.today().isoformat()
    e = (
        await client.post(
            f"{R}/expenses",
            headers=hf,
            json={
                "expense_date": today,
                "description": "Legal review",
                "category_id": _list(db, "expense_category", "technology"),
                "platform_id": _list(db, "platform", "propshare"),
                "amount": "1000",
                "entity_id": _list(db, "entity", "operating_company"),
            },
        )  # fmt: skip
    ).json()
    for kind in ("invoice", "contract", "purchase_order"):
        assert (
            await _upload(client, hf, "expense", e["id"], kind, f"{kind}.pdf")
        ).status_code == 200
    assert (await client.post(f"{R}/expenses/{e['id']}/submit", headers=hf, json={})).json()[
        "status"
    ] == "in_review"
    assert (
        await client.post(f"{R}/expenses/{e['id']}/approve", headers=hf, json={})
    ).status_code == 403
    assert (await client.post(f"{R}/expenses/{e['id']}/approve", headers=hf2, json={})).json()[
        "status"
    ] == "approved"
    p1 = (
        await client.post(
            f"{R}/expenses/{e['id']}/payments", headers=hf, json={"amount": "400", "paid_on": today}
        )
    ).json()
    assert (p1["status"], p1["paid"], p1["remaining"]) == ("partly_paid", "400.00", "600.00")
    p2 = (
        await client.post(
            f"{R}/expenses/{e['id']}/payments", headers=hf, json={"amount": "600", "paid_on": today}
        )
    ).json()
    assert (p2["status"], p2["remaining"]) == ("paid", "0.00")
    full = (await client.get(f"{R}/expenses/{e['id']}", headers=hf)).json()
    assert len(full["files"]) == 3 and len(full["payments"]) == 2
    actions = {h["action"] for h in full["history"]}
    assert {"cc.expense_submitted", "cc.expense_approved", "cc.expense_paid"} <= actions


async def test_acc_4_a_right_over_an_asset_with_documents_versions_and_access(
    client, db, monkeypatch, tmp_path
):
    _store(monkeypatch, tmp_path)
    hadm, _ = await staff(client, db, "acc4-adm@x.com", admin=True)
    hrv, _ = await staff(client, db, "acc4-rev@x.com", roles=("rights_review",))
    ht, tid = await staff(client, db, "acc4-tech@x.com", roles=("technology",))
    hcs, _ = await staff(client, db, "acc4-cs@x.com", roles=("customer_service",))
    asset = (
        await client.post(f"{R}/assets", headers=ht, json={"name": "capimaxpropshare.com"})
    ).json()
    r = await client.post(
        f"{R}/rights",
        headers=hadm,
        json={"title": "The PropShare domain", "subject_type": "domain", "right_type": "ownership",
              "holder": "Capimax Group", "asset_id": asset["id"], "responsible_id": str(tid)},
    )  # fmt: skip
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["responsible"]["id"] == str(tid) and d["asset"]["id"] == asset["id"]
    needed = [i["doc_type"] for i in d["completeness"]["needed"]]
    files = {}
    for kind in needed:
        files[kind] = (await _upload(client, hadm, "right", d["id"], kind, f"{kind}.pdf")).json()[
            "id"
        ]
    for fid in files.values():
        assert (
            await client.post(f"{R}/file/{fid}/review", headers=hrv, json={"decision": "approved"})
        ).status_code == 200
    assert (await client.get(f"{R}/rights/{d['id']}", headers=hadm)).json()["completeness"][
        "complete"
    ] is True
    # a new version replaces the old one and waits for its own approval
    kind = needed[0]
    v2 = await _upload(client, hadm, "right", d["id"], kind, "v2.pdf", replaces=files[kind])
    assert v2.status_code == 200 and v2.json()["version"] == 2, v2.text
    assert (await client.get(f"{R}/rights/{d['id']}", headers=hadm)).json()["completeness"][
        "complete"
    ] is False
    # the asset's file shows its rights; who may reach the right
    assert [
        x["id"]
        for x in (await client.get(f"{R}/assets/{asset['id']}", headers=ht)).json()["rights"]
    ] == [d["id"]]
    assert (await client.get(f"{R}/rights/{d['id']}", headers=ht)).status_code == 200  # reads
    assert (
        await client.patch(f"{R}/rights/{d['id']}", headers=ht, json={"holder": "x"})
    ).status_code == 403
    assert (
        await client.post(
            f"{R}/file/{files[needed[-1]]}/review", headers=ht, json={"decision": "approved"}
        )
    ).status_code == 403
    assert (await client.get(f"{R}/rights/{d['id']}", headers=hcs)).status_code == 403
    assert (await client.get(f"{R}/rights", headers=hcs)).status_code == 403


async def test_acc_5_reports_and_the_summary_match_the_records(client, db):
    hf, _ = await staff(client, db, "acc5-a@x.com", roles=("finance",))
    hf2, _ = await staff(client, db, "acc5-b@x.com", roles=("finance",))
    he, _ = await staff(client, db, "acc5-exe@x.com", roles=("executive",))
    today = dt.date.today().isoformat()
    prop, brx = _list(db, "platform", "propshare"), _list(db, "platform", "brx")
    cat = _list(db, "expense_category", "technology")
    ent = _list(db, "entity", "operating_company")
    refs = []
    for desc, amount, platform in (
        ("Servers", "300", prop),
        ("Ads", "200", prop),
        ("BRX ads", "100", brx),
    ):
        e = (
            await client.post(
                f"{R}/expenses",
                headers=hf,
                json={
                    "expense_date": today,
                    "description": desc,
                    "category_id": cat,
                    "entity_id": ent,
                    "platform_id": platform,
                    "amount": amount,
                },
            )
        ).json()
        await client.post(f"{R}/expenses/{e['id']}/submit", headers=hf, json={})
        await client.post(f"{R}/expenses/{e['id']}/approve", headers=hf2, json={})
        refs.append(e["ref"])
    first = db("SELECT id FROM expenses WHERE ref=:r", r=refs[0])[0][0]
    await client.post(
        f"{R}/expenses/{first}/payments", headers=hf, json={"amount": "120", "paid_on": today}
    )
    period = {"start": today, "end": today}

    # the register, filtered, adds up to its records
    lst = (
        await client.get(f"{R}/expenses", headers=hf, params={**period, "status": "counted"})
    ).json()
    assert lst["total"] == 3
    assert (
        lst["totals"]["due_usd"],
        lst["totals"]["paid_usd"],
        lst["totals"]["remaining_usd"],
    ) == ("600.00", "120.00", "480.00")
    only = (
        await client.get(f"{R}/expenses", headers=hf, params={**period, "platform": brx})
    ).json()
    assert [r["ref"] for r in only["rows"]] == [refs[2]]
    # the executive summary shows the same figures, and each card's records
    cards = {
        c["key"]: c
        for c in (await client.get(f"{CC}/dashboard/costs", headers=he, params=period)).json()[
            "cards"
        ]
    }
    for key, value in (
        ("expenses_due", "600.00"),
        ("expenses_paid", "120.00"),
        ("expenses_left", "480.00"),
    ):
        assert _usd(cards[key]["value"]) == value, (key, cards[key]["value"])
    rec = (await client.get(f"{CC}/kpis/expenses_due/records", headers=he, params=period)).json()
    assert rec["total"] == 3
    # the section's report (R-30) holds every record; the download is logged
    dl = await client.get(f"{R}/expenses/export.csv", headers=hf, params=period)
    assert dl.status_code == 200
    text = dl.content.decode("utf-8-sig")
    assert all(ref in text for ref in refs)
    logged = db(
        "SELECT after->>'rows' FROM audit_log WHERE after->>'list' IS NOT NULL"
        " AND actor_id = (SELECT id FROM users WHERE email = 'acc5-a@x.com')"
    )
    assert [r[0] for r in logged] == ["3"]  # the download, with its three records
    lib = {r["code"] for r in (await client.get(f"{CC}/reports", headers=hf)).json()["reports"]}
    assert {"R-30", "R-31", "R-32", "R-33", "R-34", "R-38"} <= lib
    # search finds the record by its reference; the audit log shows its approval
    s = (await client.get(f"{CC}/search", headers=hf, params={"q": refs[1]})).json()
    found = next(g for g in s["groups"] if g["type"] == "expense")
    assert [i["title"].split(" · ")[0] for i in found["items"]] == [refs[1]]
    hadm, _ = await staff(client, db, "acc5-adm@x.com", admin=True)
    log = (
        await client.get(f"{CC}/audit", headers=hadm, params={"action": "cc.expense_approved"})
    ).json()
    assert log["total"] == 3
