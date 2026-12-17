"""Group 6 — DB-backed tests for installment plans (progressive vesting).

Acceptance: plan creation reserves the whole allocation out of available_units + charges the
down payment + vests its slice atomically; installments vest more units per payment; units
conserve (available + ledger + plan-unvested == total); pre-handover vested units are RESERVED
(can't be listed) and EXCLUDED from rental yield, then released/included at handover; the cron
charges due installments, marks a missed one overdue (grace, no forfeit) and retries, sends a
one-time reminder; completion when all payments are paid; idempotent; owner-scoped; the run-due
endpoint is admin-OR-cron gated; the fee is admin-configurable + snapshotted at creation.
"""

from __future__ import annotations

import datetime as dt
import uuid

import pytest

PW = "Passw0rd!23"


# --- helpers ---------------------------------------------------------------- #
async def _user(client, db, email: str) -> tuple[str, str]:
    r = await client.post(
        "/api/v1/auth/register", json={"email": email, "password": PW, "full_name": "U"}
    )
    uid = db("SELECT id FROM users WHERE email=:e", e=email)[0][0]
    return r.json()["access_token"], str(uid)


async def _admin(client, db, email: str) -> tuple[str, str]:
    await client.post(
        "/api/v1/auth/register", json={"email": email, "password": PW, "full_name": "Admin"}
    )
    uid = db("SELECT id FROM users WHERE email=:e", e=email)[0][0]
    db("INSERT INTO user_roles (user_id, role) VALUES (:i,'admin')", i=uid)
    db("UPDATE users SET active_role='admin' WHERE id=:i", i=uid)
    login = await client.post("/api/v1/auth/login", json={"email": email, "password": PW})
    return login.json()["access_token"], str(uid)


def _kyc_verify(db, uid: str) -> None:
    db("UPDATE kyc_verifications SET status='verified' WHERE user_id=:u", u=uid)


def _seed_property(db, *, unit_price: int = 100, units: int = 100) -> str:
    pid = str(uuid.uuid4())
    db(
        "INSERT INTO properties (id,title,location,property_type,model,status,"
        "total_value,unit_price,total_units,available_units,minimum_investment) VALUES "
        "(:id,'Tower','Dubai','residential','installment','active',:tv,:up,:tu,:au,100)",
        id=pid,
        tv=unit_price * units,
        up=unit_price,
        tu=units,
        au=units,
    )
    return pid


def _set_balance(db, uid: str, amount: int) -> None:
    db("UPDATE wallets SET balance=:b WHERE user_id=:u", b=amount, u=uid)


def _balance(db, uid: str) -> float:
    return float(db("SELECT balance FROM wallets WHERE user_id=:u", u=uid)[0][0])


def _total_invested(db, uid: str) -> float:
    return float(db("SELECT total_invested FROM wallets WHERE user_id=:u", u=uid)[0][0])


def _net(db, uid: str, pid: str) -> int:
    return int(
        db(
            "SELECT COALESCE(SUM(units),0) FROM ownership_ledger "
            "WHERE user_id=:u AND property_id=:p",
            u=uid,
            p=pid,
        )[0][0]
    )


def _available(db, pid: str) -> int:
    return int(db("SELECT available_units FROM properties WHERE id=:p", p=pid)[0][0])


def _total_ledger(db, pid: str) -> int:
    return int(
        db("SELECT COALESCE(SUM(units),0) FROM ownership_ledger WHERE property_id=:p", p=pid)[0][0]
    )


def _plan_unvested(db, pid: str) -> int:
    return int(
        db(
            "SELECT COALESCE(SUM(units_total - vested_units),0) FROM installment_plans "
            "WHERE property_id=:p AND status='active'",
            p=pid,
        )[0][0]
    )


def _h(t: str) -> dict:
    return {"Authorization": f"Bearer {t}"}


def _idem() -> dict:
    return {"Idempotency-Key": str(uuid.uuid4())}


async def _create(client, tok, pid, amount=1200, duration=12, **hdr):
    return await client.post(
        "/api/v1/installments",
        json={"property_id": pid, "amount": amount, "duration_months": duration},
        headers={**_h(tok), **(hdr or _idem())},
    )


