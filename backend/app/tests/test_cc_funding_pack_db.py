"""P6-6 / P6-7 (R-25, R-26; REQ-116 … REQ-119, AC-23): the funding pack.

A dated pack of the platform's figures in the sections the client asked for, then the
definitions, the data still being completed and an index of the documents behind the figures.
The internal version names the listings, their documents and the approved reports; the external
one is totals only, and is refused if any cell would show a member's name, an email, a bank
account, a phone number, a record id or a link. Downloaded like any report, by a role that
downloads reports, and logged."""

from __future__ import annotations

import csv
import datetime as dt
import io

import pytest
from openpyxl import load_workbook

from app.core.db import session_scope
from app.services import reconciliation_service
from app.services.control import dictionary, funding_pack, kpis, quality
from app.tests.cc_helpers import staff
from app.tests.test_cc_kpis_db import TODAY, WIDE
from app.tests.test_cc_listers_db import _seed as _seed_listers
from app.tests.test_cc_reports_db import _folder, _job  # noqa: F401  (a fixture)

CC = "/api/v1/cc"
INTERNAL = f"{CC}/funding-pack/internal/export.csv"
EXTERNAL = f"{CC}/funding-pack/external/export.csv"
SUMMARY = f"{CC}/executive-summary/export.csv"
HEADER = list(funding_pack.HEADER)


def _table(content: bytes, header: list[str] = HEADER) -> tuple[dict[str, str], list[list[str]]]:
    lines = list(csv.reader(io.StringIO(content.decode("utf-8-sig"))))
    at = lines.index(header)
    return {x[0]: x[1] for x in lines[:at] if len(x) >= 2}, lines[at + 1 :]


@pytest.mark.asyncio
async def test_the_internal_pack_holds_every_section_in_detail(client, db):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    await _seed_listers(client, db)
    r = await client.get(INTERNAL, headers=admin, params=WIDE)
    assert r.status_code == 200, r.text
    head, rows = _table(r.content)
    assert f"reference date {WIDE['end']}" in head["Filters"]
    assert "internal version: in detail" in head["Filters"]
    # the sections in the client's order, then the attachments
    order = [funding_pack.SECTIONS.index(x[0]) for x in rows]
    assert order == sorted(order)
    assert set(funding_pack.SECTIONS) - {x[0] for x in rows} <= {funding_pack.INSTALLMENTS}
    # the indicators are the executive summary's, line for line, each in its section
    s = await client.get(SUMMARY, headers=admin, params=WIDE)
    _, summary = _table(s.content, list(kpis.SUMMARY_HEADER))
    want = [x[1:] for x in summary]
    got = [
        [x[2], x[1], x[3], x[4], x[5], x[6], x[7], x[8], x[9]]
        for x in rows
        if x[2]
        and x[0] not in (funding_pack.DEFINITIONS,)
        and not x[9].startswith("Units offered")
        and not x[1].startswith("Overdue ")
    ]
    assert sorted(got) == sorted(want)
    for x in rows:
        if x[2] and x[0] != funding_pack.DEFINITIONS:
            assert x[0] == funding_pack._SECTION_OF[x[2]], x
    # the portfolio names each published listing (the test one left out)
    listings = {x[1]: x for x in rows if x[9].startswith("Units offered")}
    assert set(listings) == {"Creek Tower", "Marina Heights", "Villa C"}
    assert "taken (sold or reserved) 9, for sale 91" in listings["Marina Heights"][9]
    assert listings["Creek Tower"][4] == "AED"
    # the reconciliation: each platform-wide check with its count, the bank's lines, and the
    # ownership ledger against the certificates
    async with session_scope() as session:
        run = await reconciliation_service.run(session)
    checks = {x[1]: x[5] for x in rows if x[0] in (funding_pack.MONEY, funding_pack.OWNERSHIP)}
    for c in run["checks"]:
        assert checks[funding_pack._CHECK_WORDS[c["name"]]] == str(c["drift_count"]), c["name"]
    owned = {x[1] for x in rows if x[0] == funding_pack.OWNERSHIP}
    assert set(funding_pack._WATCH_WORDS.values()) <= owned
    assert "Holdings below zero units" in owned
    assert funding_pack._BANK_WORDS["unmatched"] in checks
    # the attachments: every definition, every completion check, the listings' documents
    defs = [x for x in rows if x[0] == funding_pack.DEFINITIONS]
    assert [x[2] for x in defs] == [k.code for k in dictionary.KPIS]
    done = [x for x in rows if x[0] == funding_pack.COMPLETION]
    assert [x[1] for x in done] == [c.label for c in quality.CHECKS]
    docs = [x for x in rows if x[0] == funding_pack.DOCUMENTS]
    assert [x[1] for x in docs] == ["Marina SPV"]  # never a member's own document
    assert "Listing: Marina Heights; kind: spv" in docs[0][9]
    # a figure narrowed to a country of the property
    assert any(x[1].startswith("Broker commissions") for x in rows)
    r = await client.get(INTERNAL, headers=admin, params=WIDE | {"property_country": "XX"})
    assert r.status_code == 422
    # a commission has no listing: under a country it is left out, and the file says so
    r = await client.get(INTERNAL, headers=admin, params=WIDE | {"property_country": "AE"})
    head, rows = _table(r.content)
    assert not any(x[1].startswith("Broker commissions") for x in rows)
    assert "broker commissions left out" in head["Filters"]


