"""R3 and R4: technical assets, renewals and their alerts (AST-1 … AST-8, access data), and the
rights register with its documents, completeness, review, statement and package (RGT-1 … 10)."""

from __future__ import annotations

import datetime as dt
import io
import zipfile

from app.services.control import rec_assets, rec_daily, rec_rights
from app.tests.cc_helpers import staff

R = "/api/v1/cc/records"
PDF = b"%PDF-1.4\n%%EOF\n"


def _list(db, kind: str, key: str) -> str:
    return str(db("SELECT id FROM cc_lists WHERE kind=:k AND key=:y", k=kind, y=key)[0][0])


async def test_asset_renewal_alerts_and_commitments(client, db, asession, monkeypatch, tmp_path):
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "storage_dir", str(tmp_path))
    ht, tid = await staff(client, db, "tech-a@x.com", roles=("technology",))
    hf, _ = await staff(client, db, "fin-a@x.com", roles=("finance",))
    hadm, _ = await staff(client, db, "adm-a@x.com", admin=True)
    on = dt.date.today()
    body = {
        "name": "capimaxpropshare.com",
        "category_id": _list(db, "asset_category", "domain"),
        "platform_ids": [_list(db, "platform", "propshare")],
        "criticality": "critical",
        "owner_id": str(tid),
        "admin_url": "https://hpanel.hostinger.com",
        "subscription_no": "DOM-778",
        "start_date": "2025-12-20",
        "end_date": (on + dt.timedelta(days=20)).isoformat(),
        "billing_cycle": "yearly",
        "cost": "15",
        "auto_renew": False,
        "secret_vault": "Company password manager",
        "secret_ref": "vault://ops/domain-registrar",
        "secret_holders": "CTO, CEO",
    }
    # finance does not add technical assets
    assert (await client.post(f"{R}/assets", headers=hf, json=body)).status_code == 403
    assert (
        await client.post(f"{R}/assets", headers=ht, json={**body, "admin_url": "http://x"})
    ).status_code == 422
    a = await client.post(f"{R}/assets", headers=ht, json=body)
    assert a.status_code == 200, a.text
    d = a.json()
    assert d["ref"].startswith("AST-") and d["shown_status"] == "due" and d["days_left"] == 20
    assert d["next_renewal"]["ref"].startswith("RNW-") and d["next_renewal"]["amount"] == "15.00"
    # the secret reference is never in the record or its trail; shown on asking, audited
    assert "secret_ref" not in d and d["secret_ref_set"] is True
    assert "vault://" not in str(d["history"])
    he, _ = await staff(client, db, "exe-a@x.com", roles=("executive",))
    assert (await client.post(f"{R}/assets/{d['id']}/secret", headers=he)).status_code == 403
    sec = await client.post(f"{R}/assets/{d['id']}/secret", headers=ht)
    assert sec.json()["secret_ref"] == "vault://ops/domain-registrar"
    assert db("SELECT count(*) FROM audit_log WHERE action='cc.secret_ref_viewed'")[0][0] == 1
    # alerts: 30 and the 20-day crossing send one alert, then nothing until 15
    assert await rec_assets.run_alerts(asession, on) == 1
    await asession.commit()
    assert await rec_assets.run_alerts(asession, on) == 0
    assert await rec_assets.run_alerts(asession, on + dt.timedelta(days=6)) == 1
    assert await rec_assets.run_alerts(asession, on + dt.timedelta(days=21)) == 1
    await asession.commit()
    marks = [m["mark"] for m in db("SELECT alerts_sent FROM tech_renewals")[0][0]]
    assert marks == ["30", "15", "overdue"]  # day 21 is past the 7-day mark: straight to overdue
    assert (
        db("SELECT count(*) FROM notifications WHERE user_id=:u AND type='cc_renewal_due'", u=tid)[
            0
        ][0]
        == 3
    )
    assert db("SELECT count(*) FROM email_outbox WHERE category='cc_records'")[0][0] == 3
    # the upcoming list and the commitments
    up = (await client.get(f"{R}/assets/renewals", headers=ht)).json()
    assert len(up["rows"]) == 1 and up["rows"][0]["days_left"] == 20
    m = await client.post(
        f"{R}/assets",
        headers=ht,
        json={"name": "Hostinger VPS", "billing_cycle": "monthly", "cost": "20", "currency": "EUR"},
    )
    assert m.status_code == 200
    c = (await client.get(f"{R}/assets/commitments", headers=ht)).json()
    assert c["yearly_usd"] == "15.00" and c["without_rate"] == [m.json()["ref"]]
    await client.post(
        f"{R}/fx",
        headers=hadm,
        json={"currency": "EUR", "rate_to_usd": "1.10", "rate_date": on.isoformat()},
    )
    c2 = (await client.get(f"{R}/assets/commitments", headers=ht)).json()
    assert (c2["yearly_usd"], c2["monthly_usd"]) == ("279.00", "23.25")
    # done: new end date, next renewal opened; the expense needs the costs right
    rid = d["next_renewal"]["id"]
    new_end = (on + dt.timedelta(days=385)).isoformat()
    assert (
        await client.post(
            f"{R}/renewals/{rid}/done",
            headers=ht,
            json={"new_end_date": new_end, "record_expense": True},
        )
    ).status_code == 403
    hboth, _ = await staff(client, db, "both-a@x.com", roles=("technology", "finance"))
    done = await client.post(
        f"{R}/renewals/{rid}/done",
        headers=hboth,
        json={"new_end_date": new_end, "record_expense": True, "amount": "16"},
    )
    assert done.status_code == 200, done.text
    dd = done.json()
    assert dd["end_date"] == new_end and dd["shown_status"] == "active"
    assert (
        dd["next_renewal"]["due_date"] == new_end
        and dd["next_renewal"]["ref"] != d["next_renewal"]["ref"]
    )
    old = next(r for r in dd["renewals"] if r["id"] == rid)
    assert old["status"] == "done" and old["expense"]["ref"].startswith("EXP-")
    exp = db("SELECT source, amount, status FROM expenses WHERE id=:i", i=old["expense"]["id"])[0]
    assert (exp[0], str(exp[1]), exp[2]) == ("renewal", "16.00", "draft")
    assert (
        await client.post(f"{R}/renewals/{rid}/done", headers=hboth, json={"new_end_date": new_end})
    ).status_code == 409
    # cancel before the next renewal: why, and the service ends
    assert (
        await client.post(f"{R}/renewals/{dd['next_renewal']['id']}/cancel", headers=ht, json={})
    ).status_code == 422
    cx = await client.post(
        f"{R}/renewals/{dd['next_renewal']['id']}/cancel",
        headers=ht,
        json={"reason": "Moving to another registrar"},
    )
    assert (
        cx.status_code == 200
        and cx.json()["status"] == "cancelled"
        and cx.json()["auto_renew"] is False
    )
    # suspending needs its reason; the status change is in the trail
    assert (
        await client.patch(f"{R}/assets/{m.json()['id']}", headers=ht, json={"status": "suspended"})
    ).status_code == 422
    sp = await client.patch(
        f"{R}/assets/{m.json()['id']}",
        headers=ht,
        json={"status": "suspended", "reason": "Unpaid invoice"},
    )
    assert sp.json()["status"] == "suspended"
    assert any(
        h["action"] == "cc.asset_status_changed" and h["after"]["reason"] == "Unpaid invoice"
        for h in sp.json()["history"]
    )
    # files and downloads
    up_f = await client.post(
        f"{R}/files/asset/{d['id']}",
        headers=ht,
        data={"doc_type": "backup_report"},
        files={"file": ("restore.pdf", PDF, "application/pdf")},
    )
    assert up_f.status_code == 200
    assert (await client.get(f"{R}/assets/export.csv", headers=ht)).status_code == 200
    assert (await client.get(f"{R}/assets/renewals.csv", headers=ht)).status_code == 200
    # the starting list, once
    p1 = (await client.post(f"{R}/assets/prefill", headers=ht)).json()
    assert p1["added"] == 11  # the domain is already there
    assert (await client.post(f"{R}/assets/prefill", headers=ht)).json()["added"] == 0