# --- create: reserve + down payment + vest ---------------------------------- #
async def test_create_reserves_allocation_and_pays_down_payment(client, db):
    tok, uid = await _user(client, db, "in-a@x.com")
    _kyc_verify(db, uid)
    _set_balance(db, uid, 100000)
    pid = _seed_property(db)  # unit_price 100, 100 units
    r = await _create(client, tok, pid, amount=1200, duration=12)  # 12 units, 25% down
    assert r.status_code == 201, r.text
    plan = r.json()
    assert plan["units_total"] == 12 and plan["down_payment_pct"] == 25
    assert len(plan["payments"]) == 12
    down = plan["payments"][0]
    assert down["kind"] == "downpayment" and down["status"] == "paid"
    assert down["base_amount"] == "300.00" and down["fee_amount"] == "12.00"  # 25% of 1200, 4% fee
    assert down["vest_units"] == 3  # 300/1200 * 12
    # allocation reserved out of the pool; only the down slice is on the ledger
    assert _available(db, pid) == 88  # 100 - 12
    assert _net(db, uid, pid) == 3
    assert plan["vested_units"] == 3
    assert _balance(db, uid) == 100000 - 312  # base 300 + 4% fee 12
    # conservation: available + ledger + plan-unvested == total
    assert _available(db, pid) + _total_ledger(db, pid) + _plan_unvested(db, pid) == 100


async def test_create_insufficient_units_rejected(client, db):
    tok, uid = await _user(client, db, "in-few@x.com")
    _kyc_verify(db, uid)
    _set_balance(db, uid, 100000)
    pid = _seed_property(db, unit_price=100, units=5)
    r = await _create(client, tok, pid, amount=1000, duration=12)  # wants 10 units, only 5
    assert r.status_code == 409 and r.json()["error"]["code"] == "INSUFFICIENT_UNITS"


async def test_create_down_payment_insufficient_funds_rolls_back(client, db):
    tok, uid = await _user(client, db, "in-poor@x.com")
    _kyc_verify(db, uid)
    _set_balance(db, uid, 50)  # can't cover the 312 down payment
    pid = _seed_property(db)
    r = await _create(client, tok, pid, amount=1200, duration=12)
    assert r.status_code == 422 and r.json()["error"]["code"] == "INSUFFICIENT_FUNDS"
    # rolled back: allocation not reserved, no plan, no ledger
    assert _available(db, pid) == 100
    assert _net(db, uid, pid) == 0
    assert db("SELECT COUNT(*) FROM installment_plans")[0][0] == 0


# --- pay installments to completion (conservation + handover) --------------- #
async def test_pay_to_completion_conserves_and_completes(client, db):
    tok, uid = await _user(client, db, "in-complete@x.com")
    _kyc_verify(db, uid)
    _set_balance(db, uid, 100000)
    pid = _seed_property(db)
    plan = (await _create(client, tok, pid, amount=1200, duration=12)).json()
    # pay every scheduled installment (manual early pay is allowed)
    for p in plan["payments"]:
        if p["status"] != "paid":
            resp = await client.post(
                f"/api/v1/installments/payments/{p['id']}/pay", headers={**_h(tok), **_idem()}
            )
            assert resp.status_code == 200, resp.text
    final = (await client.get("/api/v1/installments", headers=_h(tok))).json()[0]
    assert final["status"] == "completed"
    assert final["vested_units"] == 12
    assert _net(db, uid, pid) == 12  # full ownership on the ledger at handover
    assert _available(db, pid) == 88
    assert _plan_unvested(db, pid) == 0
    assert _available(db, pid) + _total_ledger(db, pid) + _plan_unvested(db, pid) == 100