@pytest.mark.asyncio
async def test_the_external_pack_is_totals_without_personal_data(client, db):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    await _seed_listers(client, db)
    r = await client.get(EXTERNAL, headers=admin, params=WIDE)
    assert r.status_code == 200, r.text
    head, rows = _table(r.content)
    assert "external version: totals only" in head["Filters"]
    assert "personal data check passed" in head["Filters"]
    assert head["Extracted by"] == funding_pack.EXTERNAL_BY  # never the person's email
    body = "\n".join(",".join(x) for x in rows)
    for word in ("Marina Heights", "Marina SPV", "Laila", "Omar", "@", "https://"):
        assert word not in body, word
    docs = {x[1]: x[5] for x in rows if x[0] == funding_pack.DOCUMENTS}
    assert docs == {"Listing documents: spv": "1"}
    assert not any(x[9].startswith("Units offered") for x in rows)
    # a cell that would show a member's name or an email: the pack is refused, never cut
    db("UPDATE documents SET type = 'deed of laila  hassan' WHERE title = 'Marina SPV'")
    r = await client.get(EXTERNAL, headers=admin, params=WIDE)
    assert r.status_code == 409, r.text
    assert "a member's name" in r.json()["error"]["message"]
    db("UPDATE documents SET type = 'sent to ops@capimax.com' WHERE title = 'Marina SPV'")
    r = await client.get(EXTERNAL, headers=admin, params=WIDE)
    assert r.status_code == 409 and "an email" in r.json()["error"]["message"]
    # the internal one is still made: it is for the platform's own staff
    assert (await client.get(INTERNAL, headers=admin, params=WIDE)).status_code == 200


@pytest.mark.asyncio
async def test_the_check_reads_every_kind_of_personal_data(client, db):
    await _seed_listers(client, db)
    row = ["Section", "Item", "", "", "", "", "", "", "", ""]
    async with session_scope() as session:
        for text, what in (
            ("IBAN AE07 0331 2345 6789 0123 456", "a bank account number"),
            ("call +20 100 123 4567", "a phone number"),
            ("see 1b4e28ba-2fa1-11d2-883f-0016d3cca427", "a record id"),
            ("at www.example.com", "a link"),
            ("Omar Said bought", "a member's name"),
        ):
            _, found = await funding_pack.personal_data_check(
                session, [row[:9] + [text]], data_sections=frozenset({"Section"})
            )
            assert what in {f[2] for f in found}, text
        # figures, dates, times and amounts are not personal data
        clean = row[:5] + ["90042.92", "2026-11-30 12:00", "+12", "1234567890.00", "Amount 1234.5"]
        cells, found = await funding_pack.personal_data_check(session, [clean])
        assert found == [] and cells == 5
        # a name is looked for in what comes from the records, not in the pack's own words
        # (a member named with common words cannot stop every pack), and not a test account's
        db("UPDATE users SET full_name = 'Liquidity Provider' WHERE email = 'omar@inv.com'")
        db("UPDATE users SET is_test = true WHERE email = 'laila@inv.com'")
        words = row[:9] + ["Everyone with the liquidity provider role."]
        _, found = await funding_pack.personal_data_check(session, [words])
        assert found == []
        docs = [funding_pack.DOCUMENTS, *row[1:9], "Listing documents: laila hassan"]
        _, found = await funding_pack.personal_data_check(session, [docs])
        assert found == []
        # the head of the file is read too
        _, found = await funding_pack.personal_data_check(
            session, [], head={"Extracted by": "boss@x.com"}
        )
        assert found == [("the head of the file", "Extracted by", "an email")]


