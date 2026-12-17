"""P5-8 (S-52, DF-17, R-29; REQ-110, REQ-109): lists as they were at the end of a month.

A month before the first snapshot is rebuilt from the ledgers (holdings, wallet balances) and
says so; arrears of such a month are "not available", never 0. The cron keeps the month that
ended last once; from then on the month is read from its snapshot, whatever changes later. Each
list needs its own area (holdings and arrears: after-sales; balances: finance), and names are
masked for a role that does not see personal data."""

from __future__ import annotations

import csv
import datetime as dt
import io

import pytest

from app.core.config import get_settings
from app.core.errors import AppError
from app.services.control import builder, field_words, history, reports, schedules
from app.tests.cc_helpers import staff
from app.tests.test_cc_markets_db import _property, _register

CC = "/api/v1/cc"


def test_the_month_rules_and_the_report():
    today = dt.date(2026, 12, 13)
    assert history.month_end(None, today) == dt.date(2026, 11, 30)
    assert history.month_end("2026-11", today) == dt.date(2026, 11, 30)
    assert history.month_end("2028-02", dt.date(2028, 3, 1)) == dt.date(2028, 2, 29)
    assert history.last_month_end(dt.date(2027, 1, 5)) == dt.date(2026, 12, 31)
    for bad in ("2026-12", "2027-01", "nonsense", "2026-13", "1999-12"):
        with pytest.raises(AppError):
            history.month_end(bad, today)
    assert history._end(dt.date(2026, 11, 30)) == dt.datetime(2026, 12, 1, tzinfo=dt.UTC)
    r29 = reports.BY_CODE["R-29"]
    assert not r29.waits and r29.screen == "history" and r29.path == "/history/export.csv"
    assert {k: list(v) for k, v in r29.columns_by.items()} == {
        k: list(v) for k, v in history.HEADER.items()
    }
    # a late cron keeps every month missed since the last kept; the first run only the last
    d = dt.date
    assert history._months_after(None, d(2026, 11, 30)) == [d(2026, 11, 30)]
    assert history._months_after(d(2026, 11, 30), d(2026, 11, 30)) == []
    assert history._months_after(d(2026, 8, 31), d(2026, 11, 30)) == [
        d(2026, 9, 30),
        d(2026, 10, 31),
        d(2026, 11, 30),
    ]
    # the builder and the schedules carry the month (a re-run makes the same file)
    spec = {"dataset": "R-29", "choice": {"kind": "wallets"}, "as_of": "2026-10"}
    assert builder.address(spec).endswith("/history/export.csv?kind=wallets&as_of=2026-10")
    run = schedules._with_period(dict(spec), "monthly", dt.datetime(2027, 1, 2, tzinfo=dt.UTC))
    assert run["as_of"] == "2026-12"
    every = {c for cols in history.HEADER.values() for c in cols}
    assert set(field_words.COLUMNS["R-29"]) == every
    assert set(history.AREA.values()) == set(r29.areas)


def _at(day: dt.date, hours: int = 12) -> dt.datetime:
    return dt.datetime(day.year, day.month, day.day, tzinfo=dt.UTC) + dt.timedelta(hours=hours)


def _units(db, user, prop, units, at) -> None:
    db(
        "INSERT INTO ownership_ledger (user_id, property_id, units, unit_price, reason,"
        " created_at) VALUES (:u, :p, :n, 100, 'purchase', :a)",
        u=user,
        p=prop,
        n=units,
        a=at,
    )


def _money(db, user, amount, at) -> None:
    db(
        "INSERT INTO transactions (user_id, type, amount, status, created_at)"
        " VALUES (:u, 'deposit', :m, 'completed', :a)",
        u=user,
        m=amount,
        a=at,
    )


def _plan(db, who, prop, created) -> object:
    return db(
        "INSERT INTO installment_plans (investor_id, property_id, units_total, unit_price,"
        " down_payment_pct, duration_months, fee_rate, management_fee_rate, status, created_at)"
        " VALUES (:o, :p, 4, 100, 25, 3, 4, 1, 'active', :c) RETURNING id",
        o=who,
        p=prop,
        c=created,
    )[0][0]


def _due(db, plan, seq, due, status="scheduled", paid=None) -> None:
    db(
        "INSERT INTO installment_payments (plan_id, seq, kind, due_date, base_amount,"
        " fee_amount, total_amount, vest_units, status, paid_at) VALUES (:p, :s, 'installment',"
        " :d, 100, 4, 104, 1, :st, :pa)",
        p=plan,
        s=seq,
        d=due,
        st=status,
        pa=paid,
    )


