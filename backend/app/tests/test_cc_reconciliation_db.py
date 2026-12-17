"""S-35 / S-36: bank statements imported and matched, and the money differences (P4-6)."""

from __future__ import annotations

import pytest

from app.tests.cc_helpers import staff
from app.tests.test_bank_reconciliation_db import _account, _claim, _csv, _withdrawal
from app.tests.test_cc_markets_db import _get, _register

STATEMENT = _csv(
    "2026-04-10,Transfer from MONA ADEL ref ABC123,,1500.00,1500.00",
    "2026-04-10,Incoming transfer Rami,,700.00,2200.00",
    "2026-04-10,Payment to Mona Adel,WD-7KQ2PX,-200.00,2000.00",
    "2026-04-10,Bank charges,,-5.00,1995.00",
    "2026-04-09,Wrong credit,,40.00,2035.00",
    "2026-04-09,Wrong credit reversed,,-40.00,1995.00",
)


async def _upload(client, headers, acct, data: bytes, name="april.csv"):
    return await client.post(
        "/api/v1/cc/reconciliation/statements",
        headers=headers,
        data={"account": str(acct)},
        files={"file": (name, data, "text/csv")},
    )


async def _act(client, headers, line_id, action, **body):
    return await client.post(
        f"/api/v1/cc/reconciliation/lines/{line_id}/{action}", headers=headers, json=body
    )


def _by_desc(rows: list[dict]) -> dict[str, dict]:
    return {r["description"]: r for r in rows}


async def _seed(client, db) -> dict:
    mona = await _register(client, db, "mona@inv.com", "Mona Adel")
    acct = _account(db)
    claim = _claim(db, mona, 1500, reference="abc-123", sender="Mona Adel")
    rami = _claim(db, mona, 700, reference=None, sender="Somebody Else")
    wd = _withdrawal(db, mona, 200, ref="WD-7KQ2PX")
    return {"mona": mona, "acct": acct, "claim": claim, "rami": rami, "wd": wd}


@pytest.mark.asyncio
async def test_a_statement_is_imported_and_worked_line_by_line(client, db):
    fin, _ = await staff(client, db, "fin@x.com", roles=("finance",))
    s = await _seed(client, db)

    r = await _upload(client, fin, s["acct"], STATEMENT)
    assert r.status_code == 201, r.text
    assert r.json()["by_state"] == {
        "unmatched": 4,
        "matched": 2,
        "duplicate": 0,
        "reversed": 0,
        "excluded": 0,
    }
    st = (await _get(client, fin, "/reconciliation/statements")).json()
    assert st["total"] == 1 and st["rows"][0]["file_name"] == "april.csv"
    assert st["rows"][0]["imported_by"] == "fin@x.com"
    assert st["accounts"][0]["auto_match"] is True

    lines = (await _get(client, fin, "/reconciliation/lines")).json()
    assert lines["counts"]["matched"] == 2 and lines["total"] == 6
    rows = _by_desc(lines["rows"])
    m = rows["Transfer from MONA ADEL ref ABC123"]["match"]
    assert (m["method"], m["record"]["id"], m["record"]["party"]["name"]) == (
        "reference",
        s["claim"],
        "Mona Adel",
    )
    assert rows["Payment to Mona Adel"]["match"]["record"]["label"] == "WD-7KQ2PX"

    # the 700 credit: its sender's name is not on the line, so staff match it by hand
    rami = rows["Incoming transfer Rami"]
    c = (await _get(client, fin, f"/reconciliation/lines/{rami['id']}/candidates")).json()
    assert [x["id"] for x in c["records"]] == [s["rami"]] and c["records"][0]["in_window"]
    r = await _act(client, fin, rami["id"], "match", target_type="payment", target_id=s["rami"])
    assert r.json()["state"] == "matched"
    # undo needs a reason
    assert (await _act(client, fin, rami["id"], "unmatch")).status_code == 422
    r = await _act(client, fin, rami["id"], "unmatch", text="wrong sender")
    assert r.json()["state"] == "unmatched"

    # a bank charge is excluded with a note; the wrong credit and its reversal are paired
    charge = rows["Bank charges"]
    assert (await _act(client, fin, charge["id"], "exclude", text="bank fee")).json()[
        "state"
    ] == "excluded"
    wrong = rows["Wrong credit"]
    c = (await _get(client, fin, f"/reconciliation/lines/{wrong['id']}/candidates")).json()
    other = c["reversals"][0]["id"]
    assert other == rows["Wrong credit reversed"]["id"]
    r = await _act(client, fin, wrong["id"], "reverse", other_line_id=other)
    assert r.json()["state"] == "reversed"
    after = (await _get(client, fin, "/reconciliation/lines", state="reversed")).json()
    assert after["total"] == 2
    r = await _act(client, fin, wrong["id"], "reopen", text="not a reversal")
    assert r.json()["state"] == "unmatched"
    assert (await _act(client, fin, wrong["id"], "nonsense")).status_code == 422
    actions = {
        a
        for (a,) in db(
            "SELECT action FROM audit_log WHERE action LIKE 'bank_statement.%' AND actor_id"
            " = (SELECT id FROM users WHERE email = 'fin@x.com')"
        )
    }
    assert {"bank_statement.imported", "bank_statement.line.matched",
            "bank_statement.line.unmatched", "bank_statement.line.excluded",
            "bank_statement.line.reversed", "bank_statement.line.reopened"} <= actions  # fmt: skip

    # the same file again is refused; an overlapping one brings duplicates
    assert (await _upload(client, fin, s["acct"], STATEMENT)).status_code == 409
    more = _csv(
        "2026-04-10,Bank charges,,-5.00,1995.00",
        "2026-04-11,Late credit,,12.00,2007.00",
    )
    r = await _upload(client, fin, s["acct"], more, name="april-b.csv")
    assert r.json()["by_state"]["duplicate"] == 1

    out = (await _get(client, fin, "/reconciliation/lines", direction="out")).json()
    assert all(float(x["amount"]) < 0 for x in out["rows"])
    csv = await _get(client, fin, "/reconciliation/lines/export.csv")
    assert csv.status_code == 200 and "WD-7KQ2PX" in csv.text