async def test_daily_run_once_a_day(client, db, monkeypatch):
    from app.core import db as core_db

    called = []

    async def fake(session, on):
        called.append(on)
        return 0

    monkeypatch.setattr(rec_assets, "run_alerts", fake)
    monkeypatch.setattr(rec_rights, "run_alerts", fake)
    from app.services.control import rec_expenses

    monkeypatch.setattr(rec_expenses, "run_recurring", fake)
    assert core_db  # the job opens its own sessions
    first = await rec_daily.run_daily(dt.date(2026, 12, 17))
    assert first == {"recurring_expenses": 0, "renewal_alerts": 0, "rights_alerts": 0}
    assert await rec_daily.run_daily(dt.date(2026, 12, 17)) is None
    assert await rec_daily.run_daily(dt.date(2026, 12, 18)) is not None
    assert len(called) == 6


async def test_rights_file_review_completeness_and_package(
    client, db, asession, monkeypatch, tmp_path
):
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "storage_dir", str(tmp_path))
    hadm, _ = await staff(client, db, "adm-r@x.com", admin=True)
    hrv, rvid = await staff(client, db, "rev-r@x.com", roles=("rights_review",))
    ht, tid = await staff(client, db, "tech-r@x.com", roles=("technology",))
    on = dt.date.today()
    asset = (
        await client.post(f"{R}/assets", headers=ht, json={"name": "PropShare source code"})
    ).json()
    # the technology role views rights but does not add them
    assert (
        await client.post(
            f"{R}/rights",
            headers=ht,
            json={"title": "x", "subject_type": "platform", "right_type": "ownership"},
        )
    ).status_code == 403
    r = await client.post(
        f"{R}/rights",
        headers=hadm,
        json={
            "title": "PropShare platform",
            "subject_type": "source_code",
            "right_type": "ownership",
            "holder": "Capimax Group",
            "contracting_party": "Daamah Digital Solutions",
            "asset_id": asset["id"],
            "repository": "github.com/Daamah-Digital-Solutions/propshare",
            "code_version": "1a71748",
            "may_modify": "yes",
            "may_transfer": "limited",
            "expires_on": (on + dt.timedelta(days=10)).isoformat(),
            "responsible_id": str(tid),
        },
    )
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["ref"].startswith("RGT-")
    c = d["completeness"]
    assert (c["done"], c["of"], c["complete"]) == (0, 3, False)
    assert {i["doc_type"] for i in c["needed"]} == {
        "development_contract",
        "rights_assignment",
        "handover_minutes",
    }
    ids = {}
    for kind in ("development_contract", "rights_assignment", "handover_minutes"):
        up = await client.post(
            f"{R}/files/right/{d['id']}",
            headers=hadm,
            data={"doc_type": kind, "doc_date": "2026-11-01"},
            files={"file": (f"{kind}.pdf", PDF, "application/pdf")},
        )
        assert up.status_code == 200, up.text
        ids[kind] = up.json()["id"]
    pending = (await client.get(f"{R}/rights/{d['id']}", headers=hadm)).json()["completeness"]
    assert {i["state"] for i in pending["needed"]} == {"pending"} and pending["waiting_review"] == 3
    # the reviewer approves the documents (technology may not)
    assert (
        await client.post(
            f"{R}/file/{ids['development_contract']}/review",
            headers=ht,
            json={"decision": "approved"},
        )
    ).status_code == 403
    for fid in ids.values():
        assert (
            await client.post(f"{R}/file/{fid}/review", headers=hrv, json={"decision": "approved"})
        ).status_code == 200
    full = (await client.get(f"{R}/rights/{d['id']}", headers=hrv)).json()
    assert full["completeness"]["complete"] is True
    # the content of the right is checked by the authorised reviewer
    assert (
        await client.post(
            f"{R}/rights/{d['id']}/send-for-review", headers=hadm, json={"reviewer_id": str(tid)}
        )
    ).status_code == 422
    sent = await client.post(
        f"{R}/rights/{d['id']}/send-for-review", headers=hadm, json={"reviewer_id": str(rvid)}
    )
    assert sent.status_code == 200 and sent.json()["review_status"] == "pending"
    assert (
        await client.post(f"{R}/rights/{d['id']}/review", headers=hrv, json={"decision": "issues"})
    ).status_code == 422
    ok = await client.post(
        f"{R}/rights/{d['id']}/review",
        headers=hrv,
        json={"decision": "verified", "note": "Assignment clause 4 covers the code."},
    )
    assert ok.json()["review_status"] == "verified"
    # changing what the right allows sends it back for review
    back = await client.patch(f"{R}/rights/{d['id']}", headers=hadm, json={"may_transfer": "yes"})
    assert back.json()["review_status"] == "pending"
    # a new version of a document needs its own approval
    v2 = await client.post(
        f"{R}/files/right/{d['id']}",
        headers=hadm,
        data={"doc_type": "handover_minutes", "replaces": ids["handover_minutes"]},
        files={"file": ("minutes-v2.pdf", PDF, "application/pdf")},
    )
    assert v2.json()["version"] == 2
    again = (await client.get(f"{R}/rights/{d['id']}", headers=hadm)).json()["completeness"]
    assert (
        again["complete"] is False
        and {i["doc_type"]: i["state"] for i in again["needed"]}["handover_minutes"] == "pending"
    )
    ov = (await client.get(f"{R}/rights/overview", headers=hadm)).json()
    assert (ov["rights"], ov["waiting_document_review"], ov["expiring_soon"]) == (1, 1, 1)
    # expiry alerts go to who completes the file
    assert await rec_rights.run_alerts(asession, on) == 1
    await asession.commit()
    assert await rec_rights.run_alerts(asession, on) == 0
    assert (
        db("SELECT count(*) FROM notifications WHERE user_id=:u AND type='cc_right_expiry'", u=tid)[
            0
        ][0]
        == 1
    )
    # the statement and a package of chosen documents
    st = await client.get(f"{R}/rights/export.csv", headers=hadm)
    assert st.status_code == 200 and "PropShare platform" in st.content.decode("utf-8-sig")
    asset_doc = (
        await client.post(
            f"{R}/files/asset/{asset['id']}",
            headers=ht,
            data={"doc_type": "technical_document"},
            files={"file": ("arch.pdf", PDF, "application/pdf")},
        )
    ).json()["id"]
    pk = await client.post(
        f"{R}/rights/package",
        headers=hadm,
        json={
            "file_ids": [ids["development_contract"], ids["rights_assignment"], asset_doc],
            "purpose": "Investor due diligence",
        },
    )
    assert pk.status_code == 200 and pk.headers["content-type"] == "application/zip"
    z = zipfile.ZipFile(io.BytesIO(pk.content))
    names = z.namelist()
    assert "contents.csv" in names and len(names) == 4
    assert any(n.startswith(d["ref"] + "/") for n in names) and any(
        n.startswith(asset["ref"] + "/") for n in names
    )
    assert db("SELECT count(*) FROM audit_log WHERE action='cc.package_downloaded'")[0][0] == 1
    # a reviewer without technology downloads gets no technical documents in a package
    assert (
        await client.post(f"{R}/rights/package", headers=hrv, json={"file_ids": [asset_doc]})
    ).status_code == 403
