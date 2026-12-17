"""P5-4 (S-47; REQ-101): the report builder. A dataset of the library, its columns, period and
filters, conditions, grouping with totals; the preview; the file; and a template that is run
again with the same result, by its owner and by colleagues it is shared with, each under their
own rights."""

from __future__ import annotations

import io
import uuid
from decimal import Decimal

import pytest
from openpyxl import load_workbook

from app.core.config import get_settings
from app.services.control import builder, report_build
from app.tests.cc_helpers import staff
from app.tests.test_cc_listers_db import _seed as _seed_listers
from app.tests.test_cc_money_db import _seed as _seed_money

CC = "/api/v1/cc"
REVENUE_BY_KIND = {
    "dataset": "R-18",
    "conditions": [{"column": "Group", "op": "is", "value": "earned"}],
    "group_by": ["Kind"],
    "totals": ["Amount (USD)"],
}


@pytest.fixture
def _folder(monkeypatch, tmp_path):
    monkeypatch.setattr(get_settings(), "cc_export_dir", str(tmp_path))
    return tmp_path


async def _preview(client, headers, spec, name="") -> dict:
    r = await client.post(
        f"{CC}/builder/preview", headers=headers, json={"spec": spec, "name": name}
    )
    assert r.status_code == 200, r.text
    return r.json()


async def _file_of(client, headers, job_id) -> tuple[dict, object]:
    rows = (await client.get(f"{CC}/exports", headers=headers)).json()["rows"]
    job = next(j for j in rows if j["id"] == job_id)
    return job, await client.get(f"{CC}/exports/{job_id}/file", headers=headers)


