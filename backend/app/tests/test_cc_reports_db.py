"""P5-2 (S-46; REQ-100, REQ-103 … REQ-105): the report library, its new reports (R-10, R-18,
R-19), and a report taken whole, by its filters, or as chosen records and columns, in CSV,
Excel or PDF."""

from __future__ import annotations

import csv
import io
import re
import uuid

import pytest
from openpyxl import load_workbook

from app.core.config import get_settings
from app.core.db import session_scope
from app.services.control import after_sales, export, export_jobs, history, reports
from app.services.control.access import staff_for_job
from app.tests.cc_helpers import staff
from app.tests.test_cc_listers_db import _seed as _seed_listers
from app.tests.test_cc_money_db import _seed as _seed_money

CC = "/api/v1/cc"


@pytest.fixture
def _folder(monkeypatch, tmp_path):
    monkeypatch.setattr(get_settings(), "cc_export_dir", str(tmp_path))
    return tmp_path


def _lines(r) -> list[list[str]]:
    return list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"))))


async def _job(client, headers, **body) -> tuple[dict, object]:
    """Ask for a file, then read the job and its file (prepared right after the answer)."""
    r = await client.post(f"{CC}/exports", headers=headers, json=body)
    assert r.status_code == 200, r.text
    job = r.json()
    rows = (await client.get(f"{CC}/exports", headers=headers)).json()["rows"]
    job = next(j for j in rows if j["id"] == job["id"])
    f = await client.get(f"{CC}/exports/{job['id']}/file", headers=headers)
    return job, f


@pytest.mark.asyncio
async def test_every_report_lists_its_real_columns(client, db, _folder):
    """The library's columns are the lists' own header, report by report (and per kind of
    after-sales list), so a chosen column always exists."""
    admin, admin_id = await staff(client, db, "admin@x.com", admin=True)
    ids = await _seed_listers(client, db)
    broker = ids["laila"]
    db("INSERT INTO user_roles (user_id, role) VALUES (:u, 'broker')", u=broker)
    db("INSERT INTO user_roles (user_id, role) VALUES (:u, 'liquidity_provider')", u=broker)
    async with session_scope() as s:
        who = await staff_for_job(s, admin_id)

    async def header(address: str) -> list[str]:
        path, query = export_jobs._split(address)
        spec = export_jobs._Spec("probe", path, query, "csv", str(_folder))
        with export.background("probe") as cap:
            status, _body, _name = await export_jobs._run_route(spec, who)
        assert status == 200, address
        return cap.header

    scoped = {
        "property": ids["marina"],
        "broker": broker,
        "provider": broker,
        "investor": ids["laila"],
    }
    await history.run_monthly()  # R-29's arrears are read from a kept month only
    seen = 0
    for rep in reports.REPORTS:
        if rep.waits or rep.statement:
            continue
        address = f"{reports.PREFIX}{rep.path}".replace("{id}", str(scoped.get(rep.scope, "")))
        if any(p.required for p in rep.params):  # a statement's period
            address += "?start=2026-01-01&end=2026-01-31"
        if rep.columns_by:
            for kind, cols in rep.columns_by.items():
                assert await header(f"{address}?kind={kind}") == list(cols), (rep.code, kind)
        else:
            assert await header(address) == list(rep.columns), rep.code
        seen += 1
    assert seen == 36  # + R-30 … R-38, the records sections (letter 2026-12-15)
    assert set(reports.BY_CODE["R-21"].columns_by) == set(after_sales.KINDS)
    for code in ("R-02", "R-04"):
        assert reports.BY_CODE[code].statement in reports.investor_statements.KINDS

    lib = (await client.get(f"{CC}/reports", headers=admin)).json()["reports"]
    assert [r["code"] for r in lib] == [r.code for r in reports.REPORTS]
    # every report is available now (R-24, the last one, came with P5-7)
    assert not any(r["waits"] for r in lib)


