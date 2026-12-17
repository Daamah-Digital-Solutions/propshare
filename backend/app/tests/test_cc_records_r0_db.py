"""R0 of the records sections (client letter 2026-12-15): the three new areas with approve and
preview rights and approval limits, the lists staff extend in both languages, exchange rates kept
by finance, service providers and their rates, and attachments with versions, checks, review and
a logged look at each (LNK-0, LNK-3, LNK-4, LNK-6)."""

from __future__ import annotations

import datetime as dt
import io
import zipfile

from app.services.control import rec_common, rec_files
from app.services.control.access import AREAS
from app.tests.cc_helpers import staff

CC = "/api/v1/cc"
R = f"{CC}/records"
PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


def _docx(macro: bool = False) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", "<w:document/>")
        if macro:
            z.writestr("word/vbaProject.bin", b"\x00\x01")
    return buf.getvalue()


def test_areas_and_seeds(db):
    assert {"costs", "tech", "rights"} <= set(AREAS)
    roles = {r[0] for r in db("SELECT key FROM staff_roles")}
    assert {"technology", "rights_review"} <= roles
    # every role has a row for every area
    assert db("SELECT count(*) FROM staff_role_areas")[0][0] == len(roles) * len(AREAS)
    fin = dict(
        (r[0], (r[1], r[2], r[3], r[4]))
        for r in db(
            "SELECT area, access, can_export, can_approve, can_preview FROM staff_role_areas"
            " WHERE role_key='finance'"
        )
    )
    assert fin["costs"] == ("act", True, True, True)
    assert (
        db("SELECT max_usd FROM approval_limits WHERE role_key='finance' AND area='costs'")[0][0]
        == 5000
    )
    kinds = {r[0] for r in db("SELECT DISTINCT kind FROM cc_lists")}
    assert kinds == set(rec_common.LIST_KINDS)
    assert (
        db("SELECT name_ar FROM cc_lists WHERE kind='platform' AND key='shared'")[0][0] == "مشترك"
    )
    names = {r[0] for r in db("SELECT name FROM providers")}
    assert {"Sumsub", "Stripe", "PayPal", "NOWPayments", "Bank transfers"} <= names
    assert db("SELECT ref FROM providers ORDER BY ref LIMIT 1")[0][0].startswith("PRV-")


async def test_me_shows_approve_preview_and_limit(client, db):
    h, _ = await staff(client, db, "fin-r0@x.com", roles=("finance",))
    r = await client.get(f"{CC}/me", headers=h)
    assert r.status_code == 200, r.text
    me = r.json()
    assert me["areas"]["costs"] == {
        "access": "act",
        "export": True,
        "approve": True,
        "preview": True,
        "limit": "5000.00",
    }
    assert me["areas"]["rights"]["access"] == "none" and not me["areas"]["rights"]["preview"]
    ha, _ = await staff(client, db, "adm-r0@x.com", admin=True)
    me = (await client.get(f"{CC}/me", headers=ha)).json()
    assert me["areas"]["rights"] == {
        "access": "act",
        "export": True,
        "approve": True,
        "preview": True,
        "limit": None,
    }
    # executive management approves costs with no ceiling
    he, _ = await staff(client, db, "exe-r0@x.com", roles=("executive",))
    me = (await client.get(f"{CC}/me", headers=he)).json()
    assert me["areas"]["costs"]["approve"] and me["areas"]["costs"]["limit"] is None


