"""R1, the expense register (EXP-1 … EXP-9, EXP-LINK; acceptance ACC-3): an expense is entered,
documented, reviewed, approved within the approver's limit by someone other than who entered
it, paid in parts, corrected with a reason, split over platforms, repeated on a schedule and
reported due / paid / remaining in USD at the rate kept on the record."""

from __future__ import annotations

import csv
import datetime as dt
import io

from app.services.control import rec_expenses
from app.tests.cc_helpers import staff

R = "/api/v1/cc/records"
PDF = b"%PDF-1.4\n%%EOF\n"


def _list(db, kind: str, key: str) -> str:
    return str(db("SELECT id FROM cc_lists WHERE kind=:k AND key=:y", k=kind, y=key)[0][0])


def _base(db, **over) -> dict:
    return {
        "expense_date": dt.date.today().isoformat(),
        "description": "Hosting for December",
        "category_id": _list(db, "expense_category", "technology"),
        "platform_id": _list(db, "platform", "propshare"),
        "entity_id": _list(db, "entity", "operating_company"),
        "beneficiary": "Hostinger",
        "requested_by": "Tech lead",
        "amount": "100",
        "tax": "14",
        "due_date": (dt.date.today() + dt.timedelta(days=10)).isoformat(),
        **over,
    }


async def _people(client, db):
    hf, fid = await staff(client, db, "fin-x@x.com", roles=("finance",))
    hf2, _ = await staff(client, db, "fin-y@x.com", roles=("finance",))
    he, _ = await staff(client, db, "exe-x@x.com", roles=("executive",))
    return hf, hf2, he, fid


