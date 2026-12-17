"""P6-5 (R-27; REQ-095 … REQ-099): the executive summary.

Every indicator of the dashboard for the period beside the period before, each worked out over
the same records as its card; the country of the property and the investor's country of
residence narrow every figure whose records carry them, and a figure that cannot be narrowed is
named in the filters, never shown for every country. It is downloaded like any report (CSV
here, Excel and PDF through the downloads) and the download is in the audit log."""

from __future__ import annotations

import csv
import io

import pytest
from openpyxl import load_workbook

from app.services.control import kpis, reports
from app.tests.cc_helpers import staff
from app.tests.test_cc_kpis_db import BEFORE, WIDE, _records
from app.tests.test_cc_listers_db import _property, _register
from app.tests.test_cc_listers_db import _seed as _seed_listers
from app.tests.test_cc_reports_db import _folder, _job  # noqa: F401  (a fixture)

CC = "/api/v1/cc"
URL = f"{CC}/executive-summary/export.csv"
HEADER = list(kpis.SUMMARY_HEADER)


def _table(content: bytes) -> tuple[dict[str, str], list[list[str]]]:
    """The head block (label: value) and the rows under the header."""
    lines = list(csv.reader(io.StringIO(content.decode("utf-8-sig"))))
    at = lines.index(HEADER)
    return {x[0]: x[1] for x in lines[:at] if len(x) >= 2}, lines[at + 1 :]


def _money(lines: list[list[str]]) -> dict[str, str]:
    return {x[4]: x[5] for x in lines}


@pytest.mark.asyncio
async def test_the_summary_is_every_card_beside_the_period_before(client, db):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    await _seed_listers(client, db)
    r = await client.get(URL, headers=admin, params=WIDE)
    assert r.status_code == 200, r.text
    head, rows = _table(r.content)
    assert head["Currency"] == "As in the Currency column"
    assert f"period {WIDE['start']} to {WIDE['end']}" in head["Filters"]
    assert f"compared with {BEFORE['start']} to {BEFORE['end']}" in head["Filters"]
    assert "test data left out" in head["Filters"] and "left out, as" not in head["Filters"]
    # every indicator of the register is in it (K-06 by construction state, K-22's shares)
    assert {x[1] for x in rows} == {f"K-{i:02d}" for i in (*range(1, 27), *range(31, 38))}
    by: dict[tuple[str, str], list[list[str]]] = {}
    for x in rows:
        by.setdefault((x[1], x[2]), []).append(x)
    # each figure is its card: the same records, the period before beside it, and the change
    for f in kpis.FIGURES_LIST:
        lines = by.pop((f.kpi, f.label))
        assert {x[3] for x in lines} == {"over the period" if f.flow else "as it stands now"}
        assert {x[9] for x in lines} == {f.words}
        now = (await _records(client, admin, f.key, WIDE))["value"]
        was = (await _records(client, admin, f.key, BEFORE))["value"] if f.flow else None
        if f.unit == "money":
            is_ = {x["currency"]: x["value"] for x in now}
            old = {x["currency"]: x["value"] for x in was or []}
            want = {c: is_.get(c, "0.00") for c in sorted(set(is_) | set(old))}
            assert _money(lines) == (want or {"USD": "0.00"}), f.key
            if f.flow:
                for x in lines:
                    assert x[6] == old.get(x[4], "0.00"), f.key
            else:
                assert {x[6] for x in lines} == {""}, f.key
            continue
        (line,) = lines
        assert line[4] == "" and line[5] == ("" if now is None else str(now)), f.key
        if not f.flow:
            assert line[6:9] == ["", "", ""], f.key
        elif f.unit == "count":
            assert (line[6], line[7]) == (str(was), str(now - was)), f.key
            assert (line[8] == "") == (was == 0), f.key  # no percentage of nothing
    # what is left: the listings by how far the building is (K-06), which add up to all the
    # listings, and the top five's shares (K-22), as the concentration screen works them out
    k06 = [x for k, lines in by.items() if k[0] == "K-06" for x in lines]
    assert [x[2].split(": ")[1] for x in k06] == [
        "Planned",
        "Under construction",
        "Completed",
        "Ready",
    ]
    listings = (await _records(client, admin, "listings", WIDE))["value"]
    assert sum(int(x[5]) for x in k06) == listings
    s8 = (await client.get(f"{CC}/dashboard/concentration", headers=admin, params=WIDE)).json()
    shares = {
        f"{t['title']} (their share of the whole, %)": t["top_share"]
        for t in s8["tables"]
        if t["top"]
    }
    k22 = {k[1]: lines for k, lines in by.items() if k[0] == "K-22"}
    assert set(k22) == set(shares)
    for label, lines in k22.items():
        want = {(s["currency"] or ""): (s["pct"] or "") for s in shares[label]}
        assert {x[4]: x[5] for x in lines} == (want or {"": ""}), label
    assert sum(len(v) for k, v in by.items() if k[0] not in ("K-06", "K-22")) == 0