@pytest.mark.asyncio
async def test_a_built_report_is_previewed_saved_and_run_again_the_same(client, db, _folder):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    await _seed_money(client, db)

    page = (await client.get(f"{CC}/builder", headers=admin)).json()
    codes = {d["code"] for d in page["datasets"]}
    # the library's lists; not the statements (their own documents) R-24 data quality joined in P5-7
    assert "R-18" in codes and "R-01" in codes
    assert not {"R-02", "R-04"} & codes
    assert {o["op"] for o in page["ops"]} == set(report_build.OPS)
    assert page["templates"] == []

    out = await _preview(client, admin, REVENUE_BY_KIND)
    assert out["header"] == ["Kind", "Records", "Total Amount (USD)"]
    # the two transfer fees (5 + 3) and the withdrawal fee; the fee on the test listing out
    assert out["rows"] == [["Transfer fee", 2, "8.00"], ["Withdrawal fee", 1, "2.00"]]
    assert (out["total"], out["source_rows"]) == (2, 3)
    assert "conditions: Group is earned" in out["filters"]
    assert "grouped by: Kind" in out["filters"] and "totals of: Amount (USD)" in out["filters"]
    assert out["formats"] == ["csv", "xlsx", "pdf"]  # a summary prints
    assert out["spec"]["columns"] == [] and out["spec"]["include_test"] is False

    # with test data: the test listing's fee is in
    with_test = await _preview(client, admin, {**REVENUE_BY_KIND, "include_test": True})
    assert with_test["rows"][0] == ["Transfer fee", 3, "12.00"]
    assert with_test["fingerprint"] != out["fingerprint"]

    # saved as a template, then run again: the same rows and the same fingerprint
    r = await client.post(
        f"{CC}/builder/templates",
        headers=admin,
        json={"name": "  Fees  by kind ", "spec": REVENUE_BY_KIND},
    )
    assert r.status_code == 200, r.text
    t = r.json()
    assert (t["name"], t["dataset"], t["mine"], t["usable"]) == ("Fees by kind", "R-18", True, True)
    for _ in range(2):
        r = await client.post(f"{CC}/builder/templates/{t['id']}/preview", headers=admin)
        assert r.status_code == 200, r.text
        again = r.json()
        assert again["rows"] == out["rows"] and again["fingerprint"] == out["fingerprint"]
        assert again["title"] == "Platform revenue (R-18): Fees by kind"
        assert again["template"]["id"] == t["id"]

    # the same name again is refused; the template is listed
    r = await client.post(
        f"{CC}/builder/templates",
        headers=admin,
        json={"name": "fees BY kind", "spec": REVENUE_BY_KIND},
    )
    assert r.status_code == 409, r.text
    listed = (await client.get(f"{CC}/builder", headers=admin)).json()["templates"]
    assert [x["name"] for x in listed] == ["Fees by kind"]

    # the template as an Excel file: the same rows as on screen, the header says how
    r = await client.post(
        f"{CC}/builder/templates/{t['id']}/download",
        headers=admin,
        json={"file_format": "xlsx"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["built"] == {"dataset": "R-18", "name": "Fees by kind"}
    job, f = await _file_of(client, admin, r.json()["id"])
    assert (job["status"], job["rows"]) == ("done", 2), job
    ws = load_workbook(io.BytesIO(f.content)).active
    cells = [[c for c in row if c is not None] for row in ws.iter_rows(values_only=True)]
    assert cells[0] == ["Capimax PropShare", "Platform revenue (R-18): Fees by kind"]
    assert f"result fingerprint: {out['fingerprint'][:16]}" in cells[1][1]
    assert cells[7] == ["Kind", "Records", "Total Amount (USD)"]
    assert [c[:2] for c in cells[8:]] == [["Transfer fee", 2], ["Withdrawal fee", 1]]

    # asked for again (as PDF): the same choices
    r = await client.post(
        f"{CC}/exports/{job['id']}/again", headers=admin, json={"file_format": "pdf"}
    )
    assert r.status_code == 200, r.text
    again, f = await _file_of(client, admin, r.json()["id"])
    assert (again["status"], again["rows"], again["built"]["name"]) == ("done", 2, "Fees by kind")
    assert f.content[:5] == b"%PDF-"

    # in the audit log: the previews, the template, the file with its choices
    actions = [a for (a,) in db("SELECT action FROM audit_log WHERE action LIKE 'cc.%'")]
    assert actions.count("cc.report_previewed") == 4
    assert "cc.report_template_saved" in actions
    asked = db(
        "SELECT after FROM audit_log WHERE action = 'cc.export_requested' ORDER BY created_at"
    )
    assert asked[0][0]["build"]["group_by"] == ["Kind"]
    seen = db(
        "SELECT after FROM audit_log WHERE action = 'cc.report_previewed' ORDER BY created_at"
    )
    assert seen[0][0]["built"] == "R-18" and seen[0][0]["rows_before"] == 3
    ips = db("SELECT ip FROM audit_log WHERE action = 'cc.report_previewed'")
    saved_ip = db("SELECT ip FROM audit_log WHERE action = 'cc.report_template_saved'")
    assert {x for (x,) in ips} == {x for (x,) in saved_ip}


@pytest.mark.asyncio
async def test_columns_and_conditions_are_on_the_values_the_role_sees(client, db, _folder):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    await _seed_listers(client, db)
    spec = {
        "dataset": "R-01",
        "columns": ["Name", "Email"],
        "conditions": [{"column": "Email", "op": "contains", "value": "LAILA"}],
    }
    out = await _preview(client, admin, spec)
    assert out["header"] == ["Name", "Email"]  # the list's own order
    assert [r[1] for r in out["rows"]] == ["laila@inv.com"]
    assert out["formats"] == ["csv", "xlsx"]  # a list without a PDF stays without one

    # a role that sees no personal data: the condition meets the masked value only, so it
    # cannot tell whether a hidden email holds a name
    viewer, _ = await staff(client, db, "view@cc.com", roles=("auditor",))
    db("UPDATE staff_roles SET sees_personal = false WHERE key = 'auditor'")
    hidden = await _preview(client, viewer, spec)
    assert hidden["rows"] == [] and hidden["source_rows"] == out["source_rows"]
    shown = await _preview(
        client,
        viewer,
        {**spec, "conditions": [{"column": "Email", "op": "contains", "value": "@inv.com"}]},
    )
    assert shown["rows"] and all("•" in r[1] for r in shown["rows"])

    # the file of a built list keeps the chosen columns
    r = await client.post(
        f"{CC}/builder/download",
        headers=admin,
        json={"spec": spec, "file_format": "csv", "name": "Laila"},
    )
    assert r.status_code == 200, r.text
    job, f = await _file_of(client, admin, r.json()["id"])
    lines = f.content.decode("utf-8-sig").splitlines()
    assert job["rows"] == 1 and lines[7] == "Name,Email" and "laila@inv.com" in lines[8]
    assert lines[0].endswith(': Laila"')
    r = await client.post(
        f"{CC}/builder/download", headers=admin, json={"spec": spec, "file_format": "pdf"}
    )
    assert r.status_code == 422


@pytest.mark.asyncio
async def test_templates_belong_to_their_owner_and_are_shared_by_choice(client, db, _folder):
    owner, _ = await staff(client, db, "owner@x.com", admin=True)
    other, _ = await staff(client, db, "other@x.com", admin=True)
    fin, _ = await staff(client, db, "fin@cc.com", roles=("finance",))
    await _seed_money(client, db)

    async def save(spec, name, shared):
        r = await client.post(
            f"{CC}/builder/templates",
            headers=owner,
            json={"name": name, "spec": spec, "shared": shared},
        )
        assert r.status_code == 200, r.text
        return r.json()["id"]

    by_kind = {k: v for k, v in REVENUE_BY_KIND.items() if k != "conditions"}
    private = await save(REVENUE_BY_KIND, "Mine", False)
    fees = await save(by_kind, "Fees for the team", True)
    people = await save({"dataset": "R-01", "columns": ["Email"]}, "People", True)
    # a condition value typed by an owner who sees more than finance (an admin)
    earned = await save(REVENUE_BY_KIND, "Earned fees", True)

    def names(h):
        return client.get(f"{CC}/builder", headers=h)

    assert [t["name"] for t in (await names(other)).json()["templates"]] == [
        "Earned fees",
        "Fees for the team",
        "People",
    ]
    # finance downloads revenue but not the investors list: that template is not theirs to
    # run; and a template whose condition holds a value typed by someone who sees more than
    # finance is not shown to finance (the value could name a person)
    fin_list = (await names(fin)).json()["templates"]
    assert [(t["name"], t["mine"]) for t in fin_list] == [("Fees for the team", False)]
    r = await client.post(f"{CC}/builder/templates/{earned}/preview", headers=fin)
    assert r.status_code == 404
    r = await client.post(f"{CC}/builder/templates/{people}/preview", headers=fin)
    assert r.status_code == 404
    r = await client.post(f"{CC}/builder/templates/{private}/preview", headers=other)
    assert r.status_code == 404
    r = await client.post(f"{CC}/builder/templates/{fees}/preview", headers=fin)
    assert r.status_code == 200, r.text

    # only the owner changes or deletes it
    body = {"name": "Taken over", "spec": REVENUE_BY_KIND, "shared": True}
    r = await client.put(f"{CC}/builder/templates/{fees}", headers=other, json=body)
    assert r.status_code == 403
    r = await client.delete(f"{CC}/builder/templates/{fees}", headers=other)
    assert r.status_code == 403
    r = await client.put(
        f"{CC}/builder/templates/{fees}",
        headers=owner,
        json={**body, "name": "Fees", "spec": {**by_kind, "group_by": []}},
    )
    assert r.status_code == 200, r.text
    assert r.json()["spec"]["group_by"] == [] and r.json()["name"] == "Fees"
    r = await client.post(f"{CC}/builder/templates/{fees}/preview", headers=other)
    assert r.json()["header"] == ["Records", "Total Amount (USD)"]
    assert r.json()["rows"] == [[3, "10.00"]]  # totals over every record
    r = await client.delete(f"{CC}/builder/templates/{fees}", headers=owner)
    assert r.status_code == 200
    r = await client.post(f"{CC}/builder/templates/{fees}/preview", headers=owner)
    assert r.status_code == 404
    saved = db(
        "SELECT action, before FROM audit_log WHERE entity_type = 'report_template' "
        "AND entity_id = :i ORDER BY created_at",
        i=fees,
    )
    assert [(a, bool(b)) for a, b in saved] == [
        ("cc.report_template_saved", False),
        ("cc.report_template_saved", True),
        ("cc.report_template_deleted", True),
    ]

    # a colleague whose role sees less than the owner saw is not shown the template: its
    # condition values could name a person
    nosy, _ = await staff(client, db, "nosy@cc.com", roles=("finance",))
    db("UPDATE staff_roles SET sees_personal = false WHERE key = 'finance'")
    assert (await names(nosy)).json()["templates"] == []
    r = await client.post(f"{CC}/builder/templates/{private}/preview", headers=nosy)
    assert r.status_code == 404
    db("UPDATE staff_roles SET sees_personal = true WHERE key = 'finance'")

    # an own template whose dataset the role no longer downloads is listed as such
    db(
        "DELETE FROM user_roles WHERE role = 'admin' "
        "AND user_id = (SELECT id FROM users WHERE email = 'owner@x.com')"
    )
    db(
        "INSERT INTO staff_members (user_id, role_key) "
        "SELECT id, 'finance' FROM users WHERE email = 'owner@x.com'"
    )
    mine = {t["name"]: t["usable"] for t in (await names(owner)).json()["templates"]}
    assert mine == {"Earned fees": True, "Mine": True, "People": False}
    r = await client.post(f"{CC}/builder/templates/{people}/preview", headers=owner)
    assert r.status_code == 403


@pytest.mark.asyncio
async def test_choices_the_dataset_does_not_have_are_refused(client, db, monkeypatch):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    fin, _ = await staff(client, db, "fin@cc.com", roles=("finance",))
    await _seed_money(client, db)
    bad = [
        ({"dataset": "R-99"}, 404),
        ({"dataset": "R-02"}, 404),  # a statement, downloaded as it is
        ({"dataset": "R-04"}, 404),  # the other statement
        ({"dataset": "R-18", "columns": ["Shoe size"]}, 422),
        ({"dataset": "R-18", "conditions": [{"column": "Kind", "op": "like", "value": "x"}]}, 422),
        ({"dataset": "R-18", "conditions": [{"column": "Kind", "op": "is"}]}, 422),
        (
            {"dataset": "R-18", "conditions": [{"column": "Kind", "op": "is", "value": "x" * 201}]},
            422,
        ),
        ({"dataset": "R-18", "conditions": [{"column": "Kind", "op": "empty"}] * 11}, 422),
        ({"dataset": "R-18", "group_by": ["Kind"], "totals": ["Kind"]}, 422),
        ({"dataset": "R-18", "group_by": ["Kind", "Group", "When (UTC)", "Amount (USD)"]}, 422),
        ({"dataset": "R-18", "start": "2026-03-01", "end": "2026-02-01"}, 422),
        ({"dataset": "R-18", "start": "2026-02-30"}, 422),
        ({"dataset": "R-18", "include_test": "yes"}, 422),
        ({"dataset": "R-01", "start": "2026-01-01"}, 422),  # no period
        ({"dataset": "R-10", "include_test": True}, 422),  # no test data to show
        ({"dataset": "R-18", "record": str(uuid.uuid4())}, 422),  # not about one record
        ({"dataset": "R-07"}, 422),  # about one property: its id
        ({"dataset": "R-15", "choice": {"state": "lost"}}, 422),
        ({"dataset": "R-15", "choice": {"colour": "red"}}, 422),
        ({"dataset": "R-18", "conditions": [{"column": "Kind", "op": ["is"], "value": "x"}]}, 422),
        (
            {"dataset": "R-18", "conditions": [{"column": "Kind", "op": "is", "value": "a\u0000"}]},
            422,
        ),
    ]
    for spec, status in bad:
        r = await client.post(f"{CC}/builder/preview", headers=admin, json={"spec": spec})
        assert r.status_code == status, (spec, r.text)

    # a dataset the role does not download
    r = await client.post(f"{CC}/builder/preview", headers=fin, json={"spec": {"dataset": "R-01"}})
    assert r.status_code == 403
    nobody, _ = await staff(client, db, "nobody@x.com")
    r = await client.get(f"{CC}/builder", headers=nobody)
    assert r.status_code == 403

    r = await client.post(
        f"{CC}/builder/templates",
        headers=admin,
        json={"name": "bad\u0000name", "spec": {"dataset": "R-18"}},
    )
    assert r.status_code == 422

    # a column of words cannot be totalled: said when it runs, and logged as a failed preview
    r = await client.post(
        f"{CC}/builder/preview",
        headers=admin,
        json={"spec": {"dataset": "R-18", "totals": ["Kind"]}},
    )
    assert r.status_code == 422 and r.json()["error"]["code"] == "CC_BAD_TOTAL"
    failed = db(
        "SELECT after, ip FROM audit_log WHERE action = 'cc.report_preview_failed' "
        "ORDER BY created_at"
    )
    assert failed[-1][0]["error"] == "CC_BAD_TOTAL" and failed[-1][0]["build"]["totals"] == ["Kind"]

    # a list longer than the preview reads is not previewed, and says why
    monkeypatch.setattr(builder, "PREVIEW_MAX", 2)
    r = await client.post(
        f"{CC}/builder/preview", headers=admin, json={"spec": {"dataset": "R-18"}}
    )
    assert r.status_code == 422 and r.json()["error"]["code"] == "CC_PREVIEW_TOO_LARGE"
    # a choice of the list is kept: R-15's state, R-21's kind with its own columns
    monkeypatch.setattr(builder, "PREVIEW_MAX", 50_000)
    out = await _preview(client, admin, {"dataset": "R-21", "choice": {"kind": "gifts"}})
    assert out["spec"]["choice"] == {"kind": "gifts"}
    assert out["header"] == list(builder.BY_CODE["R-21"].columns_by["gifts"])


def test_conditions_groups_and_the_fingerprint():
    header = ["When", "Kind", "Amount"]
    rows = [
        ["2026-12-01 10:00:00", "Fee", "1,000.50"],
        ["2026-12-02 09:00:00", "Fee", "2"],
        ["2026-11-30 23:00:00", None, ""],
        ["2026-12-01 00:00:00", "Gift", "-1.25"],
    ]
    # a day takes in every time of that day; numbers compare as numbers
    assert report_build.matches("2026-12-01 10:00:00", "lte", "2026-12-01")
    assert not report_build.matches("2026-12-02 00:00:00", "lte", "2026-12-01")
    assert report_build.matches("1,000.50", "gte", "999")
    assert not report_build.matches("", "gte", "0")
    assert report_build.matches(None, "empty", "")
    assert report_build.matches(" Fee ", "is", "fee")
    # a number never meets a cell that is not one; "is" compares numbers as numbers
    for cell in ("—", "N/A", "••••12"):
        assert not report_build.matches(cell, "gte", "100")
        assert not report_build.matches(cell, "lte", "100")
    assert report_build.matches("100.00", "is", "100")
    assert not report_build.matches("100.00", "is_not", "100")
    assert report_build.number("1,2") is None and report_build.number("12,345.5") == Decimal(
        "12345.5"
    )

    spec = {
        "conditions": [{"column": "When", "op": "gte", "value": "2026-12-01"}],
        "group_by": ["Kind"],
        "totals": ["Amount"],
    }
    h, out, notes = report_build.apply(spec, header, rows)
    assert h == ["Kind", "Records", "Total Amount"]
    assert out == [["Fee", 2, Decimal("1002.50")], ["Gift", 1, Decimal("-1.25")]]
    assert notes == [
        "conditions: When at least 2026-12-01",
        "grouped by: Kind",
        "totals of: Amount",
    ]
    # nothing grouped: one line of totals; an empty value is a group of its own
    _, out, _ = report_build.apply({"totals": ["Amount"]}, header, rows)
    assert out == [[4, Decimal("1001.25")]]
    _, out, _ = report_build.apply(
        {"totals": ["Amount"], "conditions": [{"column": "Kind", "op": "is", "value": "none"}]},
        header,
        rows,
    )
    assert out == [[0, Decimal(0)]]
    _, out, _ = report_build.apply({"group_by": ["Kind"]}, header, rows)
    assert out == [["", 1], ["Fee", 2], ["Gift", 1]]
    # numbers in their order, then words; the same order whatever order the rows come in
    keyed = [["10"], ["9"], ["paid"], ["Paid"], ["1,000"]]
    for order in (keyed, list(reversed(keyed))):
        _, out, _ = report_build.apply({"group_by": ["K"]}, ["K"], order)
        assert [r[0] for r in out] == ["9", "10", "1,000", "Paid", "paid"]

    # the fingerprint is of the records, whatever their order
    a = report_build.fingerprint(header, rows)
    assert a == report_build.fingerprint(header, list(reversed(rows)))
    assert a != report_build.fingerprint(header, rows[:3])
    assert a != report_build.fingerprint(["When", "Kind", "Sum"], rows)