@pytest.mark.asyncio
async def test_the_library_shows_what_a_role_downloads(client, db):
    fin, _ = await staff(client, db, "fin@cc.com", roles=("finance",))
    lib = (await client.get(f"{CC}/reports", headers=fin)).json()["reports"]
    codes = {r["code"] for r in lib}
    # finance downloads: its own reports, and those shared with finance (brokers, providers,
    # exceptions, data quality, the lists as at a month end)
    assert {"R-11", "R-12", "R-14", "R-16", "R-17", "R-18", "R-19", "R-23", "R-24", "R-29"} | {
        "R-30", "R-31", "R-32", "R-33", "R-34", "R-35", "R-36", "R-38"
    } == codes  # fmt: skip
    r18 = next(r for r in lib if r["code"] == "R-18")
    assert r18["formats"] == ["csv", "xlsx", "pdf"]
    assert r18["address"] == f"{CC}/money/revenue/export.csv"
    assert [p["kind"] for p in r18["params"]] == ["period", "test"]

    # a report is listed only when its route would let the role have it: the investor's
    # statements name the person, so not for a role that sees personal data hidden
    viewer, _ = await staff(client, db, "view@cc.com", roles=("auditor",))

    async def codes_of(h) -> set:
        return {r["code"] for r in (await client.get(f"{CC}/reports", headers=h)).json()["reports"]}

    assert {"R-02", "R-04", "R-05"} <= await codes_of(viewer)
    db("UPDATE staff_roles SET sees_personal = false WHERE key = 'auditor'")
    codes = await codes_of(viewer)
    assert not {"R-02", "R-04", "R-05"} & codes and "R-01" in codes
    # nor a broker's statement for a role that does not open the parties
    db(
        "UPDATE staff_role_areas SET access = 'none'"
        " WHERE role_key = 'finance' AND area = 'parties'"
    )
    records = {"R-30", "R-31", "R-32", "R-33", "R-34", "R-35", "R-36", "R-38"}
    assert await codes_of(fin) == {"R-16", "R-17", "R-18", "R-19", "R-23", "R-24", "R-29"} | records
    db("UPDATE staff_role_areas SET can_export = false WHERE role_key = 'auditor'")
    r = await client.get(f"{CC}/reports", headers=viewer)
    assert r.status_code == 403, r.text


@pytest.mark.asyncio
async def test_revenue_and_client_money_reports(client, db):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    ids = await _seed_money(client, db)

    r = await client.get(f"{CC}/money/revenue/export.csv", headers=admin)
    assert r.status_code == 200, r.text
    lines = _lines(r)
    assert lines[5] == ["Currency", "USD"]  # REQ-105: the currency in the header
    head, rows = lines[7], lines[8:]
    assert head[:4] == ["When (UTC)", "Group", "Kind", "Amount (USD)"]
    # the two transfer fees and the withdrawal fee; the fee on the test listing left out
    assert sorted((x[1], x[2], x[3]) for x in rows) == [
        ("Earned", "Transfer fee", "3.00"),
        ("Earned", "Transfer fee", "5.00"),
        ("Earned", "Withdrawal fee", "2.00"),
    ]
    assert {x[8] for x in rows} == {"laila@inv.com"}
    r = await client.get(
        f"{CC}/money/revenue/export.csv",
        headers=admin,
        params={"kind": "transfer_fee", "include_test": "true"},
    )
    assert sorted(x[3] for x in _lines(r)[8:]) == ["3.00", "4.00", "5.00"]
    assert _lines(r)[1] == [
        "Filters",
        "period start to today; kind = transfer_fee; test data included",
    ]
    bad = await client.get(
        f"{CC}/money/revenue/export.csv", headers=admin, params={"property": "x"}
    )
    assert bad.status_code == 422

    r = await client.get(f"{CC}/money/balances/export.csv", headers=admin)
    assert r.status_code == 200, r.text
    rows = _lines(r)[8:]
    kinds = [(x[0], x[2]) for x in rows]
    assert ("Wallet", "laila@inv.com") in kinds
    assert ("Transfer not delivered", "laila@inv.com") in kinds
    assert ("Cash gift in escrow", "laila@inv.com") in kinds
    assert ("Family returns kept (in the wallet above)", "laila@inv.com") in kinds
    assert all(x[2] != "tess@inv.com" for x in rows)  # a test account
    wallet = next(x for x in rows if x[0] == "Wallet" and x[2] == "laila@inv.com")
    assert (wallet[5], wallet[6]) == ("300.00", "50.00")
    # what is owed; the family returns apart (still in the wallet, never added to the dues)
    assert sorted(x[7] for x in rows if x[7]) == ["100.00", "40.00"]
    assert [(x[0], x[8]) for x in rows if x[8]] == [
        ("Family returns kept (in the wallet above)", "25.00")
    ]
    assert ids["laila"]

    # a role that sees no personal data gets the lines without names
    fin, _ = await staff(client, db, "fin@cc.com", roles=("finance",))
    db("UPDATE staff_roles SET sees_personal = false WHERE key = 'finance'")
    rows = _lines(await client.get(f"{CC}/money/balances/export.csv", headers=fin))[8:]
    assert rows and all("laila" not in x[2] for x in rows)