async def test_role_editor_sets_approve_preview_and_limits(client, db):
    ha, _ = await staff(client, db, "adm-r0b@x.com", admin=True)
    r = await client.patch(
        f"{CC}/staff/roles/technology",
        headers=ha,
        json={
            "areas": {"costs": {"access": "view", "export": False, "approve": True}},
            "limits": {"costs": "250"},
        },
    )
    assert r.status_code == 200 and r.json() == {"changed": True}, r.text
    roles = {x["key"]: x for x in (await client.get(f"{CC}/staff/roles", headers=ha)).json()}
    tech = roles["technology"]
    assert tech["areas"]["costs"] == {
        "access": "view",
        "export": False,
        "approve": True,
        "preview": True,
    }
    assert tech["limits"] == {"costs": "250.00"}
    # an area turned off loses approve and preview with it
    r = await client.patch(
        f"{CC}/staff/roles/technology",
        headers=ha,
        json={
            "areas": {
                "costs": {"access": "none", "export": False, "approve": True, "preview": True}
            }
        },
    )
    assert r.status_code == 200
    roles = {x["key"]: x for x in (await client.get(f"{CC}/staff/roles", headers=ha)).json()}
    assert roles["technology"]["areas"]["costs"] == {
        "access": "none",
        "export": False,
        "approve": False,
        "preview": False,
    }
    bad = await client.patch(
        f"{CC}/staff/roles/technology", headers=ha, json={"limits": {"costs": "-1"}}
    )
    assert bad.status_code == 422
    audit = db(
        "SELECT after FROM audit_log WHERE action='staff.role_rights_changed' ORDER BY created_at"
    )
    assert audit[0][0]["limit:costs"] == "250.00"


async def test_lists_in_two_languages(client, db):
    hf, _ = await staff(client, db, "fin-r0c@x.com", roles=("finance",))
    ht, _ = await staff(client, db, "tech-r0c@x.com", roles=("technology",))
    hc, _ = await staff(client, db, "cs-r0c@x.com", roles=("customer_service",))
    setup = await client.get(f"{R}/setup", headers=hf)
    assert setup.status_code == 200
    assert {e["name"] for e in setup.json()["lists"]["platform"]} >= {"PropShare", "BRX", "Shared"}
    assert (await client.get(f"{R}/setup", headers=hc)).status_code == 403
    r = await client.post(
        f"{R}/lists",
        headers=hf,
        json={"kind": "entity", "name": "Capimax Holding", "name_ar": "كابيماكس القابضة"},
    )
    assert r.status_code == 200, r.text
    entry = r.json()
    dup = await client.post(
        f"{R}/lists", headers=hf, json={"kind": "entity", "name": "capimax holding", "name_ar": "x"}
    )
    assert dup.status_code == 409
    missing = await client.post(
        f"{R}/lists", headers=hf, json={"kind": "entity", "name": "Other Co", "name_ar": " "}
    )
    assert missing.status_code == 422
    # technology keeps the asset categories, not the costs lists
    assert (
        await client.post(
            f"{R}/lists", headers=ht, json={"kind": "platform", "name": "X", "name_ar": "س"}
        )
    ).status_code == 403
    ok = await client.post(
        f"{R}/lists",
        headers=ht,
        json={"kind": "asset_category", "name": "CDN", "name_ar": "شبكة توزيع"},
    )
    assert ok.status_code == 200
    off = await client.patch(
        f"{R}/lists/{entry['id']}", headers=hf, json={"active": False, "name_ar": "كابيماكس"}
    )
    assert (
        off.status_code == 200
        and off.json()["active"] is False
        and off.json()["name_ar"] == "كابيماكس"
    )
    assert db("SELECT count(*) FROM audit_log WHERE action LIKE 'cc.list_entry_%'")[0][0] == 3