@pytest.mark.asyncio
@pytest.mark.usefixtures("_folder")
async def test_downloaded_by_the_roles_that_download_reports(client, db):
    boss, _ = await staff(client, db, "boss@x.com", roles=("executive",))
    finance, _ = await staff(client, db, "money@x.com", roles=("finance",))
    await _seed_listers(client, db)
    lib = {
        r["code"]: r for r in (await client.get(f"{CC}/reports", headers=boss)).json()["reports"]
    }
    for code, url in (("R-25", INTERNAL), ("R-26", EXTERNAL)):
        assert lib[code]["address"] == url and lib[code]["formats"] == ["csv", "xlsx", "pdf"]
        assert lib[code]["columns"] == HEADER
    # the management downloads both (the figures of finance and after-sales read for the pack
    # only, in totals); each download is logged under its code
    for code, url in (("R-25", INTERNAL), ("R-26", EXTERNAL)):
        r = await client.get(url, headers=boss, params=WIDE)
        assert r.status_code == 200, r.text
        logged = db(
            "SELECT count(*) FROM audit_log WHERE action = 'cc.export' AND entity_id = :c",
            c=code,
        )[0][0]
        assert logged == 1, code
    # as PDF and Excel through the downloads
    for fmt in ("pdf", "xlsx"):
        job, f = await _job(
            client, boss, address=f"{EXTERNAL}?start={WIDE['start']}", file_format=fmt
        )
        assert job["status"] == "done" and job["list"] == "funding-pack/external", job
        if fmt == "pdf":
            assert f.content.startswith(b"%PDF")
        else:
            ws = load_workbook(io.BytesIO(f.content)).active
            assert HEADER in [[c.value for c in row] for row in ws.iter_rows()]
    # a reference date after today, an unknown version
    r = await client.get(INTERNAL, headers=boss, params={"end": "2999-01-01"})
    assert r.status_code == 422
    assert (
        await client.get(f"{CC}/funding-pack/other/export.csv", headers=boss)
    ).status_code == 404
    # a role that does not download reports: neither the file nor the library entry
    assert (await client.get(INTERNAL, headers=finance, params=WIDE)).status_code == 403
    lib = (await client.get(f"{CC}/reports", headers=finance)).json()["reports"]
    assert not {"R-25", "R-26"} & {r["code"] for r in lib}
    # approved by a role that acts on reports, it is kept for good with its date and
    # fingerprint, and the next pack lists it among the operational documents
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    job, _ = await _job(client, admin, address=INTERNAL, file_format="pdf")
    ok = await client.post(
        f"{CC}/exports/{job['id']}/approve", json={"note": "Bank review"}, headers=admin
    )
    assert ok.status_code == 200, ok.text
    run = ok.json()
    assert run["code"] == "R-25" and len(run["sha256"]) == 64 and run["approved_at"]
    _, rows = _table((await client.get(EXTERNAL, headers=admin, params=WIDE)).content)
    docs = {x[1]: x[5] for x in rows if x[0] == funding_pack.DOCUMENTS}
    assert docs["Approved reports: Funding pack (internal)"] == "1"
    # the archive's own rule: an approved file made with sight of personal data (the admin's)
    # is not opened by the management, so their pack does not list it, not even by its name
    job, _ = await _job(client, admin, address=f"{CC}/wallets/export.csv", file_format="csv")
    ok = await client.post(f"{CC}/exports/{job['id']}/approve", json={"note": "x"}, headers=admin)
    assert ok.status_code == 200, ok.text
    _, rows = _table((await client.get(INTERNAL, headers=admin, params=WIDE)).content)
    kept = sorted(x[1] for x in rows if x[0] == funding_pack.DOCUMENTS and "Approved" in x[1])
    assert kept[0] == "Approved report: R-25 Funding pack (internal)" and len(kept) == 2
    assert kept[1] == "Approved report: a list or built report of the Control Center"
    _, rows = _table((await client.get(INTERNAL, headers=boss, params=WIDE)).content)
    assert not [x for x in rows if x[0] == funding_pack.DOCUMENTS and "Approved" in x[1]]
    # and before the day it was approved, the pack did not know of it
    day_before = {"end": (TODAY - dt.timedelta(days=1)).isoformat()}
    _, rows = _table((await client.get(INTERNAL, headers=admin, params=day_before)).content)
    assert not [x for x in rows if x[0] == funding_pack.DOCUMENTS and "Approved" in x[1]]
    # not a dataset for the report builder: its rows mix what they measure
    sets = (await client.get(f"{CC}/builder", headers=boss)).json()
    assert not {"R-25", "R-26", "R-27"} & {d["code"] for d in sets["datasets"]}