# --- client requirement: every installment charge emails a receipt ----------- #
async def test_installment_payment_sends_receipt_notification_and_email(client, db):
    """Paying an installment must confirm to the investor — an in-app 'Installment paid'
    notification AND a queued (email) receipt in the outbox the dispatch cron sends."""
    tok, uid = await _user(client, db, "in-receipt@x.com")
    _kyc_verify(db, uid)
    _set_balance(db, uid, 100000)
    pid = _seed_property(db)
    plan = (await _create(client, tok, pid, amount=1200, duration=12)).json()

    # the down payment (charged at creation) already produced a paid-receipt notification
    down = db(
        "SELECT COUNT(*) FROM notifications WHERE user_id=:u AND type='installment' "
        "AND title='Installment paid'",
        u=uid,
    )[0][0]
    assert int(down) >= 1

    # pay one scheduled installment manually -> another receipt + a pending email row
    nxt = next(p for p in plan["payments"] if p["status"] != "paid")
    resp = await client.post(
        f"/api/v1/installments/payments/{nxt['id']}/pay", headers={**_h(tok), **_idem()}
    )
    assert resp.status_code == 200, resp.text
    notifs = db(
        "SELECT COUNT(*) FROM notifications WHERE user_id=:u AND title='Installment paid'", u=uid
    )[0][0]
    assert int(notifs) >= 2
    outbox = db(
        "SELECT COUNT(*) FROM email_outbox WHERE user_id=:u AND status='pending' "
        "AND subject='Installment paid'",
        u=uid,
    )[0][0]
    assert int(outbox) >= 1


# --- regression: installment principal counts toward invested cost basis ----- #
async def test_installment_principal_counts_toward_total_invested(client, db):
    """wallet.total_invested (the portfolio's 'invested') must include installment principal —
    the vested units already raise current_value, so omitting it reported a phantom gain."""
    tok, uid = await _user(client, db, "in-invested@x.com")
    _kyc_verify(db, uid)
    _set_balance(db, uid, 100000)
    pid = _seed_property(db)  # unit_price 100, 100 units
    plan = (await _create(client, tok, pid, amount=1200, duration=12)).json()  # 12 units, 25% down
    # after the down payment: invested == down-payment PRINCIPAL (base only; the 4% fee excluded)
    assert _total_invested(db, uid) == 300.0
    # pay through to handover: invested == full principal (1200) == 12 units @ $100
    for p in plan["payments"]:
        if p["status"] != "paid":
            resp = await client.post(
                f"/api/v1/installments/payments/{p['id']}/pay", headers={**_h(tok), **_idem()}
            )
            assert resp.status_code == 200, resp.text
    assert _total_invested(db, uid) == 1200.0
    assert _net(db, uid, pid) == 12


# --- pre-handover: units reserved (not sellable) ---------------------------- #
async def test_pre_handover_units_are_reserved(client, db, asession):
    from app.services import secondary_service

    tok, uid = await _user(client, db, "in-reserve@x.com")
    _kyc_verify(db, uid)
    _set_balance(db, uid, 100000)
    pid = _seed_property(db)
    await _create(client, tok, pid, amount=1200, duration=12)  # 3 units vested, plan active
    reserved = await secondary_service.reserved_units(asession, uuid.UUID(uid), uuid.UUID(pid))
    assert reserved == 3  # the vested units are held until handover
    # attempting to list any of them fails (all reserved)
    try:
        await secondary_service.create_listing(
            asession,
            seller_id=uuid.UUID(uid),
            property_id=uuid.UUID(pid),
            units=1,
            price_per_unit=100,
        )
        raised = False
    except Exception as e:  # AppError INSUFFICIENT_UNITS
        raised = getattr(e, "code", "") == "INSUFFICIENT_UNITS"
    assert raised


# --- rental yield excludes pre-handover, includes at handover --------------- #
async def test_yield_excluded_pre_handover_then_included(client, db, asession):
    from app.services.distribution_service import _ownership

    def later():  # a period ending after everything so far
        return dt.datetime.now(dt.UTC) + dt.timedelta(days=1)

    tok, uid = await _user(client, db, "in-yield@x.com")
    _kyc_verify(db, uid)
    _set_balance(db, uid, 100000)
    pid = _seed_property(db)
    plan = (await _create(client, tok, pid, amount=1200, duration=12)).json()

    # mid-plan: 3 units on the ledger but ALL under an active plan -> excluded from yield
    owners = await _ownership(asession, uuid.UUID(pid), later())
    assert all(str(u) != uid for u, _ in owners)
    mid_plan = dt.datetime.now(dt.UTC)

    # complete the plan
    for p in plan["payments"]:
        if p["status"] != "paid":
            await client.post(
                f"/api/v1/installments/payments/{p['id']}/pay", headers={**_h(tok), **_idem()}
            )
    owners_after = await _ownership(asession, uuid.UUID(pid), later())
    assert (uuid.UUID(uid), 12) in owners_after  # now yield-eligible at handover
    # a period that ended while the plan was still running earns nothing on its units
    assert all(str(u) != uid for u, _ in await _ownership(asession, uuid.UUID(pid), mid_plan))


