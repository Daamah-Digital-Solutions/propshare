"""P7: the acceptance criteria (03-plan section 8) that no earlier test proves whole, each walked
end to end as the client will walk it: AC-09, AC-15, AC-17 here (statements tie to the
balance), the rest below. The criteria already proven are listed in 07-verification with the
tests that prove them."""

from __future__ import annotations

import datetime as dt
import io

import pytest
from openpyxl import load_workbook

from app.tests.cc_helpers import staff
from app.tests.test_cc_reports_db import _folder  # noqa: F401  (the export folder)
from app.tests.test_cc_wallets_db import _entry
from app.tests.test_cc_wallets_db import _seed as _seed_wallets

CC = "/api/v1/cc"
TODAY = dt.datetime.now(dt.UTC).date()


def _day(n: int) -> str:
    return (TODAY - dt.timedelta(days=n)).isoformat()


async def _sign_in(client, email: str) -> dict:
    r = await client.post("/api/v1/auth/login", json={"email": email, "password": "Passw0rd!23"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _cells(content: bytes) -> list[list[object]]:
    """Every row of the first sheet, the moment it was issued left out."""
    ws = load_workbook(io.BytesIO(content)).active
    return [
        [c.value for c in row]
        for row in ws.iter_rows()
        if not (row[0].value and "Issued" in str(row[0].value))
    ]


@pytest.mark.asyncio
async def test_ac09_the_staff_statement_is_the_one_the_investor_downloads(client, db):
    import decimal

    fin, _ = await staff(client, db, "fin@x.com", roles=("finance",))
    db(
        "UPDATE staff_role_areas SET can_export = true"
        " WHERE role_key = 'finance' AND access <> 'none'"
    )
    ids = await _seed_wallets(client, db)
    laila = await _sign_in(client, "laila@inv.com")
    for start, end in ((_day(60), _day(0)), (_day(20), _day(1)), (_day(4), _day(0))):
        period = {"start": start, "end": end, "format": "xlsx"}
        own = await client.get("/api/v1/wallet/statement", headers=laila, params=period)
        assert own.status_code == 200, own.text
        cc = await client.get(
            f"{CC}/investors/{ids['laila']}/statements/wallet", headers=fin, params=period
        )
        assert cc.status_code == 200, cc.text
        mine, theirs = _cells(own.content), _cells(cc.content)
        assert mine == theirs, (start, end)
        assert len(mine) > 8  # a real statement: its head, its header and its entries
        # and the Control Center's own statement of the wallet (S-40) says the same
        s = (
            await client.get(
                f"{CC}/wallets/{ids['laila']}", headers=fin, params={"start": start, "end": end}
            )
        ).json()
        head = {row[0]: row[1] for row in mine if row and isinstance(row[0], str)}
        for label, key in (("Opening balance", "opening"), ("Closing balance", "closing")):
            assert decimal.Decimal(str(head[label])) == decimal.Decimal(s[key]), (label, start)


@pytest.mark.asyncio
async def test_ac17_any_wallet_any_period_opens_moves_and_closes(client, db):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    ids = await _seed_wallets(client, db)
    balances = {
        str(u): b for u, b in db("SELECT user_id, balance FROM wallets WHERE user_id IS NOT NULL")
    }
    for who in ("laila", "omar", "sara"):
        uid = str(ids[who])
        previous_close = None
        # periods end to end, then the whole life of the wallet
        for start, end in ((_day(60), _day(30)), (_day(29), _day(6)), (_day(5), _day(0))):
            s = (
                await client.get(
                    f"{CC}/wallets/{uid}", headers=admin, params={"start": start, "end": end}
                )
            ).json()
            moved = sum(float(e["amount"]) for e in s["entries"])
            assert round(float(s["opening"]) + moved, 2) == float(s["closing"]), (who, start)
            if previous_close is not None:
                assert s["opening"] == previous_close, (who, start)  # one period opens on the last
            previous_close = s["closing"]
            # every entry names its source, or is counted as one that does not
            unknown = [e for e in s["entries"] if not e["source_type"]]
            assert s["unknown_entries"] == len(unknown), (who, start)
        # the last close is the wallet: tied, or the difference shown
        assert float(previous_close) + float(s["difference"]) == float(balances[uid]), who
        assert s["ties_to_wallet"] is (s["difference"] == "0.00"), who
    # an entry with no source is on the data quality list (S-51)
    q = (await client.get(f"{CC}/quality", headers=admin)).json()
    q09 = next(c for c in q["checks"] if c["field"] == "transactions.source_type")
    assert q09["count"] >= 1


@pytest.mark.asyncio
async def test_ac15_a_providers_statement_closes_on_their_balance(client, db):
    import decimal

    from app.tests import test_liquidity_db as lq

    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    t_seller = await lq._verified_user(client, db, "seller@l.com")
    t_lp = await lq._lp_user(client, db, "lina@lp.com")
    seller, lina = lq._uid(db, "seller@l.com"), lq._uid(db, "lina@lp.com")
    pid = lq._seed_property(db, unit_price=100)
    lq._grant_units(db, seller, pid, 50)
    lq._fund_wallet(db, lina, 5000)
    db("UPDATE transactions SET created_at = now() - interval '30 days' WHERE user_id = :u", u=lina)
    # two requests filled by the provider: money out of her wallet, units in
    for units in (10, 5):
        req = (await lq._create_request(client, t_seller, pid, units)).json()["request_id"]
        r = await lq._fund(client, t_lp, req, units)
        assert r.status_code == 200, r.text
    file = (await client.get(f"{CC}/providers/{lina}", headers=admin)).json()
    available = file["liquidity"]["available"]
    for start in (_day(60), _day(10), _day(0)):
        s = (
            await client.get(
                f"{CC}/wallets/{lina}", headers=admin, params={"start": start, "end": _day(0)}
            )
        ).json()
        moved = sum(decimal.Decimal(e["amount"]) for e in s["entries"])
        assert decimal.Decimal(s["opening"]) + moved == decimal.Decimal(s["closing"]), start
        assert s["closing"] == available and s["ties_to_wallet"] is True, start
    whole = (
        await client.get(f"{CC}/wallets/{lina}", headers=admin, params={"start": _day(10)})
    ).json()
    assert whole["opening"] == "5000.00"
    # what she paid for the units, and her share of the liquidity fees
    assert [e["type"] for e in whole["entries"]].count("investment") == 2
    assert {e["type"] for e in whole["entries"]} <= {"investment", "lp_fee_share"}
    ledger = db("SELECT sum(amount) FROM transactions WHERE user_id = :u", u=lina)[0][0]
    assert f"{ledger:.2f}" == available


async def _broker_and_client(client, db) -> tuple[object, object, object]:
    """Sara the broker, Laila her client through her code, and a listing."""
    from app.tests.test_cc_brokers_db import _register as _reg

    sara = await _reg(client, db, "sara@broker.com", "Sara Broker")
    db("INSERT INTO user_roles (user_id, role) VALUES (:u, 'broker')", u=sara)
    code = db(
        "INSERT INTO broker_codes (broker_id, code) VALUES (:b, 'SARA2026') RETURNING id", b=sara
    )[0][0]
    laila = await _reg(client, db, "laila@inv.com", "Laila Hassan")
    db(
        "INSERT INTO broker_referrals (broker_id, client_id, code_id) VALUES (:b, :c, :k)",
        b=sara,
        c=laila,
        k=code,
    )
    prop = db(
        "INSERT INTO properties (title, location, property_type, total_value, unit_price, slug,"
        " status, total_units, available_units) VALUES ('Marina Heights', 'Dubai',"
        " 'residential', 10000, 100, 'marina', 'active', 100, 80) RETURNING id"
    )[0][0]
    return sara, laila, prop


async def _earn(db, sara, laila, prop, amount: int) -> object:
    """A purchase of Laila's and the commission it earns Sara, as the platform writes it."""
    import decimal

    from app.core.db import session_scope
    from app.services import broker_service, wallet_service

    inv = db(
        "INSERT INTO investments (user_id, property_id, units, amount, status, confirmed_at)"
        " VALUES (:u, :p, :n, :a, 'confirmed', now()) RETURNING id",
        u=laila,
        p=prop,
        n=amount // 100,
        a=amount,
    )[0][0]
    async with session_scope() as s:
        await wallet_service.lock_wallets(s, [sara])
        c = await broker_service.accrue_commission(
            s,
            client_id=laila,
            revenue_event_type="investment",
            revenue_event_id=inv,
            revenue_amount=decimal.Decimal(amount),
            property_id=prop,
        )
        assert c is not None
    return inv


@pytest.mark.asyncio
async def test_ac03_ac13_a_brokers_client_dealing_and_commission_to_the_wallet(client, db):
    import decimal

    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    sara, laila, prop = await _broker_and_client(client, db)
    inv1 = await _earn(db, sara, laila, prop, 1000)
    inv2 = await _earn(db, sara, laila, prop, 500)
    # the broker's file -> the referral -> the dealing
    f = (await client.get(f"{CC}/brokers/{sara}", headers=admin)).json()
    assert (f["investors"], f["commission_count"]) == (1, 2)
    r = (await client.get(f"{CC}/brokers/{sara}/referrals", headers=admin)).json()
    (ref,) = r["investors"]
    assert (ref["client"]["name"], ref["state"], ref["operations"]) == ("Laila Hassan", "dealt", 2)
    # -> each commission: earned on the dealing, paid, with the wallet entry that paid it
    # (owner 2026-12-09: a commission is credited when earned, so it is approved automatically
    # and written paid at that moment; there is no second staff approval)
    c = (await client.get(f"{CC}/brokers/{sara}/commissions", headers=admin)).json()
    assert {x["event_id"] for x in c["rows"]} == {str(inv1), str(inv2)}
    for x in c["rows"]:
        assert x["state"] == "paid" and x["approved_at"] and x["paid_at"], x
        entry = db(
            "SELECT user_id, type::text, amount, source_type FROM transactions WHERE id = :t",
            t=x["wallet_entry"],
        )[0]
        assert (entry[0], entry[1], entry[3]) == (sara, "referral_commission", "broker_commission")
        assert f"{entry[2]:.2f}" == x["amount"]
    # AC-13: the commissions paid in a period are the referral_commission entries of it
    lst = (await client.get(f"{CC}/brokers", headers=admin)).json()
    entries = db(
        "SELECT coalesce(sum(amount), 0) FROM transactions WHERE type = 'referral_commission'"
    )[0][0]
    rate = decimal.Decimal(c["rows"][0]["rate"])
    assert lst["commissions"]["paid"] == f"{entries:.2f}" == f"{1500 * rate / 100:.2f}"
    old = {"start": "2020-01-01", "end": "2020-12-31"}
    lst = (await client.get(f"{CC}/brokers", headers=admin, params=old)).json()
    assert lst["commissions"]["paid"] == "0.00"


@pytest.mark.asyncio
async def test_ac02_from_the_property_to_each_buyer_and_the_money_of_each_purchase(client, db):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    sara, laila, prop = await _broker_and_client(client, db)
    from app.tests.test_cc_brokers_db import _register as _reg

    omar = await _reg(client, db, "omar@inv.com", "Omar Said")
    # Laila pays from her wallet: the purchase and its wallet entry, which names it
    by_wallet = db(
        "INSERT INTO investments (user_id, property_id, units, amount, status, confirmed_at,"
        " confirmed_via) VALUES (:u, :p, 3, 300, 'confirmed', now(), 'wallet') RETURNING id",
        u=laila,
        p=prop,
    )[0][0]
    db(
        "INSERT INTO transactions (user_id, type, amount, status, reference_id, source_type,"
        " source_id) VALUES (:u, 'investment', -300, 'completed', :p, 'investment', :i)",
        u=laila,
        p=prop,
        i=by_wallet,
    )
    # Omar pays by card: no wallet movement (owner, L-06), the payment carries the money
    by_card = db(
        "INSERT INTO investments (user_id, property_id, units, amount, status, confirmed_at,"
        " confirmed_via, payment_method, payment_reference) VALUES (:u, :p, 2, 200,"
        " 'confirmed', now(), 'stripe', 'visa', 'pi_TEST123') RETURNING id",
        u=omar,
        p=prop,
    )[0][0]
    db(
        "INSERT INTO payments (user_id, provider, amount, currency, status, purpose,"
        " related_investment_id, provider_payment_id) VALUES (:u, 'stripe', 200, 'USD',"
        " 'succeeded',"
        " 'investment', :i, 'pi_TEST123')",
        u=omar,
        i=by_card,
    )
    # and Laila's plan: its down payment paid from her wallet
    plan = db(
        "INSERT INTO installment_plans (investor_id, property_id, units_total, unit_price,"
        " down_payment_pct, duration_months, fee_rate, management_fee_rate, status)"
        " VALUES (:u, :p, 4, 100, 25, 3, 4, 1, 'active') RETURNING id",
        u=laila,
        p=prop,
    )[0][0]
    pay = db(
        "INSERT INTO installment_payments (plan_id, seq, kind, due_date, base_amount,"
        " fee_amount, total_amount, vest_units, status, paid_at) VALUES (:p, 0, 'downpayment',"
        " current_date, 100, 4, 104, 1, 'paid', now()) RETURNING id",
        p=plan,
    )[0][0]
    db(
        "INSERT INTO transactions (user_id, type, amount, status, reference_id, source_type,"
        " source_id) VALUES (:u, 'investment', -104, 'completed', :p, 'installment_payment',"
        " :s)",
        u=laila,
        p=plan,
        s=pay,
    )
    # the property's file -> its buyers
    buyers = (await client.get(f"{CC}/properties/{prop}/buyers", headers=admin)).json()
    rows = {(x["kind"], x["id"]): x for x in buyers["rows"]}
    assert set(rows) >= {
        ("purchase", str(by_wallet)),
        ("purchase", str(by_card)),
        ("plan", str(plan)),
    }
    for key, who in (
        (("purchase", str(by_wallet)), laila),
        (("purchase", str(by_card)), omar),
        (("plan", str(plan)), laila),
    ):
        assert rows[key]["buyer"]["id"] == str(who), key
    # -> the buyer's file -> the purchase and the money that paid it
    for who, inv, channel in ((laila, by_wallet, "wallet"), (omar, by_card, "stripe")):
        mine = (await client.get(f"{CC}/investors/{who}/investments", headers=admin)).json()
        (p,) = [x for x in mine["purchases"] if x["id"] == str(inv)]
        assert p["channel"] == channel and p["went_through"] is True
        wallet = (await client.get(f"{CC}/investors/{who}/wallet", headers=admin)).json()
        named = [e for e in wallet["entries"] if e["source_id"] == str(inv)]
        if channel == "wallet":
            assert [(e["source_type"], e["amount"]) for e in named] == [("investment", "-300.00")]
        else:
            assert named == [] and p["reference"] == "pi_TEST123"
    # -> the installment and its wallet entry
    wallet = (await client.get(f"{CC}/investors/{laila}/wallet", headers=admin)).json()
    (e,) = [e for e in wallet["entries"] if e["source_id"] == str(pay)]
    assert (e["source_type"], e["amount"]) == ("installment_payment", "-104.00")
    plans = (await client.get(f"{CC}/investors/{laila}/installments", headers=admin)).json()
    (shown,) = [x for x in plans["plans"] if x["id"] == str(plan)]
    assert str(pay) in {x["id"] for x in shown["schedule"]}


@pytest.mark.asyncio
@pytest.mark.usefixtures("_folder")
async def test_ac01_finance_counts_opens_and_downloads_ten_rows_of_two_columns(client, db):
    from app.tests.test_cc_brokers_db import _register as _reg
    from app.tests.test_cc_reports_db import _job

    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    fin, _ = await staff(client, db, "fin@x.com", roles=("finance",))
    emails = [f"inv{n:02d}@x.com" for n in range(12)]
    for n, e in enumerate(emails):
        await _reg(client, db, e, f"Investor {n:02d}")
    await _broker_and_client(client, db)
    # as the roles were seeded, finance reads the investors but not the properties, and does
    # not download the investors list: the client's test needs both, which the platform admin
    # gives the role on the roles page (S-54), with no change to the code
    assert (await client.get(f"{CC}/properties/counts", headers=fin)).status_code == 403
    r = await client.patch(
        f"{CC}/staff/roles/finance",
        headers=admin,
        json={
            "areas": {
                "parties": {"access": "view", "export": True},
                "properties": {"access": "view", "export": True},
                "after_sales": {"access": "view", "export": False},
            }
        },
    )
    assert r.status_code == 200, r.text
    # how many investors -> the list behind the number -> one investor's file
    counts = (await client.get(f"{CC}/investors/counts", headers=fin)).json()["counts"]
    registered = next(c for c in counts if c["segment"] == "registered")
    lst = (
        await client.get(
            f"{CC}/investors", headers=fin, params={"segment": "registered", "limit": 200}
        )
    ).json()
    assert registered["value"] == lst["total"] == len(lst["rows"]) == 14  # 12 + Laila + Sara
    one = lst["rows"][0]
    file = await client.get(f"{CC}/investors/{one['id']}", headers=fin)
    assert file.status_code == 200, file.text
    # then the properties, the brokers and the liquidity providers, each count its list
    p = (await client.get(f"{CC}/properties/counts", headers=fin)).json()["counts"]
    every = next(c for c in p if c["segment"] == "all")
    plist = (await client.get(f"{CC}/properties", headers=fin, params={"segment": "all"})).json()
    assert every["value"] == plist["total"] == 1
    b = (await client.get(f"{CC}/brokers", headers=fin)).json()
    assert b["total"] == len(b["rows"]) == 1
    lp = (await client.get(f"{CC}/providers", headers=fin)).json()
    assert lp["total"] == len(lp["rows"])
    # ten chosen rows, two columns, with the whole head of the file
    job, f = await _job(
        client,
        fin,
        address=f"{CC}/investors/export.csv?segment=registered",
        file_format="xlsx",
        columns=["Name", "Email"],
        pick_column="Email",
        pick_values=emails[:10],
    )
    assert job["status"] == "done", job
    ws = load_workbook(io.BytesIO(f.content)).active
    cells = [[c for c in row if c is not None] for row in ws.iter_rows(values_only=True)]
    heads = [row[0] for row in cells[:6]]
    assert heads == [
        "Capimax PropShare",
        "Filters",
        "Extracted (UTC)",
        "Extracted by",
        "Rows",
        "Currency",
    ]
    assert cells[3][1] == "fin@x.com" and cells[4][1] == 10
    assert cells[7] == ["Name", "Email"]
    assert sorted(row[1] for row in cells[8:]) == emails[:10]
    # the download is in the audit log, by whom
    logged = db(
        "SELECT count(*) FROM audit_log a JOIN users u ON u.id = a.actor_id"
        " WHERE a.action = 'cc.export' AND u.email = 'fin@x.com'"
    )[0][0]
    assert logged == 1


def _rows(content: bytes, first: str) -> tuple[list[str], list[list[str]]]:
    """A downloaded CSV: its header (the line starting with ``first``) and the rows under it."""
    import csv

    lines = list(csv.reader(io.StringIO(content.decode("utf-8-sig"))))
    at = next(i for i, x in enumerate(lines) if x and x[0] == first)
    return lines[at], lines[at + 1 :]


@pytest.mark.asyncio
async def test_ac06_a_report_is_the_sql_on_its_source_and_a_refusal_is_logged(client, db):
    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    support, support_id = await staff(client, db, "help@x.com", roles=("customer_service",))
    await _seed_wallets(client, db)
    # the investors list (R-01): the registered investors, as plain SQL counts them
    r = await client.get(
        f"{CC}/investors/export.csv", headers=admin, params={"segment": "registered"}
    )
    assert r.status_code == 200, r.text
    header, rows = _rows(r.content, "Account id")
    want = {
        str(u)
        for (u,) in db(
            "SELECT DISTINCT u.id FROM users u JOIN user_roles r ON r.user_id = u.id"
            " WHERE r.role = 'investor' AND u.closed_at IS NULL AND NOT u.is_test"
            " AND NOT EXISTS (SELECT 1 FROM staff_members s WHERE s.user_id = u.id)"
            " AND NOT EXISTS (SELECT 1 FROM user_roles a WHERE a.user_id = u.id"
            " AND a.role = 'admin')"
        )
    }
    assert {x[header.index("Account id")] for x in rows} == want
    # the wallets list: each wallet's balance and their sum, as the wallets table holds them
    r = await client.get(f"{CC}/wallets/export.csv", headers=admin)
    header, rows = _rows(r.content, "Account id")
    got = {x[0]: x[header.index("Available")] for x in rows}
    want = {
        str(u): f"{b:.2f}"
        for u, b in db(
            "SELECT w.user_id, w.balance FROM wallets w JOIN users u ON u.id = w.user_id"
            " WHERE NOT u.is_test"
        )
    }
    assert got == want
    # a role without the download right: refused, and the refusal is in the log
    r = await client.get(f"{CC}/wallets/export.csv", headers=support)
    assert r.status_code == 403
    refused = db(
        "SELECT count(*) FROM audit_log WHERE action = 'cc.export_refused' AND actor_id = :u",
        u=support_id,
    )[0][0]
    assert refused == 1


@pytest.mark.asyncio
async def test_ac04_ac14_a_trade_and_a_provider_fill_to_their_entries_and_ledger(client, db):
    """Made through the platform's own market routes, then followed in the Control Center."""
    import decimal

    from app.tests import test_liquidity_db as lq
    from app.tests import test_secondary_db as sec

    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    t_seller = await sec._verified_user(client, db, "seller@s.com")
    t_buyer = await sec._verified_user(client, db, "buyer@s.com")
    t_lp = await lq._lp_user(client, db, "lina@lp.com")
    seller, buyer, lina = (sec._uid(db, e) for e in ("seller@s.com", "buyer@s.com", "lina@lp.com"))
    pid = sec._seed_property(db, unit_price=100)
    sec._grant_units(db, seller, pid, 50)
    sec._fund_wallet(db, buyer, 100000)
    sec._fund_wallet(db, lina, 100000)

    # a secondary trade: 10 of 30 offered units at 105, the offer made 7.5 hours before
    offer = (await sec._list(client, t_seller, pid, 30, 105)).json()["listing_id"]
    db(
        "UPDATE secondary_listings SET created_at = now() - interval '7 hours 30 minutes'"
        " WHERE id = :i",
        i=offer,
    )
    bought = await sec._buy(client, t_buyer, offer, 10)
    assert bought.status_code == 200, bought.text
    trade_id = bought.json()["trade_id"]
    t = (await client.get(f"{CC}/secondary/trades/{trade_id}", headers=admin)).json()
    # each side's entries, with their amounts
    by = {(e["who"]["id"], e["type"]): e["amount"] for e in t["wallet_entries"]}
    assert t["value"] == "1050.00"
    want = {
        (str(seller), "secondary_sale"): "1050.00",
        (str(buyer), "investment"): "-1050.00",
        (str(buyer), "fee"): f"-{t['buyer_fee']}",
    }
    if decimal.Decimal(t["seller_fee"]):
        want[(str(seller), "fee")] = f"-{t['seller_fee']}"
    assert by == want
    paid = -sum(decimal.Decimal(v) for (who, _), v in by.items() if who == str(buyer))
    assert f"{paid:.2f}" == t["total_charged"]
    moves = {(m["who"]["id"], m["reason"]): m["units"] for m in t["unit_movements"]}
    assert moves == {(str(seller), "secondary_sale"): -10, (str(buyer), "secondary_purchase"): 10}
    assert (t["offer"]["units"], t["offer"]["remaining"], t["offer"]["state"]) == (30, 20, "active")
    # AC-14: the time to trade, exact; what the seller still holds is the ledger
    assert decimal.Decimal(t["hours_to_trade"]) - decimal.Decimal("7.50") < decimal.Decimal("0.02")
    assert t["seller_holds_now"] == sec._holding(db, seller, pid) == 40
    held = (await client.get(f"{CC}/investors/{seller}/holdings", headers=admin)).json()
    (pos,) = [p for p in held["positions"] if p["property_id"] == str(pid)]
    assert pos["units"] == 40
    exits = (await client.get(f"{CC}/investors/{seller}/exits", headers=admin)).json()
    (lst,) = [x for x in exits["listings"] if x["id"] == str(offer)]
    assert (lst["units"], lst["sold"]) == (30, 10)

    # a liquidity request for 6 units, funded in two parts by the provider
    req = (await lq._create_request(client, t_seller, pid, 6)).json()["request_id"]
    for units in (4, 2):
        r = await lq._fund(client, t_lp, req, units)
        assert r.status_code == 200, r.text
    f = (await client.get(f"{CC}/liquidity/requests/{req}", headers=admin)).json()
    assert (f["units"], f["state"], f["seller"]["id"]) == (6, "filled", str(seller))
    assert [x["units"] for x in f["fills"]] == [4, 2]
    for fill in f["fills"]:
        assert fill["provider"]["id"] == str(lina)
        kinds = {(e["who"]["id"], e["type"]) for e in fill["wallet_entries"]}
        assert (str(lina), "investment") in kinds and (str(seller), "secondary_sale") in kinds
        units = {(m["who"]["id"], m["units"]) for m in fill["unit_movements"]}
        assert units == {(str(seller), -fill["units"]), (str(lina), fill["units"])}
        # what the provider paid for the units (her share of the fee is credited apart)
        paid = -sum(
            decimal.Decimal(e["amount"])
            for e in fill["wallet_entries"]
            if e["who"]["id"] == str(lina) and e["type"] == "investment"
        )
        assert f"{paid:.2f}" == fill["paid"]
    # the seller's entries sum to what the request says they net
    net = sum(
        decimal.Decimal(e["amount"])
        for fill in f["fills"]
        for e in fill["wallet_entries"]
        if e["who"]["id"] == str(seller)
    )
    assert f"{net:.2f}" == f["seller_net"]
    assert sec._holding(db, seller, pid) == 34 and sec._holding(db, lina, pid) == 6
    assert (await client.get(f"{CC}/liquidity/requests/nope", headers=admin)).status_code == 404


IBAN = "AE070331234567890123456"
TABS = (
    "investments",
    "holdings",
    "installments",
    "returns",
    "certificates",
    "exits",
    "wallet",
    "transfers",
    "payouts",
    "support",
    "audit",
)


@pytest.mark.asyncio
async def test_ac08_search_reaches_the_record_and_support_never_sees_a_whole_iban(client, db):
    from app.tests.test_cc_investor_statements_db import _seed as _seed_payouts

    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    cs, _ = await staff(client, db, "cs@x.com", roles=("customer_service",))
    ids = await _seed_payouts(client, db)
    uid = str(ids["uid"])
    wd = db("SELECT id FROM withdrawals WHERE reference = 'WD-0002'")[0][0]
    # the search box reaches the record: a withdrawal by its number, an account by its name
    found = (await client.get(f"{CC}/search", headers=admin, params={"q": "WD-0002"})).json()
    group = next(g for g in found["groups"] if g["type"] == "withdrawal")
    assert group["items"][0]["id"] == str(wd)
    found = (await client.get(f"{CC}/search", headers=cs, params={"q": "Laila"})).json()
    group = next(g for g in found["groups"] if g["type"] == "account")
    assert group["items"][0]["id"] == uid
    # customer service: nothing it opens or finds carries the whole IBAN
    # the search box never matches an account number, for any role, so it cannot be used to
    # find whose an IBAN is
    for who in (cs, admin):
        by_iban = await client.get(f"{CC}/search", headers=who, params={"q": IBAN[:12]})
        assert by_iban.json()["groups"] == [] and IBAN not in by_iban.text
    seen = [await client.get(f"{CC}/investors/{uid}", headers=cs)]
    for tab in TABS:
        seen.append(await client.get(f"{CC}/investors/{uid}/{tab}", headers=cs))
    seen.append(await client.get(f"{CC}/investors/{uid}/withdrawals.csv", headers=cs))
    for kind in ("wallet", "withdrawals"):
        seen.append(
            await client.get(
                f"{CC}/investors/{uid}/statements/{kind}",
                headers=cs,
                params={"format": "xlsx", "start": _day(500), "end": _day(0)},
            )
        )
    opened = [r for r in seen if r.status_code == 200]
    assert len(opened) >= 8  # the file and most tabs open for support
    for r in seen:
        assert r.status_code in (200, 403), (r.request.url, r.status_code)
        assert IBAN.encode() not in r.content, r.request.url
        assert IBAN[4:].encode() not in r.content, r.request.url
    # payouts are a finance tab: customer service does not open them at all
    assert (await client.get(f"{CC}/investors/{uid}/payouts", headers=cs)).status_code == 403
    # the admin, who sees bank data, gets it whole: the check above is the mask, not a gap
    assert IBAN in str((await client.get(f"{CC}/investors/{uid}/payouts", headers=admin)).json())


@pytest.mark.asyncio
async def test_ac19_an_overdue_installment_opens_a_case_assigned_then_closed(client, db, asession):
    from app.services import ops_case_service
    from app.tests.test_cc_brokers_db import _register as _reg

    admin, admin_id = await staff(client, db, "admin@x.com", admin=True)
    cs, cs_id = await staff(client, db, "cs@x.com", roles=("customer_service",))
    fin, fin_id = await staff(client, db, "fin@x.com", roles=("finance",))
    boss, boss_id = await staff(client, db, "boss@x.com", roles=("executive",))
    laila = await _reg(client, db, "laila@inv.com", "Laila Hassan")
    prop = db(
        "INSERT INTO properties (title, location, property_type, total_value, unit_price, slug,"
        " status, total_units, available_units) VALUES ('Creek Tower', 'Dubai', 'residential',"
        " 10000, 100, 'creek', 'active', 100, 90) RETURNING id"
    )[0][0]
    plan = db(
        "INSERT INTO installment_plans (investor_id, property_id, units_total, unit_price,"
        " down_payment_pct, duration_months, fee_rate, management_fee_rate) VALUES (:u, :p, 10,"
        " 100, 20, 12, 0, 0) RETURNING id",
        u=laila,
        p=prop,
    )[0][0]
    late = db(
        "INSERT INTO installment_payments (plan_id, seq, kind, due_date, base_amount,"
        " fee_amount, total_amount, vest_units, status) VALUES (:p, 1, 'installment',"
        " current_date - 10, 80, 0, 80, 1, 'scheduled') RETURNING id",
        p=plan,
    )[0][0]
    # the platform's sweep opens the case, on its record
    await ops_case_service.sweep(asession)
    await asession.commit()
    view = {"type": "installment"}
    r = (await client.get(f"{CC}/support/exceptions", headers=admin, params=view)).json()
    (case,) = r["rows"]
    assert case["open"] and case["assignee"] is None
    assert case["linked"] == {"type": "installment_payment", "id": str(late), "ref": None}
    # overdue installments on the after-sales screen name the same instalment
    over = (await client.get(f"{CC}/properties/{prop}/overdue", headers=admin)).json()
    assert str(late) in str(over)
    # customer service cannot give cases out; the platform admin gives it to customer service
    base = f"{CC}/support/exceptions/{case['id']}"
    assert (
        await client.post(f"{base}/assign", headers=cs, json={"assignee_id": str(cs_id)})
    ).status_code == 403
    offered = {p["id"] for p in r["handlers"]}
    assert r["can_assign"] and {str(cs_id), str(fin_id)} <= offered
    assert str(boss_id) not in offered  # the executive only looks
    # nobody but a staff member whose role acts on cases can hold one: an investor, the
    # executive, or a closed account
    for who in (laila, boss_id):
        no = await client.post(f"{base}/assign", headers=admin, json={"assignee_id": str(who)})
        assert no.status_code == 422, who
    gone, gone_id = await staff(client, db, "gone@x.com", roles=("customer_service",))
    db("UPDATE users SET closed_at = now() WHERE id = :u", u=gone_id)
    no = await client.post(f"{base}/assign", headers=admin, json={"assignee_id": str(gone_id)})
    assert no.status_code == 422
    # nor one without two-factor sign-in, who could not open the case
    _, bare_id = await staff(client, db, "bare@x.com", roles=("customer_service",), mfa=False)
    no = await client.post(f"{base}/assign", headers=admin, json={"assignee_id": str(bare_id)})
    assert no.status_code == 422
    # the executive cannot give cases out or handle them
    assert (
        await client.post(f"{base}/assign", headers=boss, json={"assignee_id": str(cs_id)})
    ).status_code == 403
    assert (
        await client.post(f"{base}/handle", headers=boss, json={"outcome": "fixed"})
    ).status_code == 403
    # finance gives it to customer service
    got = await client.post(f"{base}/assign", headers=fin, json={"assignee_id": str(cs_id)})
    assert got.status_code == 200, got.text
    assert got.json()["assignee"]["id"] == str(cs_id) and got.json()["state"] == "in_progress"
    mine = (await client.get(f"{CC}/support/exceptions", headers=cs, params=view)).json()
    assert mine["scope"] == "assigned to me" and not mine["can_assign"]
    assert [x["id"] for x in mine["rows"]] == [case["id"]] and mine["rows"][0]["can_handle"]
    # four hours later it is closed, with what was done and how it ended; closing without
    # both is refused
    db(
        "UPDATE support_tickets SET created_at = now() - interval '4 hours' WHERE id = :t",
        t=case["id"],
    )
    early = await client.post(f"{base}/handle", headers=cs, json={"close": True})
    assert early.status_code == 422
    bad = await client.post(f"{base}/handle", headers=cs, json={"outcome": "lost"})
    assert bad.status_code == 422
    done = await client.post(
        f"{base}/handle",
        headers=cs,
        json={
            "action_taken": "Called the investor; the instalment was paid by transfer.",
            "outcome": "fixed",
            "close": True,
        },
    )
    assert done.status_code == 200, done.text
    assert (done.json()["state"], done.json()["outcome"]) == ("resolved", "fixed")
    done = (await client.get(f"{CC}/support/exceptions", headers=admin, params=view)).json()
    (row,) = done["rows"]
    assert not row["open"] and row["state"] == "resolved"
    assert row["action_taken"].startswith("Called the investor") and row["outcome"] == "fixed"
    assert 3.9 <= row["hours"] <= 4.1
    tid = case["id"]
    # every step is in the audit log, by whom
    steps = db(
        "SELECT action, actor_id FROM audit_log WHERE entity_id = :t ORDER BY created_at",
        t=str(tid),
    )
    assert ("ticket.assigned", fin_id) in steps and ("ticket.handled", cs_id) in steps
    # opened -> being handled (on assignment) -> resolved (on closing)
    assert ("ticket.status_changed", fin_id) in steps
    assert ("ticket.status_changed", cs_id) in steps
    # a closed case is final: no new assignee, no new outcome
    for path, body in (("assign", {"assignee_id": str(fin_id)}), ("handle", {"outcome": "other"})):
        again = await client.post(f"{base}/{path}", headers=admin, json=body)
        assert again.status_code == 409, path
    # a case of someone else's: customer service may not touch it
    other = db(
        "INSERT INTO support_tickets (kind, subject, status, context) VALUES ('ops_case',"
        " 'Other case', 'open', CAST('{\"case_key\": \"other:1\"}' AS jsonb)) RETURNING id"
    )[0][0]
    no = await client.post(
        f"{CC}/support/exceptions/{other}/handle", headers=cs, json={"outcome": "fixed"}
    )
    assert no.status_code == 403
    assert (
        await client.post(f"{CC}/support/exceptions/nope/assign", headers=admin, json={})
    ).status_code == 404
    # and the sweep does not open it again
    await ops_case_service.sweep(asession)
    await asession.commit()
    again = (await client.get(f"{CC}/support/exceptions", headers=admin, params=view)).json()
    assert again["total"] == 1


@pytest.mark.asyncio
async def test_ac12_developer_project_listing_and_sales_tell_one_story(client, db):
    import decimal

    from app.tests.test_cc_listers_db import _seed as _seed_listers

    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    ids = await _seed_listers(client, db)
    dev = (await client.get(f"{CC}/developers/{ids['dev']}", headers=admin)).json()
    proj = (await client.get(f"{CC}/projects/{ids['proj']}", headers=admin)).json()
    r = await client.get(
        f"{CC}/listers/sales/export.csv", headers=admin, params={"developer": str(ids["dev"])}
    )
    header, rows = _rows(r.content, "Developer")
    col = {name: i for i, name in enumerate(header)}
    sheet = {x[col["Listing"]]: x for x in rows}
    # the developer's projects and listings are the statement's listings
    listed = {x["title"] for p in dev["projects"] for x in p["listings"]}
    listed |= {x["title"] for x in dev["without_project"]}
    listed -= {"Sample Tower"}  # a test listing: in the file, marked, and out of the sales
    assert listed == set(sheet)
    # the project's listings are the statement's lines of that project
    assert {x["title"] for x in proj["listings"]} == {
        t for t, x in sheet.items() if x[col["Project"]] == proj["name"]
    }
    assert proj["developer"]["id"] == str(ids["dev"])
    assert proj["units_sold"] == sum(
        int(x[col["Units sold in the period"]]) for x in rows if x[col["Project"]] == proj["name"]
    )
    # each listing's own file says what its line says
    for title, x in sheet.items():
        pid = db("SELECT id FROM properties WHERE title = :t", t=title)[0][0]
        o = (await client.get(f"{CC}/properties/{pid}", headers=admin)).json()
        assert o["dealings"]["units_sold"] == int(x[col["Units sold in the period"]]), title
        assert o["dealings"]["buyers"] == int(x[col["Investors in the period"]]), title
        assert o["dealings"]["units_for_sale"] == int(x[col["Units for sale"]]), title
    # and the developer's figures are the sum of the lines, currency by currency
    usd = [x for x in rows if x[col["Currency"]] == "USD"]
    for key, name in (("sales", "Sales in the period"), ("collected", "Collected in the period")):
        total = sum((decimal.Decimal(x[col[name]]) for x in usd), decimal.Decimal(0))
        figure = {v["currency"]: v["value"] for v in dev["figures"][key]}
        assert figure.get("USD", "0.00") == f"{total:.2f}", key
    assert dev["figures"]["units_sold"] == sum(
        int(x[col["Units sold in the period"]]) for x in rows
    )


@pytest.mark.asyncio
async def test_ac11_the_buyers_are_the_cards_count_and_each_price_has_its_date(
    client, db, asession
):
    import decimal

    from app.services import price_service
    from app.tests.test_cc_listers_db import _seed as _seed_listers

    admin, admin_id = await staff(client, db, "admin@x.com", admin=True)
    ids = await _seed_listers(client, db)
    pid = ids["marina"]
    slug = db("SELECT slug FROM properties WHERE id = :p", p=pid)[0][0]
    card = (await client.get(f"/api/v1/properties/{slug}")).json()
    o = (await client.get(f"{CC}/properties/{pid}", headers=admin)).json()
    b = (await client.get(f"{CC}/properties/{pid}/buyers", headers=admin)).json()
    assert card["investors_count"] == o["dealings"]["buyers"] == b["people"] == 2
    # an investor count entered by the admin above the counted one: the card shows it, and the
    # file shows both, so the difference is visible
    db("UPDATE properties SET entered_investors = 7 WHERE id = :p", p=pid)
    card = (await client.get(f"/api/v1/properties/{slug}")).json()
    o = (await client.get(f"{CC}/properties/{pid}", headers=admin)).json()
    assert card["investors_count"] == 7
    assert (o["dealings"]["buyers"], o["dealings"]["entered_investors"]) == (2, 7)
    # a new price: the date it takes effect, the same moment the public price line shows
    await price_service.record_price(
        asession, property_id=pid, price="112.50", label="Phase 2", actor_id=admin_id
    )
    await asession.commit()
    pr = (await client.get(f"{CC}/properties/{pid}/prices", headers=admin)).json()
    line = (await client.get(f"/api/v1/properties/{slug}/prices")).json()
    (last,) = [x for x in pr["history"] if x["price"] == "112.50"]
    assert last["effective_from"] and last["set_by"] == "admin@x.com"
    assert pr["unit_price"] == "112.50" == line["current_price"]
    public_at = dt.datetime.fromisoformat(line["points"][-1]["at"].replace("Z", "+00:00"))
    effective = dt.datetime.fromisoformat(last["effective_from"].replace("Z", "+00:00"))
    assert abs((public_at - effective).total_seconds()) < 1
    assert decimal.Decimal(line["points"][-1]["price"]) == decimal.Decimal("112.50")


async def _test_records(client, db, prop) -> None:
    """A test account and a test listing, each touching every kind of record a report reads,
    under names no real record has."""
    from app.tests.test_cc_brokers_db import _register as _reg

    zed = await _reg(client, db, "zed.marker@x.com", "Zed Marker")
    db("UPDATE users SET is_test = true WHERE id = :u", u=zed)
    for role in ("broker", "liquidity_provider"):
        db("INSERT INTO user_roles (user_id, role) VALUES (:u, :r)", u=zed, r=role)
    tower = db(
        "INSERT INTO properties (title, location, property_type, total_value, unit_price, slug,"
        " status, total_units, available_units, is_test) VALUES ('Zeta Marker Tower', 'Dubai',"
        " 'residential', 10000, 100, 'zeta-marker', 'active', 100, 95, true) RETURNING id"
    )[0][0]
    for p in (prop, tower):
        inv = db(
            "INSERT INTO investments (user_id, property_id, units, amount, status, confirmed_at)"
            " VALUES (:u, :p, 5, 500, 'confirmed', now()) RETURNING id",
            u=zed,
            p=p,
        )[0][0]
        db(
            "INSERT INTO ownership_ledger (user_id, property_id, units, unit_price, reason,"
            " source_type, source_id) VALUES (:u, :p, 5, 100, 'purchase', 'investment', :i)",
            u=zed,
            p=p,
            i=inv,
        )
    _entry(db, zed, 900, 3)
    db(
        "INSERT INTO withdrawals (user_id, amount, method, provider, status, reference)"
        " VALUES (:u, 50, 'bank', 'manual', 'pending_review', 'WD-ZMARK')",
        u=zed,
    )
    db("UPDATE wallets SET balance = 850 WHERE user_id = :u", u=zed)


@pytest.mark.asyncio
async def test_ac18_no_report_shows_test_data_unless_asked(client, db):
    from app.services.control import reports
    from app.tests.test_cc_listers_db import _seed as _seed_listers

    admin, _ = await staff(client, db, "admin@x.com", admin=True)
    ids = await _seed_listers(client, db)
    real = ids["laila"]
    for role in ("broker", "liquidity_provider"):
        db("INSERT INTO user_roles (user_id, role) VALUES (:u, :r)", u=real, r=role)
    await _test_records(client, db, ids["marina"])
    scoped = {"property": ids["marina"], "broker": real, "provider": real, "investor": real}
    from app.services.control import history

    await history.run_monthly()  # R-29's arrears are read from a kept month only
    markers = (b"Zed Marker", b"zed.marker@x.com", b"Zeta Marker Tower", b"WD-ZMARK")
    seen, shown_when_asked = 0, 0
    leaks = []
    for rep in reports.REPORTS:
        if rep.waits or rep.statement:
            continue
        path = f"{CC}{rep.path}".replace("{id}", str(scoped.get(rep.scope, "")))
        params = {}
        if any(p.required for p in rep.params):
            params = {"start": _day(30), "end": _day(0)}
        kinds = list(rep.columns_by) if rep.columns_by else [None]
        for kind in kinds:
            q = dict(params, **({"kind": kind} if kind else {}))
            r = await client.get(path, headers=admin, params=q)
            assert r.status_code == 200, (rep.code, kind, r.text[:200])
            leaks += [(rep.code, kind, m) for m in markers if m in r.content]
            if any(p.kind == "test" for p in rep.params):
                r = await client.get(path, headers=admin, params=dict(q, include_test="true"))
                assert r.status_code == 200, (rep.code, kind)
                shown_when_asked += any(m in r.content for m in markers)
            seen += 1
    assert leaks == []
    assert seen >= 27
    # asked for, the same reports do show it: the records were there to be left out
    assert shown_when_asked >= 8
    # a property's buyers: the test account left out and counted apart, so the file still
    # reads the site card's figure (AC-11), test buyers included
    pid = ids["marina"]
    b = (await client.get(f"{CC}/properties/{pid}/buyers", headers=admin)).json()
    o = (await client.get(f"{CC}/properties/{pid}", headers=admin)).json()
    assert b["test_people"] == 1 and "Zed Marker" not in str(b)
    assert o["dealings"]["buyers"] == b["people"] + b["test_people"]
    t = (
        await client.get(
            f"{CC}/properties/{pid}/buyers", headers=admin, params={"include_test": "true"}
        )
    ).json()
    assert t["people"] == o["dealings"]["buyers"] and "Zed Marker" in str(t)
    # and the dashboard's figures leave them out too (K-01 … K-30 read the same rule)
    dash = (await client.get(f"{CC}/dashboard", headers=admin)).json()
    assert b"Zed Marker" not in str(dash).encode()