@pytest.mark.asyncio
async def test_a_country_narrows_what_it_can_and_names_the_rest(client, db):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    laila = await _register(client, db, "laila@inv.com", "Laila Hassan")
    omar = await _register(client, db, "omar@inv.com", "Omar Said")
    db("UPDATE users SET country_of_residence = 'EG' WHERE id = :u", u=laila)
    db("UPDATE users SET country_of_residence = 'AE' WHERE id = :u", u=omar)
    dubai = _property(db, "Dubai Creek", "dubai-creek", "active", left=50)
    athens = _property(db, "Athens Loft", "athens-loft", "active", left=50)
    db("UPDATE properties SET country = 'United Arab Emirates' WHERE id = :p", p=dubai)
    db("UPDATE properties SET country = 'GR' WHERE id = :p", p=athens)
    for who, prop, units in ((laila, dubai, 2), (omar, athens, 1), (omar, dubai, 3)):
        db(
            "INSERT INTO investments (user_id, property_id, units, amount, status, created_at,"
            " confirmed_at) VALUES (:u, :p, :n, :n * 100, 'confirmed', now() - interval '5 days',"
            " now() - interval '5 days')",
            u=who,
            p=prop,
            n=units,
        )

    async def summary(**countries) -> tuple[dict[str, str], dict[tuple[str, str], list]]:
        r = await client.get(URL, headers=admin, params=WIDE | countries)
        assert r.status_code == 200, r.text
        head, rows = _table(r.content)
        by: dict[tuple[str, str], list] = {}
        for x in rows:
            by.setdefault((x[1], x[2]), []).append(x)
        return head, by

    # the country of the property: the sales of its listings, as its records open them
    head, by = await summary(property_country="AE")
    assert "country of the property: AE" in head["Filters"]
    assert _money(by[("K-12", "Primary sales")]) == {"USD": "500.00"}
    assert by[("K-12", "Sales made")][0][5] == "2"
    narrowed = await _records(client, admin, "sales", WIDE, dim="property_country", value="AE")
    assert narrowed["value"] == [{"currency": "USD", "value": "500.00"}]
    # a figure whose records have no property is left out and named, never shown unnarrowed
    assert ("K-01", "Registered investors") not in by
    assert "Registered investors (K-01)" in head["Filters"]
    assert ("K-03", "Investors who bought") not in by
    # where the investor lives: their sales and the investors living there
    head, by = await summary(investor_country="eg")  # the code in any case
    assert _money(by[("K-12", "Primary sales")]) == {"USD": "200.00"}
    assert by[("K-01", "Registered investors")][0][5] == "1"
    assert ("K-05", "Published listings") not in by
    assert "Published listings (K-05)" in head["Filters"]
    # revenue lines name the broker or the provider, not the investor: left out and named
    assert ("K-19", "Platform revenue") not in by
    assert "Platform revenue (K-19)" in head["Filters"]
    # both: an investor living in the Emirates buying in the Emirates
    _, by = await summary(property_country="AE", investor_country="AE")
    assert _money(by[("K-12", "Primary sales")]) == {"USD": "300.00"}
    _, by = await summary(property_country="GR", investor_country="EG")
    assert _money(by[("K-12", "Primary sales")]) == {"USD": "0.00"}
    assert by[("K-12", "Sales made")][0][5:8] == ["0", "0", "0"]
    # every country is no filter
    head, by = await summary(property_country="all", investor_country="all")
    assert _money(by[("K-12", "Primary sales")]) == {"USD": "600.00"}
    assert "every country" in head["Filters"] and "left out, as" not in head["Filters"]
    for bad in ({"property_country": "XX"}, {"investor_country": "Egypt"}):
        r = await client.get(URL, headers=admin, params=WIDE | bad)
        assert r.status_code == 422, (bad, r.text)