async def test_exchange_rates(client, db, asession):
    hf, _ = await staff(client, db, "fin-r0d@x.com", roles=("finance",))
    ht, _ = await staff(client, db, "tech-r0d@x.com", roles=("technology",))
    today = dt.date.today()
    r = await client.post(
        f"{R}/fx",
        headers=hf,
        json={
            "currency": "eur",
            "rate_to_usd": "1.08",
            "rate_date": (today - dt.timedelta(days=10)).isoformat(),
        },
    )
    assert r.status_code == 200, r.text and r.json()["currency"] == "EUR"
    await client.post(
        f"{R}/fx",
        headers=hf,
        json={
            "currency": "EUR",
            "rate_to_usd": "1.10",
            "rate_date": (today - dt.timedelta(days=2)).isoformat(),
        },
    )
    dup = await client.post(
        f"{R}/fx",
        headers=hf,
        json={
            "currency": "EUR",
            "rate_to_usd": "1.2",
            "rate_date": (today - dt.timedelta(days=2)).isoformat(),
        },
    )
    assert dup.status_code == 409
    future = await client.post(
        f"{R}/fx",
        headers=hf,
        json={
            "currency": "EUR",
            "rate_to_usd": "1.2",
            "rate_date": (today + dt.timedelta(days=1)).isoformat(),
        },
    )
    assert future.status_code == 422
    assert (
        await client.post(
            f"{R}/fx",
            headers=hf,
            json={"currency": "USD", "rate_to_usd": "1", "rate_date": today.isoformat()},
        )
    ).status_code == 422
    assert (
        await client.post(
            f"{R}/fx",
            headers=hf,
            json={"currency": "EUR", "rate_to_usd": "0", "rate_date": today.isoformat()},
        )
    ).status_code == 422
    assert (
        await client.post(
            f"{R}/fx",
            headers=ht,
            json={"currency": "GBP", "rate_to_usd": "1.3", "rate_date": today.isoformat()},
        )
    ).status_code == 403
    rate = await rec_common.rate_for(asession, "EUR", today - dt.timedelta(days=5))
    assert (
        rate is not None
        and str(rate[0]) == "1.08000000"
        and rate[1] == today - dt.timedelta(days=10)
    )
    assert await rec_common.rate_for(asession, "EUR", today - dt.timedelta(days=30)) is None
    assert len((await client.get(f"{R}/fx", headers=hf)).json()) == 2


async def test_providers_and_rates(client, db):
    hf, _ = await staff(client, db, "fin-r0e@x.com", roles=("finance",))
    he, _ = await staff(client, db, "exe-r0e@x.com", roles=("executive",))
    r = await client.post(
        f"{R}/providers",
        headers=hf,
        json={
            "name": "OpenAI",
            "services": "AI assistant",
            "contact_name": "Account Manager",
            "contact_email": "am@provider.example",
            "admin_url": "https://platform.example/admin",
            "revenue_kinds": ["purchase_fee"],
        },
    )
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["ref"].startswith("PRV-") and p["contact_email"] == "am@provider.example"
    assert (
        await client.post(f"{R}/providers", headers=hf, json={"name": "openai"})
    ).status_code == 409
    assert (
        await client.post(
            f"{R}/providers", headers=hf, json={"name": "X", "admin_url": "javascript:alert(1)"}
        )
    ).status_code == 422
    assert (await client.post(f"{R}/providers", headers=he, json={"name": "Y"})).status_code == 403
    # executive management sees no personal values: the contact is masked
    seen = (await client.get(f"{R}/providers/{p['id']}", headers=he)).json()
    assert (
        seen["contact_email"] != "am@provider.example"
        and "@provider.example" in seen["contact_email"]
    )
    r1 = await client.post(
        f"{R}/providers/{p['id']}/rates",
        headers=hf,
        json={"service": "API", "basis": "usage", "price": "0.002", "effective_from": "2026-01-01"},
    )
    assert r1.status_code == 200, r1.text
    r2 = await client.post(
        f"{R}/providers/{p['id']}/rates",
        headers=hf,
        json={
            "service": "api",
            "basis": "usage",
            "price": "0.0025",
            "effective_from": "2026-06-01",
        },
    )
    assert r2.status_code == 200
    rates = (await client.get(f"{R}/providers/{p['id']}", headers=hf)).json()["rates"]
    old = [x for x in rates if x["effective_from"] == "2026-01-01"][0]
    assert old["effective_to"] == "2026-05-31"
    assert (
        await client.post(
            f"{R}/providers/{p['id']}/rates",
            headers=hf,
            json={"service": "API", "basis": "usage", "effective_from": "2026-07-01"},
        )
    ).status_code == 422
    changed = await client.patch(
        f"{R}/providers/{p['id']}", headers=hf, json={"services": "AI assistant and embeddings"}
    )
    assert changed.status_code == 200
    a = db("SELECT before, after FROM audit_log WHERE action='cc.provider_changed'")[0]
    assert a[0] == {"services": "AI assistant"} and a[1]["services"].endswith("embeddings")