# --- cron: due charge, missed=overdue (grace), retry, reminder-once --------- #
async def test_cron_charges_due_and_completes(client, db, asession):
    from app.services import installment_service

    tok, uid = await _user(client, db, "in-cron@x.com")
    _kyc_verify(db, uid)
    _set_balance(db, uid, 100000)
    pid = _seed_property(db)
    await _create(client, tok, pid, amount=1200, duration=12)
    # 13 months later everything is due -> the cron charges all remaining installments
    res = await installment_service.run_due(
        asession, now=dt.datetime.now(dt.UTC) + dt.timedelta(days=32 * 13)
    )
    await asession.commit()
    assert res["paid"] == 11 and res["overdue"] == 0
    assert _net(db, uid, pid) == 12
    status = db("SELECT status FROM installment_plans WHERE property_id=:p", p=pid)[0][0]
    assert status == "completed"


async def test_cron_missed_payment_is_overdue_then_retried(client, db, asession):
    from app.services import installment_service

    tok, uid = await _user(client, db, "in-miss@x.com")
    _kyc_verify(db, uid)
    _set_balance(db, uid, 100000)
    pid = _seed_property(db)
    await _create(client, tok, pid, amount=1200, duration=12)
    _set_balance(db, uid, 0)  # drain the wallet -> next installment can't be charged
    asof = dt.datetime.now(dt.UTC) + dt.timedelta(days=40)  # first installment now due
    res = await installment_service.run_due(asession, now=asof)
    await asession.commit()
    assert res["overdue"] >= 1 and res["paid"] == 0
    assert _net(db, uid, pid) == 3  # nothing vested beyond the down payment
    assert db("SELECT COUNT(*) FROM installment_payments WHERE status='overdue'")[0][0] >= 1
    # missed-payment rule: GRACE — plan stays active, vested units untouched
    assert db("SELECT status FROM installment_plans WHERE property_id=:p", p=pid)[0][0] == "active"
    # top up + retry -> the overdue installment is charged
    _set_balance(db, uid, 100000)
    res2 = await installment_service.run_due(asession, now=asof)
    await asession.commit()
    assert res2["paid"] >= 1
    assert _net(db, uid, pid) > 3


async def test_cron_reminder_sent_once(client, db, asession):
    from app.services import installment_service

    tok, uid = await _user(client, db, "in-remind@x.com")
    _kyc_verify(db, uid)
    _set_balance(db, uid, 100000)
    pid = _seed_property(db)
    plan = (await _create(client, tok, pid, amount=1200, duration=12)).json()
    seq1_due = dt.date.fromisoformat(plan["payments"][1]["due_date"])
    asof = dt.datetime.combine(seq1_due - dt.timedelta(days=2), dt.time(12, 0), dt.UTC)
    res = await installment_service.run_due(asession, now=asof)
    await asession.commit()
    assert res["reminders_sent"] >= 1 and res["paid"] == 0  # due-soon, not yet due
    await installment_service.run_due(asession, now=asof)  # second run must not re-send
    await asession.commit()
    # not re-sent for seq1 (reminder_sent_at guards it)
    n = db(
        "SELECT COUNT(*) FROM notifications WHERE user_id=:u AND type='installment' "
        "AND title='Upcoming installment payment'",
        u=uid,
    )[0][0]
    assert int(n) == 1