async def test_expense_through_review_approval_and_payments(client, db, monkeypatch, tmp_path):
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "storage_dir", str(tmp_path))
    hf, hf2, he, _ = await _people(client, db)
    r = await client.post(f"{R}/expenses", headers=hf, json=_base(db))
    assert r.status_code == 200, r.text
    e = r.json()
    assert e["ref"].startswith("EXP-") and e["status"] == "draft"
    assert (e["total"], e["total_usd"], e["fx_rate"]) == ("114.00", "114.00", "1.00000000")
    # several documents, each with its type, name and who uploaded it (EXP-4)
    for kind, name in (
        ("invoice", "inv.pdf"),
        ("contract", "contract.pdf"),
        ("purchase_order", "po.pdf"),
    ):
        up = await client.post(
            f"{R}/files/expense/{e['id']}",
            headers=hf,
            data={"doc_type": kind},
            files={"file": (name, PDF, "application/pdf")},
        )
        assert up.status_code == 200, up.text
    # not approved while a draft; the one who entered it submits it
    assert (
        await client.post(f"{R}/expenses/{e['id']}/approve", headers=hf2, json={})
    ).status_code == 409
    s = await client.post(f"{R}/expenses/{e['id']}/submit", headers=hf, json={})
    assert s.status_code == 200 and s.json()["status"] == "in_review"
    # entry and approval apart: the one who entered it does not approve it
    own = await client.post(f"{R}/expenses/{e['id']}/approve", headers=hf, json={})
    assert own.status_code == 403 and own.json()["error"]["code"] == "CC_SEPARATION"
    ok = await client.post(f"{R}/expenses/{e['id']}/approve", headers=hf2, json={})
    assert ok.status_code == 200 and ok.json()["status"] == "approved", ok.text
    # no payment over what is left; a part, then the rest
    over = await client.post(
        f"{R}/expenses/{e['id']}/payments",
        headers=hf,
        json={"amount": "200", "paid_on": dt.date.today().isoformat()},
    )
    assert over.status_code == 422
    method = _list(db, "payment_method", "bank_transfer")
    p1 = await client.post(
        f"{R}/expenses/{e['id']}/payments",
        headers=hf,
        json={
            "amount": "50",
            "paid_on": dt.date.today().isoformat(),
            "method_id": method,
            "account": "IBAN EG12 3456 7890",
            "transfer_ref": "TRX-1",
        },
    )
    assert p1.status_code == 200 and p1.json()["status"] == "partly_paid"
    assert (p1.json()["paid"], p1.json()["remaining"]) == ("50.00", "64.00")
    pid = p1.json()["payments"][0]["id"]
    proof = await client.post(
        f"{R}/files/expense/{e['id']}",
        headers=hf,
        data={"doc_type": "payment_proof", "payment_id": pid},
        files={"file": ("proof.pdf", PDF, "application/pdf")},
    )
    assert proof.status_code == 200 and proof.json()["payment_id"] == pid
    # a role that does not see bank values gets the account masked
    seen = (await client.get(f"{R}/expenses/{e['id']}", headers=he)).json()
    assert seen["payments"][0]["account"].startswith("••••")
    p2 = await client.post(
        f"{R}/expenses/{e['id']}/payments",
        headers=hf,
        json={"amount": "64", "paid_on": dt.date.today().isoformat(), "transfer_ref": "TRX-2"},
    )
    assert (
        p2.status_code == 200 and p2.json()["status"] == "paid" and p2.json()["remaining"] == "0.00"
    )
    assert (
        await client.post(
            f"{R}/expenses/{e['id']}/payments",
            headers=hf,
            json={"amount": "1", "paid_on": dt.date.today().isoformat()},
        )
    ).status_code == 409
    # cancelled no more once paid
    assert (
        await client.post(f"{R}/expenses/{e['id']}/cancel", headers=hf, json={"reason": "x"})
    ).status_code == 409
    # a correction after approval needs its reason; a money change with payments is refused
    assert (
        await client.patch(
            f"{R}/expenses/{e['id']}", headers=hf, json={"description": "Hosting Dec."}
        )
    ).status_code == 422
    fixed = await client.patch(
        f"{R}/expenses/{e['id']}",
        headers=hf,
        json={"description": "Hosting, December", "reason": "typo"},
    )
    assert fixed.status_code == 200 and fixed.json()["status"] == "paid"
    assert (
        await client.patch(
            f"{R}/expenses/{e['id']}", headers=hf, json={"amount": "90", "reason": "discount"}
        )
    ).status_code == 409
    full = (await client.get(f"{R}/expenses/{e['id']}", headers=hf)).json()
    actions = [h["action"] for h in full["history"]]
    assert actions[:2] == ["cc.expense_created", "cc.file_uploaded"]
    for a in (
        "cc.expense_submitted",
        "cc.expense_approved",
        "cc.expense_paid",
        "cc.expense_corrected",
    ):
        assert a in actions, a
    corrected = [h for h in full["history"] if h["action"] == "cc.expense_corrected"][0]
    assert corrected["after"]["reason"] == "typo" and corrected["before"] == {
        "description": "Hosting for December"
    }
    assert len(full["files"]) == 4


async def test_reject_cancel_draft_and_reasons(client, db):
    hf, hf2, _he, _ = await _people(client, db)
    e = (await client.post(f"{R}/expenses", headers=hf, json=_base(db))).json()
    await client.post(f"{R}/expenses/{e['id']}/submit", headers=hf, json={})
    assert (
        await client.post(f"{R}/expenses/{e['id']}/reject", headers=hf2, json={})
    ).status_code == 422
    rj = await client.post(
        f"{R}/expenses/{e['id']}/reject", headers=hf2, json={"reason": "No invoice attached"}
    )
    assert (
        rj.status_code == 200
        and rj.json()["status"] == "rejected"
        and rj.json()["status_reason"] == "No invoice attached"
    )
    assert (
        await client.patch(f"{R}/expenses/{e['id']}", headers=hf, json={"amount": "1"})
    ).status_code == 409
    back = await client.post(f"{R}/expenses/{e['id']}/draft", headers=hf, json={})
    assert back.status_code == 200 and back.json()["status"] == "draft"
    c = await client.post(
        f"{R}/expenses/{e['id']}/cancel", headers=hf, json={"reason": "Duplicate"}
    )
    assert c.status_code == 200 and c.json()["status"] == "cancelled"
    # missing fields block review
    bare = (
        await client.post(f"{R}/expenses", headers=hf, json={"description": "x", "amount": "5"})
    ).json()
    miss = await client.post(f"{R}/expenses/{bare['id']}/submit", headers=hf, json={})
    assert miss.status_code == 422 and miss.json()["error"]["details"]["field"] == "Category"