async def _seed(client, db) -> dict:
    """At the end of last month (L): Laila holds 7 Marina units at 90 (the price changed to 100
    after L) and has 200 in her wallet; Omar holds 4 Creek units at 100 and has 30; Laila owes
    two installments (one paid only after L). Tess is a test account."""
    last = history.last_month_end(dt.datetime.now(dt.UTC).date())
    end = history._end(last)
    laila = await _register(client, db, "laila@inv.com", "Laila Hassan")
    omar = await _register(client, db, "omar@inv.com", "Omar Said")
    tess = await _register(client, db, "tess@inv.com", "Tess Test")
    db("UPDATE users SET is_test = true WHERE id = :u", u=tess)
    for who in (laila, omar, tess):  # members since well before the month end
        db("UPDATE users SET created_at = :a WHERE id = :u", a=_at(last - dt.timedelta(90)), u=who)
    marina = _property(db, "Marina Heights", "marina")
    creek = _property(db, "Creek Tower", "creek")
    _units(db, laila, marina, 10, _at(last - dt.timedelta(days=20)))
    _units(db, laila, marina, -3, _at(last - dt.timedelta(days=2)))
    _units(db, laila, marina, 5, end + dt.timedelta(hours=1))  # after the month end
    _units(db, omar, creek, 4, _at(last - dt.timedelta(days=5)))
    _units(db, tess, marina, 2, _at(last - dt.timedelta(days=5)))
    db(
        "INSERT INTO property_prices (property_id, previous_price, price, label, effective_from)"
        " VALUES (:p, 90, 100, 'Valuation', :e)",
        p=marina,
        e=end + dt.timedelta(days=2),
    )
    _money(db, laila, 200, _at(last - dt.timedelta(days=10)))
    _money(db, laila, -50, end + dt.timedelta(days=1))
    _money(db, omar, 30, _at(last - dt.timedelta(days=3)))
    _money(db, omar, -30, end + dt.timedelta(hours=1))
    _money(db, tess, 9, _at(last - dt.timedelta(days=3)))
    for who, bal in ((laila, 150), (omar, 0), (tess, 9)):
        db("UPDATE wallets SET balance = :b WHERE user_id = :u", b=bal, u=who)
    plan = _plan(db, laila, marina, _at(last - dt.timedelta(days=60)))
    _due(db, plan, 1, last - dt.timedelta(days=10))  # still not paid
    _due(db, plan, 2, last - dt.timedelta(days=5), "paid", end + dt.timedelta(days=1))
    _due(db, plan, 3, last - dt.timedelta(days=20), "paid", _at(last - dt.timedelta(days=15)))
    _due(db, plan, 4, last + dt.timedelta(days=5))  # not due yet at L
    _due(db, _plan(db, tess, creek, _at(last - dt.timedelta(days=60))), 1, last - dt.timedelta(1))
    return {"last": last, "laila": laila, "omar": omar, "marina": marina}


def _by_email(page: dict) -> dict:
    i = page["header"].index("Member email")
    return {r[i]: r for r in page["rows"]}