@pytest.mark.asyncio
@pytest.mark.usefixtures("_folder")
async def test_downloaded_like_a_report_by_the_roles_that_download_it(client, db):
    boss, _ = await staff(client, db, "boss@x.com", roles=("executive",))
    finance, _ = await staff(client, db, "money@x.com", roles=("finance",))
    await _seed_listers(client, db)
    # in the library, with its filters, for the management that downloads from the dashboard
    lib = (await client.get(f"{CC}/reports", headers=boss)).json()["reports"]
    r27 = next(r for r in lib if r["code"] == "R-27")
    assert r27["address"] == URL and r27["formats"] == ["csv", "xlsx", "pdf"]
    assert [p["kind"] for p in r27["params"]] == ["period", "choice", "choice", "test"]
    assert r27["params"][1]["choices"][:2] == ["all", "AD"] and "AE" in r27["params"][2]["choices"]
    assert r27["columns"] == HEADER == list(reports.BY_CODE["R-27"].columns)
    # the executive downloads it; the download is logged as R-27
    r = await client.get(URL, headers=boss, params=WIDE)
    assert r.status_code == 200, r.text
    logged = db(
        "SELECT count(*) FROM audit_log WHERE action = 'cc.export'"
        " AND after->>'list' = 'executive_summary' AND entity_id = 'R-27'"
    )[0][0]
    assert logged == 1
    # as Excel and PDF through the downloads, with the filters chosen
    for fmt in ("xlsx", "pdf"):
        job, f = await _job(
            client,
            boss,
            address=f"{URL}?property_country=AE&start={WIDE['start']}",
            file_format=fmt,
        )
        assert job["status"] == "done" and job["list"] == "executive-summary", job
        assert f.status_code == 200
        if fmt == "pdf":
            assert f.content.startswith(b"%PDF")
        else:
            ws = load_workbook(io.BytesIO(f.content)).active
            values = [[c.value for c in row] for row in ws.iter_rows()]
            assert HEADER in values
            assert any("country of the property: AE" in str(v) for row in values for v in row)
    # the management reads and downloads it; approving it is a decision kept to a role that
    # acts on the dashboard's area (the platform admin), so it is not offered to them
    mine = (await client.get(f"{CC}/exports", headers=boss)).json()["rows"]
    assert mine and not any(j["may_approve"] for j in mine)
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    job, _ = await _job(client, admin, address=URL, file_format="pdf")
    mine = (await client.get(f"{CC}/exports", headers=admin)).json()["rows"]
    assert next(j for j in mine if j["id"] == job["id"])["may_approve"] is True
    # a role without the dashboard: neither the file nor the library entry
    assert (await client.get(URL, headers=finance, params=WIDE)).status_code == 403
    lib = (await client.get(f"{CC}/reports", headers=finance)).json()["reports"]
    assert "R-27" not in {r["code"] for r in lib}
    # the dashboard without the download right: it sees the figures, not the file
    db(
        "UPDATE staff_role_areas SET can_export = false"
        " WHERE role_key = 'executive' AND area = 'overview'"
    )
    assert (await client.get(URL, headers=boss, params=WIDE)).status_code == 403
    assert (await client.get(f"{CC}/dashboard/summary", headers=boss)).status_code == 200
    lib = (await client.get(f"{CC}/reports", headers=boss)).json()["reports"]
    assert "R-27" not in {r["code"] for r in lib}