# --- idempotency ------------------------------------------------------------ #
async def test_create_idempotent(client, db):
    tok, uid = await _user(client, db, "in-idem@x.com")
    _kyc_verify(db, uid)
    _set_balance(db, uid, 100000)
    pid = _seed_property(db)
    hdr = _idem()
    r1 = await _create(client, tok, pid, amount=1200, duration=12, **hdr)
    r2 = await _create(client, tok, pid, amount=1200, duration=12, **hdr)  # replay
    assert r1.json()["id"] == r2.json()["id"]
    assert db("SELECT COUNT(*) FROM installment_plans")[0][0] == 1  # no double plan
    assert _available(db, pid) == 88  # reserved once, not twice


# --- owner scoping ---------------------------------------------------------- #
async def test_pay_owner_scoped(client, db):
    a_tok, a_id = await _user(client, db, "in-own-a@x.com")
    b_tok, b_id = await _user(client, db, "in-own-b@x.com")
    _kyc_verify(db, a_id)
    _kyc_verify(db, b_id)
    _set_balance(db, a_id, 100000)
    pid = _seed_property(db)
    plan = (await _create(client, a_tok, pid, amount=1200, duration=12)).json()
    unpaid = next(p for p in plan["payments"] if p["status"] != "paid")
    foreign = await client.post(
        f"/api/v1/installments/payments/{unpaid['id']}/pay", headers={**_h(b_tok), **_idem()}
    )
    assert foreign.status_code == 404


# --- fee is admin-configurable + snapshotted -------------------------------- #
async def test_fee_admin_configurable_and_snapshotted(client, db):
    tok, uid = await _user(client, db, "in-fee@x.com")
    _kyc_verify(db, uid)
    _set_balance(db, uid, 1000000)
    pid = _seed_property(db, units=100)
    # the test harness truncates platform_settings (get_setting falls back to DEFAULTS),
    # so upsert the row to exercise an admin-set rate.
    db(
        "INSERT INTO platform_settings (key,value) VALUES ('installment_fee_pct','6.0') "
        "ON CONFLICT (key) DO UPDATE SET value='6.0'"
    )
    plan1 = (await _create(client, tok, pid, amount=1200, duration=12)).json()
    assert float(plan1["fee_rate"]) == 6.0
    assert plan1["payments"][0]["fee_amount"] == "18.00"  # 300 * 6%
    # change the admin rate -> the existing plan keeps its snapshot; a NEW plan uses the new rate
    db("UPDATE platform_settings SET value='10.0' WHERE key='installment_fee_pct'")
    plan2 = (await _create(client, tok, pid, amount=1200, duration=12)).json()
    assert float(plan2["fee_rate"]) == 10.0
    assert plan2["payments"][0]["fee_amount"] == "30.00"  # 300 * 10%
    # plan1 unchanged (snapshot)
    again = (await client.get("/api/v1/installments", headers=_h(tok))).json()
    p1 = next(p for p in again if p["id"] == plan1["id"])
    assert float(p1["fee_rate"]) == 6.0
    assert p1["payments"][0]["fee_amount"] == "18.00"


# --- the run-due endpoint is admin-OR-cron gated ---------------------------- #
async def test_run_due_requires_admin_or_cron(client, db, monkeypatch):
    from app.core.config import get_settings

    assert (await client.post("/api/v1/admin/installments/run-due")).status_code == 401
    monkeypatch.setattr(get_settings(), "cron_secret", "s3cr3t", raising=False)
    bad = await client.post("/api/v1/admin/installments/run-due", headers={"X-Cron-Secret": "nope"})
    assert bad.status_code == 401
    ok = await client.post(
        "/api/v1/admin/installments/run-due", headers={"X-Cron-Secret": "s3cr3t"}
    )
    assert ok.status_code == 200
    a_tok, _ = await _admin(client, db, "in-cronadmin@x.com")
    assert (
        await client.post("/api/v1/admin/installments/run-due", headers=_h(a_tok))
    ).status_code == 200