@pytest.mark.asyncio
async def test_developer_and_owner_sales_report(client, db):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    ids = await _seed_listers(client, db)
    r = await client.get(f"{CC}/listers/sales/export.csv", headers=admin)
    assert r.status_code == 200, r.text
    rows = _lines(r)[8:]
    # published listings of a developer or an owner; test, declined and waiting ones left out
    assert [x[4] for x in rows] == ["Creek Tower", "Marina Heights", "Villa C"]
    marina = rows[1]
    assert marina[0] == "Emaar" and marina[3] == "Marina Phase 1"
    assert marina[6:] == ["USD", "100", "9", "91", "2", "900.00", "600.00"]
    assert rows[0][6] == "AED"
    assert rows[2][1:3] == ["Karim Nabil", "karim@owner.com"]

    r = await client.get(
        f"{CC}/listers/sales/export.csv", headers=admin, params={"developer": str(ids["dev"])}
    )
    assert [x[4] for x in _lines(r)[8:]] == ["Creek Tower", "Marina Heights"]
    # a period before any sale: the listings, nothing sold in it
    r = await client.get(
        f"{CC}/listers/sales/export.csv",
        headers=admin,
        params={"owner": str(ids["owner"]), "start": "2020-01-01", "end": "2020-12-31"},
    )
    assert [(x[4], x[8], x[11]) for x in _lines(r)[8:]] == [("Villa C", "0", "0.00")]
    r = await client.get(
        f"{CC}/listers/sales/export.csv", headers=admin, params={"start": "2020-01-01"}
    )
    assert _lines(r)[8 + 1][8] == "9"
    # collected counts the money received in the period: an installment paid then, whatever
    # month its plan started
    june = {"developer": str(ids["dev"]), "start": "2020-06-01", "end": "2020-06-30"}
    db("UPDATE installment_payments SET status = 'paid', paid_at = '2020-06-15' WHERE seq = 1")
    r = await client.get(f"{CC}/listers/sales/export.csv", headers=admin, params=june)
    marina = _lines(r)[8 + 1]
    assert (marina[8], marina[11], marina[12]) == ("0", "0.00", "100.00")
    # a plan is sold when its down payment is paid (sales_rule): then, with all its units
    db("UPDATE installment_payments SET paid_at = '2020-06-10' WHERE seq = 0")
    r = await client.get(f"{CC}/listers/sales/export.csv", headers=admin, params=june)
    marina = _lines(r)[8 + 1]
    assert (marina[8], marina[11], marina[12]) == ("4", "400.00", "200.00")
    r = await client.get(
        f"{CC}/listers/sales/export.csv", headers=admin, params={"developer": str(ids["dev"])}
    )
    assert _lines(r)[8 + 1][11:] == ["900.00", "700.00"]  # all time: as the developer's file
    bad = await client.get(f"{CC}/listers/sales/export.csv", headers=admin, params={"owner": "x"})
    assert bad.status_code == 404


@pytest.mark.asyncio
async def test_chosen_records_and_columns_as_excel_and_pdf(client, db, _folder):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    await _seed_listers(client, db)
    db("UPDATE users SET full_name = 'ليلى حسن' WHERE email = 'laila@inv.com'")
    investors = f"{CC}/investors/export.csv"

    # chosen records and columns (REQ-103), as Excel
    job, f = await _job(
        client,
        admin,
        address=investors,
        file_format="xlsx",
        columns=["Email", "Name"],
        pick_column="Email",
        pick_values=["laila@inv.com", " omar@inv.com", "nobody@x.com"],
    )
    assert job["status"] == "done", job
    assert (job["rows"], job["columns"], job["picked"]) == (2, ["Email", "Name"], 3)
    ws = load_workbook(io.BytesIO(f.content)).active
    cells = [[c for c in row if c is not None] for row in ws.iter_rows(values_only=True)]
    assert cells[5] == ["Currency", "USD"]
    assert "chosen records: Email is one of 3 values; columns: Name, Email" in cells[1][1]
    assert cells[7] == ["Name", "Email"]  # the list's own order
    assert sorted(c[1] for c in cells[8:]) == ["laila@inv.com", "omar@inv.com"]

    # asked for again in another format: the same records and columns
    r = await client.post(
        f"{CC}/exports/{job['id']}/again", headers=admin, json={"file_format": "pdf"}
    )
    assert r.status_code == 200, r.text
    again = next(
        j
        for j in (await client.get(f"{CC}/exports", headers=admin)).json()["rows"]
        if j["id"] == r.json()["id"]
    )
    assert (again["status"], again["rows"], again["columns"], again["picked"]) == (
        "done",
        2,
        ["Email", "Name"],
        3,
    )
    other, _ = await staff(client, db, "other@x.com", admin=True)
    r = await client.post(f"{CC}/exports/{job['id']}/again", headers=other, json={})
    assert r.status_code == 404

    # the whole report as PDF, Arabic names drawn
    job, f = await _job(client, admin, address=investors, file_format="pdf")
    assert job["status"] == "done", job
    assert f.headers["content-type"] == "application/pdf"
    assert f.content[:5] == b"%PDF-" and job["file_name"].endswith(".pdf")

    # a column the list does not have: the job fails and says why
    job, f = await _job(client, admin, address=investors, columns=["Shoe size"])
    assert job["status"] == "failed" and "Shoe size" in job["error"]
    assert f.status_code == 409

    # the choices are checked when asked for
    for body, code in (
        ({"pick_column": "Email"}, "CC_BAD_COLUMNS"),
        ({"pick_values": ["a"]}, "CC_BAD_COLUMNS"),
        ({"pick_column": "Email", "pick_values": [str(i) for i in range(5001)]}, None),
    ):
        r = await client.post(f"{CC}/exports", headers=admin, json={"address": investors, **body})
        assert r.status_code == 422, r.text
        if code:
            assert r.json()["error"]["code"] == code

    # the request is in the audit log with its choices
    asked = db(
        "SELECT after FROM audit_log WHERE action = 'cc.export_requested' ORDER BY created_at"
    )
    assert asked[0][0]["columns"] == ["Email", "Name"]
    assert asked[0][0]["chosen"] == {"column": "Email", "values": 3}