@pytest.mark.asyncio
async def test_a_month_is_rebuilt_then_kept_and_read_from_its_snapshot(client, db, monkeypatch):
    admin, _ = await staff(client, db, "admin@cc.com", admin=True)
    s = await _seed(client, db)
    last = s["last"]
    month = last.isoformat()[:7]

    async def get(kind, **extra):
        r = await client.get(
            f"{CC}/history", params={"kind": kind, "as_of": month, **extra}, headers=admin
        )
        assert r.status_code == 200, r.text
        return r.json()

    # before any snapshot: rebuilt from the ledgers
    h = await get("holdings")
    assert h["source"] == "ledger" and h["as_of"] == last.isoformat()
    rows = _by_email(h)
    assert set(rows) == {"laila@inv.com", "omar@inv.com"}  # Tess (test) left out
    assert rows["laila@inv.com"][3:] == ["Marina Heights", 7, "90.00", "630.00"]
    assert rows["omar@inv.com"][3:] == ["Creek Tower", 4, "100.00", "400.00"]
    assert h["totals"] == {"members": 2, "units": 11, "value": "1030.00"}
    w = await get("wallets")
    assert w["source"] == "ledger"
    assert {e: r[-1] for e, r in _by_email(w).items()} == {
        "laila@inv.com": "200.00",
        "omar@inv.com": "30.00",
    }
    a = await get("arrears")
    assert a["source"] is None and a["total"] is None and a["rows"] == []  # not 0
    refused = await client.get(
        f"{CC}/history/export.csv", params={"kind": "arrears", "as_of": month}, headers=admin
    )
    assert refused.status_code == 422 and refused.json()["error"]["code"] == "CC_NOT_AVAILABLE"
    with_test = await get("holdings", include_test="true")
    assert "tess@inv.com" in _by_email(with_test)

    # the cron keeps the month, once
    monkeypatch.setattr(get_settings(), "cron_secret", "cron-test-secret")
    for _ in range(2):
        cron = await client.post(f"{CC}/exports/run", headers={"X-Cron-Secret": "cron-test-secret"})
        assert cron.status_code == 200, cron.text
    kept = db("SELECT as_of, holdings, balances, arrears FROM snapshot_runs")
    assert len(kept) == 1 and kept[0][0] == last
    assert kept[0][3] == 3  # Laila's two and Tess's one (test data is left out when read)

    # a movement booked later but dated inside the month does not change a kept month
    _units(db, s["laila"], s["marina"], 1, _at(last - dt.timedelta(days=1)))
    h = await get("holdings")
    assert h["source"] == "snapshot" and h["taken_at"]
    assert _by_email(h)["laila@inv.com"][4] == 7
    a = await get("arrears")
    assert a["source"] == "snapshot"
    late = {r[5]: r for r in a["rows"]}  # by installment number
    assert set(late) == {1, 2}
    assert late[1][-1] == 10 and late[2][-1] == 5  # days late at the month end
    assert a["totals"] == {"members": 1, "installments": 2, "amount": "208.00"}
    assert a["months"][0]["as_of"] == last.isoformat() and a["first_snapshot"] == last.isoformat()

    # the month before the first snapshot: holdings rebuilt, arrears not available
    before = (last.replace(day=1) - dt.timedelta(days=1)).isoformat()[:7]
    old = await client.get(
        f"{CC}/history", params={"kind": "arrears", "as_of": before}, headers=admin
    )
    assert old.json()["source"] is None
    old = await client.get(
        f"{CC}/history", params={"kind": "holdings", "as_of": before}, headers=admin
    )
    assert old.json()["source"] == "ledger"

    # R-29: the file says where it was read from, and has every row
    f = await client.get(
        f"{CC}/history/export.csv", params={"kind": "arrears", "as_of": month}, headers=admin
    )
    assert f.status_code == 200, f.text
    lines = list(csv.reader(io.StringIO(f.content.decode("utf-8-sig"))))
    assert any("source: the month-end snapshot taken" in " ".join(x) for x in lines)
    head = lines.index(list(history.HEADER["arrears"]))
    assert len(lines[head + 1 :]) == 2


@pytest.mark.asyncio
async def test_each_list_needs_its_area_and_names_are_masked(client, db):
    await _seed(client, db)
    db(
        "INSERT INTO staff_roles (key, name, name_ar, sort, sees_personal, sees_bank,"
        " sees_documents, locked) VALUES ('reader', 'Reader', 'قارئ', 90, false, false,"
        " false, false)"
    )
    db(
        "INSERT INTO staff_role_areas (role_key, area, access, can_export)"
        " VALUES ('reader', 'after_sales', 'view', false)"
    )
    reader, _ = await staff(client, db, "reader@cc.com", roles=("reader",))
    fin, _ = await staff(client, db, "fin@cc.com", roles=("finance",))
    sales, _ = await staff(client, db, "sales@cc.com", roles=("after_sales",))

    async def status(who, path, **params):
        return (await client.get(f"{CC}{path}", params=params, headers=who)).status_code

    page = (await client.get(f"{CC}/history", params={"kind": "holdings"}, headers=reader)).json()
    assert page["rows"] and all("laila" not in str(r) for r in page["rows"])  # masked
    assert all(r[0] for r in page["rows"])  # the account id stays
    assert await status(reader, "/history", kind="wallets") == 403
    assert await status(reader, "/history/export.csv", kind="holdings") == 403  # no download
    assert await status(fin, "/history", kind="wallets") == 200
    assert await status(fin, "/history", kind="holdings") == 403
    assert await status(fin, "/history/export.csv", kind="wallets") == 200
    assert await status(sales, "/history/export.csv", kind="holdings") == 200
    assert await status(sales, "/history", kind="nothing") == 422
    assert await status(sales, "/history", kind="holdings", as_of="2999-01") == 422
    assert await status(sales, "/history", kind="holdings", as_of="soon") == 422