async def test_files_versions_checks_and_logged_looks(client, db, monkeypatch, tmp_path):
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "storage_dir", str(tmp_path))
    hf, _ = await staff(client, db, "fin-r0f@x.com", roles=("finance",))
    ht, _ = await staff(client, db, "tech-r0f@x.com", roles=("technology",))
    hr, _ = await staff(client, db, "rev-r0f@x.com", roles=("rights_review",))
    hcs, _ = await staff(client, db, "cs-r0f@x.com", roles=("customer_service",))
    stripe = db("SELECT id FROM providers WHERE name='Stripe'")[0][0]
    up = await client.post(
        f"{R}/files/provider/{stripe}",
        headers=hf,
        data={"doc_type": "contract", "title": "Stripe agreement", "doc_date": "2026-01-15"},
        files={"file": ("اتفاقية.pdf", PDF, "application/pdf")},
    )
    assert up.status_code == 200, up.text
    f1 = up.json()
    assert (
        f1["ref"].startswith("DOC-") and f1["version"] == 1 and f1["scan_status"] == "type_checked"
    )
    assert f1["filename"] == "اتفاقية.pdf" and f1["uploaded_by"]["email"] == "fin-r0f@x.com"
    # the wrong content for its name, an old Office format, a macro, an empty file
    bad = await client.post(
        f"{R}/files/provider/{stripe}",
        headers=hf,
        files={"file": ("x.pdf", b"MZ\x90\x00", "application/pdf")},
    )
    assert bad.status_code == 415
    assert (
        await client.post(
            f"{R}/files/provider/{stripe}",
            headers=hf,
            files={"file": ("x.doc", b"\xd0\xcf\x11\xe0", "application/msword")},
        )
    ).status_code == 415
    macro = await client.post(
        f"{R}/files/provider/{stripe}",
        headers=hf,
        files={"file": ("x.docx", _docx(True), "application/octet-stream")},
    )
    assert macro.status_code == 415 and macro.json()["error"]["code"] == "FILE_HAS_MACROS"
    assert (
        await client.post(
            f"{R}/files/provider/{stripe}",
            headers=hf,
            files={"file": ("x.docx", _docx(), "application/octet-stream")},
        )
    ).status_code == 200
    assert (
        await client.post(
            f"{R}/files/provider/{stripe}",
            headers=hf,
            files={"file": ("x.pdf", b"", "application/pdf")},
        )
    ).status_code == 422
    assert (
        await client.post(
            f"{R}/files/provider/{stripe}",
            headers=hf,
            data={"doc_type": "licence"},
            files={"file": ("y.pdf", PDF, "application/pdf")},
        )
    ).status_code == 422
    # technology views costs but does not act there
    assert (
        await client.post(
            f"{R}/files/provider/{stripe}",
            headers=ht,
            files={"file": ("y.pdf", PDF, "application/pdf")},
        )
    ).status_code == 403
    # a new version: the first stays, no longer current
    v2 = await client.post(
        f"{R}/files/provider/{stripe}",
        headers=hf,
        data={"doc_type": "contract", "replaces": f1["id"]},
        files={"file": ("agreement-v2.pdf", PDF + b"%v2", "application/pdf")},
    )
    assert (
        v2.status_code == 200
        and v2.json()["version"] == 2
        and v2.json()["doc_group"] == f1["doc_group"]
    )
    again = await client.post(
        f"{R}/files/provider/{stripe}",
        headers=hf,
        data={"replaces": f1["id"]},
        files={"file": ("a.pdf", PDF, "application/pdf")},
    )
    assert again.status_code == 409
    listed = (await client.get(f"{R}/files/provider/{stripe}", headers=hf)).json()
    contract = [x for x in listed if x["doc_group"] == f1["doc_group"]]
    assert [(x["version"], x["is_current"]) for x in contract] == [(2, True), (1, False)]
    # never deleted
    import pytest
    from sqlalchemy.exc import DBAPIError

    with pytest.raises(DBAPIError):
        db("DELETE FROM cc_files WHERE id=:i", i=f1["id"])
    # preview needs the preview right, download the download right; both logged
    pv = await client.get(f"{R}/file/{f1['id']}/preview", headers=hf)
    assert (
        pv.status_code == 200
        and pv.content == PDF
        and pv.headers["content-disposition"].startswith("inline")
    )
    dl = await client.get(f"{R}/file/{f1['id']}/download", headers=hf)
    assert dl.status_code == 200 and "filename*=UTF-8''" in dl.headers["content-disposition"]
    assert (
        await client.get(f"{R}/file/{f1['id']}/download", headers=ht)
    ).status_code == 403  # no download on costs
    assert (
        await client.get(f"{R}/file/{f1['id']}/preview", headers=ht)
    ).status_code == 200  # views costs: previews
    assert (await client.get(f"{R}/file/{f1['id']}/preview", headers=hcs)).status_code == 403
    actions = [
        r[0]
        for r in db(
            "SELECT action FROM audit_log WHERE action LIKE 'cc.file_%' OR"
            " action='cc.export_refused' ORDER BY created_at"
        )
    ]
    assert actions.count("cc.file_previewed") == 2 and actions.count("cc.file_downloaded") == 1
    assert "cc.export_refused" in actions
    # a rights document waits for the reviewer's approval
    right = db(
        "INSERT INTO rights_records (subject_type, title, right_type) VALUES ('platform',"
        " 'PropShare platform', 'ownership') RETURNING id"
    )[0][0]
    ha, _ = await staff(client, db, "adm-r0f@x.com", admin=True)
    rd = await client.post(
        f"{R}/files/right/{right}",
        headers=ha,
        data={"doc_type": "rights_assignment"},
        files={"file": ("assignment.pdf", PDF, "application/pdf")},
    )
    assert rd.status_code == 200 and rd.json()["review_status"] == "pending"
    assert (
        await client.post(
            f"{R}/file/{rd.json()['id']}/review", headers=hf, json={"decision": "approved"}
        )
    ).status_code == 403
    assert (
        await client.post(
            f"{R}/file/{rd.json()['id']}/review", headers=hr, json={"decision": "rejected"}
        )
    ).status_code == 422
    ok = await client.post(
        f"{R}/file/{rd.json()['id']}/review", headers=hr, json={"decision": "approved"}
    )
    assert (
        ok.status_code == 200
        and ok.json()["review_status"] == "approved"
        and ok.json()["reviewed_at"]
    )
    assert (
        await client.post(
            f"{R}/file/{rd.json()['id']}/review", headers=hr, json={"decision": "approved"}
        )
    ).status_code == 409


def test_scanner_answers(monkeypatch):
    import socket

    from app.core.config import get_settings
    from app.core.errors import AppError

    monkeypatch.setattr(get_settings(), "clamav_address", "")
    assert rec_files.scan(PDF) == "type_checked"

    class Sock:
        def __init__(self, reply):
            self.reply = reply

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def sendall(self, _):
            pass

        def recv(self, _):
            r, self.reply = self.reply, b""
            return r

    monkeypatch.setattr(get_settings(), "clamav_address", "127.0.0.1:3310")
    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: Sock(b"stream: OK\0"))
    assert rec_files.scan(PDF) == "clean"
    monkeypatch.setattr(
        socket, "create_connection", lambda *a, **k: Sock(b"stream: Eicar-Test FOUND\0")
    )
    try:
        rec_files.scan(PDF)
        raise AssertionError("a flagged file must be refused")
    except AppError as e:
        assert e.code == "VIRUS_FOUND"

    def down(*a, **k):
        raise OSError("refused")

    monkeypatch.setattr(socket, "create_connection", down)
    try:
        rec_files.scan(PDF)
        raise AssertionError("no scanner, no file")
    except AppError as e:
        assert e.code == "SCANNER_UNAVAILABLE" and e.status_code == 503