@pytest.mark.asyncio
async def test_a_long_pdf_is_refused_with_the_reason(monkeypatch):
    from app.services.control import report_pdf

    monkeypatch.setattr(report_pdf, "PDF_MAX", 3)
    import datetime as dt

    from app.core.errors import AppError

    rows = [[str(uuid.uuid4()), "x"] for _ in range(4)]
    with pytest.raises(AppError) as e:
        report_pdf.render("T", "", dt.datetime.now(dt.UTC), "a@b.c", ["Id", "X"], rows)
    assert "Excel or CSV" in e.value.message
    body = report_pdf.render("T", "", dt.datetime.now(dt.UTC), "a@b.c", ["Id", "X"], rows[:3])
    assert body[:5] == b"%PDF-"
    monkeypatch.setattr(report_pdf, "PDF_MAX", 20_000)
    many = [[str(i), "ليلى حسن " * 20] for i in range(120)]  # several pages, long Arabic cells
    body = report_pdf.render("T", "f", dt.datetime.now(dt.UTC), "a@b.c", ["Id", "Name"], many)
    assert len(re.findall(rb"/Type /Page(?!s)", body)) >= 3
    # Greek or Cyrillic names are drawn in the bundled font, not left as empty boxes
    body = report_pdf.render(
        "T", "", dt.datetime.now(dt.UTC), "a@b.c", ["Name"], [["Νίκος Παπαδόπουλος"], ["Иван"]]
    )
    assert b"DejaVu" in body


def test_chosen_records_match_the_value_as_shown():
    """A value the file quotes (a leading - + = @) is still picked by what it is."""
    job = export.Captured(job_id="j", pick_column="Amount", pick_values=("-25.00", "Smith, J"))
    _header, rows, notes = export._choose(
        job, ["Name", "Amount"], [["a", "-25.00"], ["b", "3.00"], ["c", None]]
    )
    assert rows == [["a", "-25.00"]] and "one of 2 values" in notes[0]


@pytest.mark.asyncio
async def test_a_file_is_kept_only_while_every_right_it_needed_holds(client, db, _folder):
    """R-05 opens the finance part too: its prepared file is not handed over once the role no
    longer opens it, even though the role still downloads from the parties."""
    ids = await _seed_listers(client, db)
    aud, _ = await staff(client, db, "aud@cc.com", roles=("auditor",))
    address = f"{CC}/investors/{ids['laila']}/withdrawals.csv?start=2026-01-01&end=2026-01-31"
    job, f = await _job(client, aud, address=address, file_format="xlsx")
    assert job["status"] == "done", job
    assert f.status_code == 200
    assert db("SELECT area FROM export_jobs WHERE id = :j", j=job["id"]) == [
        ("parties;view:finance",)
    ]
    db(
        "UPDATE staff_role_areas SET access = 'none', can_export = false"
        " WHERE role_key = 'auditor' AND area = 'finance'"
    )
    r = await client.get(f"{CC}/exports/{job['id']}/file", headers=aud)
    assert r.status_code == 403, r.text
    db(
        "UPDATE staff_role_areas SET access = 'view', can_export = true"
        " WHERE role_key = 'auditor' AND area = 'finance'"
    )
    assert (await client.get(f"{CC}/exports/{job['id']}/file", headers=aud)).status_code == 200