# --- Task 6: plan carries its property + a branded schedule PDF downloads ---- #
async def test_plan_carries_property_and_schedule_pdf(client, db):
    tok, uid = await _user(client, db, "in-pdf@x.com")
    _kyc_verify(db, uid)
    _set_balance(db, uid, 100000)
    pid = _seed_property(db)
    plan = (await _create(client, tok, pid, amount=1200, duration=12)).json()
    # the plan says WHICH property it's for (shown per-property in the UI)
    assert plan["property_title"] == "Tower"
    assert plan["property_location"] == "Dubai"
    # a branded schedule PDF downloads — real bytes, real values, official filename
    r = await client.get(f"/api/v1/installments/{plan['id']}/schedule.pdf", headers=_h(tok))
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "application/pdf"
    assert "installment-schedule" in r.headers.get("content-disposition", "")
    assert r.content[:5] == b"%PDF-"
    assert b"Tower" in r.content  # the property appears literally inside the document
    # owner-scoped: a different user cannot fetch someone else's schedule
    b_tok, _b = await _user(client, db, "in-pdf-b@x.com")
    forbidden = await client.get(
        f"/api/v1/installments/{plan['id']}/schedule.pdf", headers=_h(b_tok)
    )
    assert forbidden.status_code == 404


async def test_the_schedule_comes_in_the_language_asked_for(client, db):
    import io

    from openpyxl import load_workbook

    tok, uid = await _user(client, db, "in-lang@x.com")
    _kyc_verify(db, uid)
    _set_balance(db, uid, 100000)
    pid = _seed_property(db)
    plan = (await _create(client, tok, pid, amount=1200, duration=12)).json()
    url = f"/api/v1/installments/{plan['id']}/schedule"

    english = (await client.get(f"{url}.pdf", headers=_h(tok))).content
    assert b"Installment Schedule" in english and b"DejaVuSans" not in english
    arabic = (await client.get(f"{url}.pdf?lang=ar", headers=_h(tok))).content
    assert b"DejaVuSans" in arabic and b"Installment Schedule" not in arabic
    french = (await client.get(f"{url}.pdf?lang=fr", headers=_h(tok))).content
    assert b"Acompte" in french and b"DejaVuSans" not in french

    wb = load_workbook(
        io.BytesIO((await client.get(f"{url}.xlsx?lang=ar", headers=_h(tok))).content)
    )
    ws = wb.worksheets[0]
    assert ws.title == "جدول الأقساط" and ws.sheet_view.rightToLeft
    assert ws.cell(row=2, column=1).value == "صاحب الحساب"
    rows = [[c.value for c in r] for r in ws.iter_rows()]
    assert "الدفعة المقدمة" in [r[0] for r in rows]


async def test_schedule_downloads_as_excel_with_the_same_figures(client, db):
    import io

    from openpyxl import load_workbook

    tok, uid = await _user(client, db, "in-xlsx@x.com")
    _kyc_verify(db, uid)
    _set_balance(db, uid, 100000)
    pid = _seed_property(db)
    plan = (await _create(client, tok, pid, amount=1200, duration=12)).json()
    r = await client.get(f"/api/v1/installments/{plan['id']}/schedule.xlsx", headers=_h(tok))
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert 'filename="installment-schedule-' in r.headers["content-disposition"]
    ws = load_workbook(io.BytesIO(r.content)).active
    facts = {row[0].value: row[1].value for row in ws.iter_rows(max_col=2) if row[0].value}
    assert facts["Property"] == "Tower"
    assert facts["Duration (months)"] == 12
    rows = [
        row
        for row in ws.iter_rows(values_only=True)
        if row[0] and str(row[0]).startswith(("Month", "Final"))
    ]
    assert len(rows) == len([p for p in plan["payments"] if p["kind"] != "downpayment"])
    # the workbook's total is the plan's own (numbers, not text)
    total = sum(float(p["total_amount"]) for p in plan["payments"])
    assert float(facts["Grand total (USD)"]) == pytest.approx(total)
    # owner-scoped, like the PDF
    b_tok, _b = await _user(client, db, "in-xlsx-b@x.com")
    other = await client.get(f"/api/v1/installments/{plan['id']}/schedule.xlsx", headers=_h(b_tok))
    assert other.status_code == 404


# --- the installment fee reaches the property detail (server-driven) -------- #
async def test_property_detail_exposes_installment_fee(client, db):
    _tok, _uid = await _user(client, db, "in-detail@x.com")
    pid = _seed_property(db)
    detail = (await client.get(f"/api/v1/properties/{pid}")).json()
    assert "installment_fee" in detail["fees"]