@pytest.mark.asyncio
async def test_differences_show_both_sides(client, db):
    fin, _ = await staff(client, db, "fin@x.com", roles=("finance",))
    s = await _seed(client, db)
    # confirmed deposit the bank does not show, inside the statement's period
    lost = _claim(db, s["mona"], 333, reference="ZZZ-999", sender="Mona Adel", status="succeeded")
    # the same for a test account: left out
    tess = await _register(client, db, "tess@inv.com", "Tess Test")
    db("UPDATE users SET is_test = true WHERE id = :u", u=tess)
    _claim(db, tess, 444, status="succeeded")
    # paid out but not on the statement
    gone = _withdrawal(db, s["mona"], 90, ref="WD-NOTSEEN1")
    # outside every statement period: not a difference yet
    _claim(db, s["mona"], 555, status="succeeded", days_ago=60)
    # inside the period, but the bank may still book it after the statement ends: not yet
    _claim(db, s["mona"], 666, status="succeeded", days_ago=-14)

    assert (await _upload(client, fin, s["acct"], STATEMENT)).status_code == 201
    # a second statement: the bank charges again (a duplicate), and it runs from the end of
    # March to the end of April, so it covers the windows of the records of early April
    wide = _csv(
        "2026-04-10,Bank charges,,-5.00,1995.00",
        "2026-03-30,Interest,,1.00,1.00",
        "2026-04-30,Interest,,2.00,3.00",
    )
    await _upload(client, fin, s["acct"], wide, "b.csv")
    d = (await _get(client, fin, "/reconciliation/differences")).json()
    assert d["lines"]["unmatched"]["count"] == 6
    assert d["lines"]["unmatched"]["by_currency"] == [
        {"currency": "USD", "money_in": "743.00", "money_out": "-45.00"}
    ]
    assert d["lines"]["duplicate"]["count"] == 1
    assert d["deposits_not_on_statement"]["count"] == 1
    assert d["deposits_not_on_statement"]["rows"][0]["id"] == lost
    assert d["deposits_not_on_statement"]["amount"] == "333.00"
    assert [x["id"] for x in d["withdrawals_not_on_statement"]["rows"]] == [gone]
    t = (await _get(client, fin, "/reconciliation/differences", include_test="true")).json()
    assert t["deposits_not_on_statement"]["count"] == 2


@pytest.mark.asyncio
async def test_reconciliation_rights_and_masking(client, db):
    await staff(client, db, "admin@x.com", admin=True)
    fin, _ = await staff(client, db, "fin@x.com", roles=("finance",))
    s = await _seed(client, db)
    assert (await _upload(client, fin, s["acct"], STATEMENT)).status_code == 201

    db("INSERT INTO staff_roles (key, name, name_ar, sort) VALUES ('fv', 'Fv', 'مالية', 99)")
    db("INSERT INTO staff_role_areas (role_key, area, access) VALUES ('fv', 'finance', 'view')")
    fv, _ = await staff(client, db, "fv@x.com", roles=("fv",))
    lines = (await _get(client, fv, "/reconciliation/lines")).json()
    assert lines["total"] == 6
    text = str(lines)
    # the WD- number is the platform's own; the bank's text and the names are masked
    for secret in ("MONA ADEL", "Mona Adel", "abc-123", "Bank charges"):
        assert secret not in text, secret
    line = lines["rows"][0]["id"]
    # viewing only: no import, no action, no export
    assert (await _upload(client, fv, s["acct"], b"x", "x.csv")).status_code == 403
    assert (await _act(client, fv, line, "exclude", text="x")).status_code == 403
    assert (await _get(client, fv, "/reconciliation/lines/export.csv")).status_code == 403

    cs, _ = await staff(client, db, "cs@x.com", roles=("customer_service",))
    for path in ("/reconciliation/statements", "/reconciliation/lines",
                 "/reconciliation/differences"):  # fmt: skip
        assert (await _get(client, cs, path)).status_code == 403, path
    assert (await _get(client, fin, "/reconciliation/lines", state="bogus")).status_code == 422
