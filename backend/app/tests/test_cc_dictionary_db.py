"""P5-6 (S-50; REQ-099, REQ-107, REQ-109, AC-21): the data and indicator dictionary. Every
indicator has a meaning, a calculation, sources that exist and a responsible party; one not
built is "not available", never 0; every column of every report has a meaning and a source;
and the dictionary says what the screens say, because it reads the same definitions."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.services.control import (
    dictionary,
    field_words,
    investors,
    kpis,
    properties,
    reports,
    stats,
)
from app.services.control.access import AREAS
from app.tests.cc_helpers import staff

CC = "/api/v1/cc"
PAGES = (Path(__file__).resolve().parents[3] / "src" / "pages" / "control" / "pages.ts").read_text(
    encoding="utf-8"
)
SCREENS = set(re.findall(r'path: "([a-z-]*)"', PAGES))


def _schema(db) -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for table, column in db(
        "SELECT table_name, column_name FROM information_schema.columns "
        "WHERE table_schema = 'public'"
    ):
        found.setdefault(table, set()).add(column)
    return found


def _missing(schema: dict[str, set[str]], source: str) -> list[str]:
    """The table.column names in a source that the database does not have."""
    out = []
    for name in re.findall(r"\b([a-z_]+)(?:\.([a-z_]+))?", source):
        table, column = name
        if table in ("sum", "count", "max", "min", "avg", "distinct", "and", "or", "less", "of"):
            continue
        if table not in schema:
            out.append(table)
        elif column and column not in schema[table]:
            out.append(f"{table}.{column}")
    return out


def test_every_indicator_is_defined_once_and_said_as_its_screen_says():
    codes = [k.code for k in dictionary.KPIS]
    assert codes == [f"K-{i:02d}" for i in range(1, 38)]
    for k in dictionary.KPIS:
        assert k.label and k.description.endswith(".") and k.calculation.endswith("."), k.code
        assert k.sources and k.area in AREAS, k.code
        # available: shown on a screen that exists; otherwise "not available" with the reason
        if k.screen:
            page, _, part = k.screen.partition("/")
            assert page in SCREENS, k.code
            if page == "dashboard":  # a screen of the executive dashboard (P6)
                assert part in kpis.SCREENS, k.code
        else:
            assert k.waits, k.code
    # every indicator the dashboard works out is available
    for f in kpis.FIGURES_LIST:
        assert dictionary.BY_CODE[f.kpi].screen, f.kpi
    # the indicators on a screen take their meaning from the screen's own code
    for code, key in (("K-01", "registered"), ("K-02", "verified"), ("K-03", "bought")):
        assert dictionary.BY_CODE[code].description == investors.SEGMENTS[key][2]
        assert investors.SEGMENTS[key][0] == code
    for code, key in (("K-07", "contracted"), ("K-08", "open")):
        assert dictionary.BY_CODE[code].description == properties.SEGMENTS[key][2]
        assert properties.SEGMENTS[key][0] == code
    # K-05 is the count by state: the screen's lists of every listing and of the published ones
    assert properties.SEGMENTS["all"][0] == properties.SEGMENTS["published"][0] == "K-05"
    labels = {t.label for t in dictionary.TERMS}
    assert dictionary.NOT_AVAILABLE in labels and "Period" in labels


def test_every_report_column_has_a_meaning_and_a_source():
    wanted: dict[str, set[str]] = {}
    for r in reports.REPORTS:
        heads = set(r.columns)
        for cols in r.columns_by.values():
            heads |= set(cols)
        if heads:
            wanted[r.code] = heads
    assert set(field_words.COLUMNS) == set(wanted)
    for code, heads in wanted.items():
        assert set(field_words.COLUMNS[code]) == heads, code
        for head, f in field_words.COLUMNS[code].items():
            assert f.meaning[:1].isupper() and f.meaning.endswith("."), (code, head)
            assert '"' not in f.meaning and f.source, (code, head)


def test_the_sources_are_real(db):
    schema = _schema(db)
    for k in dictionary.KPIS:
        if k.waits and "DF-" in k.waits:
            continue  # waits on a table the platform does not have yet
        for s in k.sources:
            assert not _missing(schema, s), (k.code, s, _missing(schema, s))
    for code, cols in field_words.COLUMNS.items():
        for head, f in cols.items():
            tables = [t for t, _ in re.findall(r"\b([a-z_]+)\.([a-z_]+)", f.source)]
            assert all(t in schema for t in tables), (code, head, f.source)
    for c in stats.CATEGORIES:
        sources = dictionary._category(c)["sources"]
        assert sources and all(t in schema for t in sources), (c.key, sources)


@pytest.mark.asyncio
async def test_every_member_of_staff_reads_it(client, db):
    lister, _ = await staff(client, db, "lister@cc.com", roles=("listings",))
    page = await client.get(f"{CC}/dictionary", headers=lister)
    assert page.status_code == 200, page.text
    d = page.json()
    assert [k["code"] for k in d["kpis"]][:2] == ["K-01", "K-02"]
    k30 = next(k for k in d["kpis"] if k["code"] == "K-30")
    assert k30["available"] is False and k30["waits"]
    k01 = next(k for k in d["kpis"] if k["code"] == "K-01")
    assert k01["available"] is True and k01["screen"] == "investors"
    r18 = next(r for r in d["reports"] if r["code"] == "R-18")
    assert all(c["meaning"] and c["source"] for c in r18["columns"])
    assert {c["key"] for c in d["categories"]} == {c.key for c in stats.CATEGORIES}
    # who answers for a figure: the roles that act in its area, read from the roles themselves
    acting = {
        (area, key)
        for area, key in db("SELECT area, role_key FROM staff_role_areas WHERE access = 'act'")
    }
    shown = {(area, r["key"]) for area, roles in d["owners"].items() for r in roles}
    assert shown == acting
    db(
        "UPDATE staff_role_areas SET access = 'view' WHERE role_key = 'finance' AND area = 'finance'"  # noqa: E501
    )
    d = (await client.get(f"{CC}/dictionary", headers=lister)).json()
    assert "finance" not in {r["key"] for r in d["owners"].get("finance", [])}

    # not staff: no Control Center at all
    investor, _ = await staff(client, db, "investor@x.com")
    assert (await client.get(f"{CC}/dictionary", headers=investor)).status_code == 403


def test_the_stats_screen_says_what_the_dictionary_says() -> None:
    """The statistics page keeps its own copy of each category's words (so it is translated);
    the copy must be the server's, or the screen and the dictionary would say different things."""
    import re
    from pathlib import Path

    from app.services.control import stats

    src = (Path(__file__).resolve().parents[3] / "src/pages/control/Stats.tsx").read_text(
        encoding="utf-8"
    )

    def table(name: str) -> dict[str, str]:
        body = src.split(f"const {name}: Record<string, string> = {{", 1)[1].split("\n};", 1)[0]
        return {k: v for k, v in re.findall(r'^\s*(\w+):\s*"([^"]*)"', body, re.M)}

    words, active = table("WORDS"), table("ACTIVE")
    for c in stats.CATEGORIES:
        assert words.get(c.key) == c.words, c.key
        if c.active_words:
            got = active.get(c.key, "")
            assert got.rstrip(".").lower() == c.active_words.lower(), c.key
        else:
            assert c.key not in active, c.key