async def test_approval_limit_and_rate(client, db):
    hf, hf2, he, _ = await _people(client, db)
    big = (
        await client.post(f"{R}/expenses", headers=hf, json=_base(db, amount="6000", tax="0"))
    ).json()
    await client.post(f"{R}/expenses/{big['id']}/submit", headers=hf, json={})
    lim = await client.post(f"{R}/expenses/{big['id']}/approve", headers=hf2, json={})
    assert lim.status_code == 403 and lim.json()["error"]["code"] == "CC_APPROVAL_LIMIT"
    # executive management approves any amount
    assert (
        await client.post(f"{R}/expenses/{big['id']}/approve", headers=he, json={})
    ).status_code == 200
    # a euro expense: no rate, no USD figure, not approved
    eur = (
        await client.post(
            f"{R}/expenses", headers=hf, json=_base(db, currency="EUR", amount="100", tax="0")
        )
    ).json()
    assert eur["total_usd"] is None
    await client.post(f"{R}/expenses/{eur['id']}/submit", headers=hf, json={})
    assert (await client.post(f"{R}/expenses/{eur['id']}/approve", headers=hf2, json={})).json()[
        "error"
    ]["code"] == "CC_NO_RATE"
    # a rate given on the expense is kept on it with its date
    fixed = await client.patch(
        f"{R}/expenses/{eur['id']}", headers=hf, json={"fx_rate": "1.1", "fx_date": "2026-12-01"}
    )
    assert (fixed.json()["total_usd"], fixed.json()["fx_rate"], fixed.json()["fx_date"]) == (
        "110.00",
        "1.10000000",
        "2026-12-01",
    )
    # the amount changes, the rate stays
    again = await client.patch(f"{R}/expenses/{eur['id']}", headers=hf, json={"amount": "200"})
    assert again.json()["total_usd"] == "220.00" and again.json()["fx_rate"] == "1.10000000"
    # a kept rate is used for another euro expense
    await client.post(
        f"{R}/fx",
        headers=hf,
        json={
            "currency": "EUR",
            "rate_to_usd": "1.05",
            "rate_date": (dt.date.today() - dt.timedelta(days=3)).isoformat(),
        },
    )
    kept = (
        await client.post(
            f"{R}/expenses", headers=hf, json=_base(db, currency="EUR", amount="100", tax="0")
        )
    ).json()
    assert (
        kept["total_usd"] == "105.00"
        and kept["fx_date"] == (dt.date.today() - dt.timedelta(days=3)).isoformat()
    )
    # turning the separation off lets the one who entered it approve (approver's own right)
    hadm, _ = await staff(client, db, "adm-x@x.com", admin=True)
    assert (
        await client.patch(f"{R}/settings", headers=hadm, json={"separate_entry_approval": False})
    ).status_code == 200
    mine = (await client.post(f"{R}/expenses", headers=hf, json=_base(db))).json()
    await client.post(f"{R}/expenses/{mine['id']}/submit", headers=hf, json={})
    assert (
        await client.post(f"{R}/expenses/{mine['id']}/approve", headers=hf, json={})
    ).status_code == 200