# --- pay off: every unpaid installment at once (client, 2026-12-16; BRX parity) ---------- #
async def test_pay_off_settles_every_unpaid_installment_and_completes(client, db):
    tok, uid = await _user(client, db, "in-payoff@x.com")
    _kyc_verify(db, uid)
    _set_balance(db, uid, 100000)
    pid = _seed_property(db)
    plan = (await _create(client, tok, pid, amount=1200, duration=12)).json()
    # one paid the usual way first, so the pay-off takes only what is left
    first = next(p for p in plan["payments"] if p["status"] != "paid")
    r = await client.post(
        f"/api/v1/installments/payments/{first['id']}/pay", headers={**_h(tok), **_idem()}
    )
    assert r.status_code == 200, r.text
    left = [p for p in r.json()["payments"] if p["status"] != "paid"]
    owed = sum(float(p["total_amount"]) for p in left)
    before = _balance(db, uid)

    r = await client.post(
        f"/api/v1/installments/{plan['id']}/payoff", headers={**_h(tok), **_idem()}
    )
    assert r.status_code == 200, r.text
    done = r.json()
    assert done["status"] == "completed"
    assert all(p["status"] == "paid" for p in done["payments"])
    assert done["vested_units"] == 12
    assert round(before - _balance(db, uid), 2) == round(owed, 2)
    assert _net(db, uid, pid) == 12
    assert _total_invested(db, uid) == 1200.0
    assert _available(db, pid) + _total_ledger(db, pid) + _plan_unvested(db, pid) == 100
    # one receipt for the pay-off, not one per installment
    assert (
        db(
            "SELECT COUNT(*) FROM notifications WHERE user_id=:u AND title='Installment plan paid"
            " off'",
            u=uid,
        )[0][0]
        == 1
    )
    assert (
        db(
            "SELECT COUNT(*) FROM notifications WHERE user_id=:u AND title='Installment paid'",
            u=uid,
        )[0][0]
        == 2
    )  # the down payment and the one paid by hand
    assert (
        db(
            "SELECT COUNT(*) FROM audit_log WHERE action='installment.plan.paid_off' AND"
            " entity_id=:p",
            p=plan["id"],
        )[0][0]
        == 1
    )

    # again: nothing left, nothing charged
    after = _balance(db, uid)
    again = await client.post(
        f"/api/v1/installments/{plan['id']}/payoff", headers={**_h(tok), **_idem()}
    )
    assert again.status_code == 200 and again.json()["status"] == "completed"
    assert _balance(db, uid) == after


async def test_pay_off_short_wallet_charges_nothing(client, db):
    tok, uid = await _user(client, db, "in-payoff-short@x.com")
    _kyc_verify(db, uid)
    _set_balance(db, uid, 100000)
    pid = _seed_property(db)
    plan = (await _create(client, tok, pid, amount=1200, duration=12)).json()
    _set_balance(db, uid, 500)  # far less than the 936 still owed
    r = await client.post(
        f"/api/v1/installments/{plan['id']}/payoff", headers={**_h(tok), **_idem()}
    )
    assert r.status_code == 422 and r.json()["error"]["code"] == "INSUFFICIENT_FUNDS"
    assert _balance(db, uid) == 500
    assert _net(db, uid, pid) == 3  # only the down payment's units
    plans = (await client.get("/api/v1/installments", headers=_h(tok))).json()
    assert plans[0]["status"] == "active"
    assert sum(1 for p in plans[0]["payments"] if p["status"] == "paid") == 1


async def test_pay_off_is_owner_scoped(client, db):
    a_tok, a_id = await _user(client, db, "in-payoff-a@x.com")
    b_tok, b_id = await _user(client, db, "in-payoff-b@x.com")
    _kyc_verify(db, a_id)
    _kyc_verify(db, b_id)
    _set_balance(db, a_id, 100000)
    _set_balance(db, b_id, 100000)
    pid = _seed_property(db)
    plan = (await _create(client, a_tok, pid, amount=1200, duration=12)).json()
    r = await client.post(
        f"/api/v1/installments/{plan['id']}/payoff", headers={**_h(b_tok), **_idem()}
    )
    assert r.status_code == 404
    assert _balance(db, b_id) == 100000