async def test_split_recurring_summary_and_downloads(client, db, asession):
    hf, hf2, _he, _ = await _people(client, db)
    brx, prop = _list(db, "platform", "brx"), _list(db, "platform", "propshare")
    shared = _list(db, "platform", "shared")
    e = (
        await client.post(
            f"{R}/expenses",
            headers=hf,
            json=_base(
                db,
                platform_id=shared,
                amount="1000",
                tax="0",
                allocations=[
                    {"platform_id": prop, "amount": "600"},
                    {"platform_id": brx, "amount": "300"},
                ],
            ),
        )
    ).json()
    assert len(e["allocations"]) == 2
    bad = await client.post(f"{R}/expenses/{e['id']}/submit", headers=hf, json={})
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "CC_SPLIT_MISMATCH"
    await client.patch(
        f"{R}/expenses/{e['id']}",
        headers=hf,
        json={
            "allocations": [
                {"platform_id": prop, "amount": "600"},
                {"platform_id": brx, "amount": "400"},
            ]
        },
    )
    nobasis = await client.post(f"{R}/expenses/{e['id']}/submit", headers=hf, json={})
    assert nobasis.status_code == 422
    await client.patch(
        f"{R}/expenses/{e['id']}", headers=hf, json={"allocation_basis": "By revenue share 60/40"}
    )
    assert (
        await client.post(f"{R}/expenses/{e['id']}/submit", headers=hf, json={})
    ).status_code == 200
    assert (
        await client.post(f"{R}/expenses/{e['id']}/approve", headers=hf2, json={})
    ).status_code == 200
    await client.post(
        f"{R}/expenses/{e['id']}/payments",
        headers=hf,
        json={"amount": "500", "paid_on": dt.date.today().isoformat()},
    )
    by = (await client.get(f"{R}/expenses/summary?by=platform", headers=hf)).json()
    groups = {g["label"]["name"]: g for g in by["groups"]}
    assert (
        groups["PropShare"]["due_usd"],
        groups["PropShare"]["paid_usd"],
        groups["PropShare"]["remaining_usd"],
    ) == ("600.00", "300.00", "300.00")
    assert groups["BRX"]["due_usd"] == "400.00"
    assert by["totals"]["due_usd"] == "1000.00" and by["totals"]["remaining_usd"] == "500.00"
    # recurring: one draft per due date, caught up, then the next date
    t = await client.post(
        f"{R}/expenses/templates",
        headers=hf,
        json={
            "description": "Office rent",
            "amount": "300",
            "every": "month",
            "next_date": (dt.date.today() - dt.timedelta(days=40)).isoformat(),
            "category_id": _list(db, "expense_category", "administrative"),
            "due_days": 5,
        },
    )
    assert t.status_code == 200, t.text
    made = await rec_expenses.run_recurring(asession, dt.date.today())
    await asession.commit()
    assert made == 2
    rent = (await client.get(f"{R}/expenses?q=Office rent", headers=hf)).json()
    assert rent["total"] == 2 and all(
        r["source"] == "recurring" and r["status"] == "draft" for r in rent["rows"]
    )
    assert await rec_expenses.run_recurring(asession, dt.date.today()) == 0
    # downloads: the list, the payments (cash basis), the summary; each logged
    lst = await client.get(f"{R}/expenses/export.csv", headers=hf)
    assert lst.status_code == 200
    rows = list(csv.reader(io.StringIO(lst.content.decode("utf-8-sig"))))
    header = rows[7]
    assert header[:3] == ["Reference", "Date", "Description"] and "Remaining (USD)" in header
    pays = await client.get(f"{R}/expenses/payments.csv", headers=hf)
    assert pays.status_code == 200 and "500.00" in pays.content.decode("utf-8-sig")
    assert (
        await client.get(f"{R}/expenses/summary.csv?by=platform", headers=hf)
    ).status_code == 200
    assert (
        db("SELECT count(*) FROM audit_log WHERE action='cc.export' AND entity_type='cc_expense'")[
            0
        ][0]
        == 3
    )
    # a role with no download right on costs is refused and the attempt is kept
    ht, _ = await staff(client, db, "tech-x@x.com", roles=("technology",))
    assert (await client.get(f"{R}/expenses/export.csv", headers=ht)).status_code == 403
    assert (await client.get(f"{R}/expenses", headers=ht)).status_code == 200
