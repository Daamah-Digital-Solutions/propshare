"""Control Center DF-07 — a bank statement imported and matched to the platform's records.

Every line is kept as the bank wrote it. A credit is matched to a bank transfer deposit
claim, a debit to a manual bank withdrawal: by the reference first, then by amount and date
when only one record fits both ways. Matching never moves money. The same file twice is
refused, and lines an earlier statement already brought are marked duplicate.
"""

from __future__ import annotations

import datetime as dt
import decimal
import io
import json
import uuid

import pytest

from app.core.errors import AppError
from app.services import bank_reconciliation_service as recon
from app.tests.test_payments_reconcile_db import _register, _uid

D = decimal.Decimal
TODAY = dt.date(2026, 4, 10)


def _account(db) -> uuid.UUID:
    acct = uuid.uuid4()
    db(
        "INSERT INTO platform_bank_accounts (id, bank_name, account_holder) "
        "VALUES (:i, 'Test Bank', 'Capimax PropShare')",
        i=str(acct),
    )
    return acct


def _claim(db, uid, amount, *, reference=None, sender=None, status="pending", days_ago=1) -> str:
    pid = str(uuid.uuid4())
    db(
        "INSERT INTO payments (id, user_id, provider, amount, currency, status, purpose, "
        "payment_method, raw_payload, created_at) VALUES (:i, :u, 'manual_bank', :a, 'USD', "
        ":s, 'deposit', 'bank_transfer', CAST(:p AS jsonb), :c)",
        i=pid,
        u=uid,
        a=amount,
        s=status,
        p=json.dumps({"reference": reference, "sender_name": sender}),
        c=dt.datetime.combine(TODAY - dt.timedelta(days=days_ago), dt.time(9), dt.UTC),
    )
    return pid


def _withdrawal(db, uid, amount, *, ref, holder="Mona Adel", transfer_ref=None) -> str:
    wid = str(uuid.uuid4())
    db(
        "INSERT INTO withdrawals (id, user_id, amount, method, fee, provider, destination, "
        "status, reference, transfer_reference, created_at, completed_at) VALUES (:i, :u, :a, "
        "'bank', 0, 'manual', CAST(:d AS jsonb), 'completed', :r, :t, :c, :c)",
        i=wid,
        u=uid,
        a=amount,
        d=json.dumps({"account_holder": holder}),
        r=ref,
        t=transfer_ref,
        c=dt.datetime.combine(TODAY - dt.timedelta(days=2), dt.time(9), dt.UTC),
    )
    return wid


def _csv(*rows: str) -> bytes:
    return (
        "Statement of account\n\nDate,Description,Reference,Amount,Balance\n" + "\n".join(rows)
    ).encode()


async def _import(asession, acct, data: bytes, name="s.csv", **kw):
    imp = await recon.import_statement(
        asession, bank_account_id=acct, file_name=name, data=data, actor_id=None, **kw
    )
    await asession.commit()
    return imp


def _lines(db) -> dict[str, tuple]:
    """description -> (status, matched target id, method)"""
    rows = db(
        "SELECT l.description, l.status, m.target_id::text, m.method FROM bank_statement_lines l "
        "LEFT JOIN reconciliation_matches m ON m.line_id = l.id AND m.undone_at IS NULL"
    )
    return {r[0]: (r[1], r[2], r[3]) for r in rows}


@pytest.mark.asyncio
async def test_a_statement_is_matched_by_reference_and_by_amount_and_date(client, asession, db):
    await _register(client, "br1@b.com")
    uid = _uid(db, "br1@b.com")
    acct = _account(db)
    by_ref = _claim(db, uid, 1500, reference="abc-123", sender="Mona Adel")
    by_date = _claim(db, uid, 320, reference=None, sender="Mona Adel")
    wd = _withdrawal(db, uid, 200, ref="WD-7KQ2PX")

    imp = await _import(
        asession,
        acct,
        _csv(
            "2026-04-10,Transfer from MONA ADEL ref ABC123,,1500.00,1500.00",
            "2026-04-10,Incoming transfer Mona Adel,,320.00,1820.00",
            "2026-04-10,Payment to Mona Adel,WD-7KQ2PX,-200.00,1620.00",
            "2026-04-10,Bank charges,,-5.00,1615.00",
        ),
    )
    lines = _lines(db)
    assert lines["Transfer from MONA ADEL ref ABC123"] == ("matched", by_ref, "reference")
    assert lines["Incoming transfer Mona Adel"] == ("matched", by_date, "amount_date")
    assert lines["Payment to Mona Adel"] == ("matched", wd, "reference")
    assert lines["Bank charges"] == ("unmatched", None, None)

    # matching never moves money: the claims are still waiting for the deposits desk
    assert {r[0] for r in db("SELECT status FROM payments")} == {"pending"}
    assert db("SELECT status FROM withdrawals WHERE id=:i", i=wd)[0][0] == "completed"
    assert db("SELECT count(*) FROM transactions")[0][0] == 0

    summary = await recon.import_summary(asession, imp.id)
    assert summary["lines"] == 4
    assert summary["by_status"]["matched"]["lines"] == 3
    assert summary["by_status"]["unmatched"]["money_out"] == "-5.00"
    assert db("SELECT period_from, period_to, line_count FROM bank_statement_imports")[0] == (
        TODAY,
        TODAY,
        4,
    )
    assert (
        db(
            "SELECT count(*) FROM audit_log "
            "WHERE action='bank_statement.imported' AND entity_id=:i",
            i=str(imp.id),
        )[0][0]
        == 1
    )


@pytest.mark.asyncio
async def test_nothing_is_matched_automatically_when_more_than_one_record_fits(
    client, asession, db
):
    await _register(client, "br2@b.com")
    uid = _uid(db, "br2@b.com")
    acct = _account(db)
    first = _claim(db, uid, 500)
    second = _claim(db, uid, 500, days_ago=2)
    # a name that is not on the line stops a match by amount and date
    _claim(db, uid, 75, sender="Karim Fathy")

    await _import(
        asession,
        acct,
        _csv("2026-04-10,Incoming transfer,,500.00,", "2026-04-10,From John Smith,,75.00,"),
        only_money_in=True,
    )
    assert {v[0] for v in _lines(db).values()} == {"unmatched"}

    line = db("SELECT id FROM bank_statement_lines WHERE amount = 500")[0][0]
    other = db("SELECT id FROM bank_statement_lines WHERE amount = 75")[0][0]
    actor = uuid.UUID(str(uid))
    with pytest.raises(AppError) as e:
        await recon.match_line(
            asession,
            line_id=other,
            target_type="payment",
            target_id=uuid.UUID(first),
            actor_id=actor,
        )
    assert e.value.code == "AMOUNT_MISMATCH"
    await asession.rollback()

    await recon.match_line(
        asession, line_id=line, target_type="payment", target_id=uuid.UUID(first), actor_id=actor
    )
    await asession.commit()
    assert _lines(db)["Incoming transfer"] == ("matched", first, "manual")

    # undoing needs a reason, and the undone match stays in the history
    with pytest.raises(AppError) as e:
        await recon.unmatch_line(asession, line_id=line, actor_id=actor, reason=" ")
    assert e.value.code == "REASON_REQUIRED"
    await recon.unmatch_line(asession, line_id=line, actor_id=actor, reason="wrong member")
    await recon.match_line(
        asession, line_id=line, target_type="payment", target_id=uuid.UUID(second), actor_id=actor
    )
    await asession.commit()
    history = db(
        "SELECT target_id::text, undone_at IS NOT NULL, undo_reason FROM reconciliation_matches "
        "ORDER BY matched_at, undone_at NULLS LAST"
    )
    assert sorted(history, key=lambda r: r[1]) == [
        (second, False, None),
        (first, True, "wrong member"),
    ]


@pytest.mark.asyncio
async def test_a_record_is_matched_to_one_line_only(client, asession, db):
    await _register(client, "br3@b.com")
    uid = _uid(db, "br3@b.com")
    acct = _account(db)
    claim = _claim(db, uid, 90, reference="ZZ9876")
    await _import(
        asession,
        acct,
        _csv("2026-04-10,ref ZZ9876,,90.00,", "2026-04-10,ref ZZ9876 again,,90.00,"),
        only_money_in=True,
    )
    # one claim fits both lines: neither is matched automatically
    assert {v[0] for v in _lines(db).values()} == {"unmatched"}
    first, second = (r[0] for r in db("SELECT id FROM bank_statement_lines ORDER BY row_no"))
    actor = uuid.UUID(str(uid))
    await recon.match_line(
        asession, line_id=first, target_type="payment", target_id=uuid.UUID(claim), actor_id=actor
    )
    with pytest.raises(AppError) as e:
        await recon.match_line(
            asession,
            line_id=second,
            target_type="payment",
            target_id=uuid.UUID(claim),
            actor_id=actor,
        )
    assert e.value.code == "ALREADY_MATCHED"


@pytest.mark.asyncio
async def test_the_same_file_is_refused_and_overlapping_lines_are_duplicates(client, asession, db):
    acct = _account(db)
    march = _csv(
        "2026-04-01,Fee,,-5.00,",
        "2026-04-02,Transfer in,,40.00,",
        "2026-04-02,Transfer in,,40.00,",  # two real identical transfers in one day
    )
    await _import(asession, acct, march)
    assert [r[0] for r in db("SELECT status FROM bank_statement_lines")] == ["unmatched"] * 3

    with pytest.raises(AppError) as e:
        await recon.import_statement(
            asession, bank_account_id=acct, file_name="again.csv", data=march, actor_id=None
        )
    assert e.value.code == "STATEMENT_ALREADY_IMPORTED"
    await asession.rollback()

    # the next export repeats the 2nd of April (one of its two transfers) and adds new lines
    april = _csv(
        "2026-04-02,Transfer in,,40.00,",
        "2026-04-03,Transfer in,,40.00,",
        "2026-04-03,Card refund,,12.00,",
    )
    await _import(asession, acct, april, name="april.csv", only_money_in=True)
    rows = db(
        "SELECT l.booked_on, l.status, l.duplicate_of IS NOT NULL FROM bank_statement_lines l "
        "JOIN bank_statement_imports i ON i.id = l.import_id WHERE i.file_name = 'april.csv' "
        "ORDER BY l.row_no"
    )
    assert rows == [
        (dt.date(2026, 4, 2), "duplicate", True),
        (dt.date(2026, 4, 3), "unmatched", False),
        (dt.date(2026, 4, 3), "unmatched", False),
    ]


@pytest.mark.asyncio
async def test_excluded_and_reversed_lines(client, asession, db):
    await _register(client, "br5@b.com")
    actor = uuid.UUID(str(_uid(db, "br5@b.com")))
    acct = _account(db)
    await _import(
        asession,
        acct,
        _csv(
            "2026-04-01,Bank charges,,-5.00,",
            "2026-04-02,Wrong transfer,,60.00,",
            "2026-04-03,Wrong transfer returned,,-60.00,",
        ),
    )
    ids = {r[1]: r[0] for r in db("SELECT id, description FROM bank_statement_lines")}

    with pytest.raises(AppError) as e:
        await recon.exclude_line(asession, line_id=ids["Bank charges"], actor_id=actor, note="")
    assert e.value.code == "NOTE_REQUIRED"
    await recon.exclude_line(
        asession, line_id=ids["Bank charges"], actor_id=actor, note="monthly fee"
    )
    with pytest.raises(AppError) as e:
        await recon.mark_reversed(
            asession,
            line_id=ids["Wrong transfer"],
            other_line_id=ids["Bank charges"],
            actor_id=actor,
        )
    assert e.value.code == "INVALID_TRANSITION"  # the charge is no longer open
    await recon.mark_reversed(
        asession,
        line_id=ids["Wrong transfer"],
        other_line_id=ids["Wrong transfer returned"],
        actor_id=actor,
    )
    await asession.commit()
    assert {k: v[0] for k, v in _lines(db).items()} == {
        "Bank charges": "excluded",
        "Wrong transfer": "reversed",
        "Wrong transfer returned": "reversed",
    }

    # reopening one side of a reversal reopens both
    await recon.reopen_line(asession, line_id=ids["Wrong transfer returned"], actor_id=actor)
    await asession.commit()
    assert (
        db(
            "SELECT count(*) FROM bank_statement_lines WHERE status='unmatched' "
            "AND reversal_of IS NULL"
        )[0][0]
        == 2
    )


@pytest.mark.asyncio
async def test_a_row_that_cannot_be_read_stops_the_whole_import(client, asession, db):
    acct = _account(db)
    with pytest.raises(AppError) as e:
        await recon.import_statement(
            asession,
            bank_account_id=acct,
            file_name="bad.csv",
            data=_csv("2026-04-01,Ok,,10.00,", "2026-04-02,Broken,,ten,"),
            actor_id=None,
        )
    assert e.value.code == "STATEMENT_UNREADABLE" and e.value.details == {"rows": [5]}
    await asession.rollback()
    assert db("SELECT count(*) FROM bank_statement_lines")[0][0] == 0


@pytest.mark.asyncio
async def test_an_excel_statement_with_debit_and_credit_columns(client, asession, db):
    from openpyxl import Workbook

    await _register(client, "br7@b.com")
    uid = _uid(db, "br7@b.com")
    acct = _account(db)
    wd = _withdrawal(db, uid, 1250, ref="WD-AAAA11", transfer_ref="FT2604099")
    wb = Workbook()
    ws = wb.active
    ws.append(["Account statement"])
    ws.append(["التاريخ", "البيان", "مدين", "دائن", "الرصيد"])
    ws.append([dt.datetime(2026, 4, 9), "حوالة صادرة FT2604099", 1250, None, 100])
    ws.append([dt.datetime(2026, 4, 9), "عمولة", 2.5, None, 97.5])
    buf = io.BytesIO()
    wb.save(buf)

    imp = await _import(asession, acct, buf.getvalue(), name="statement.xlsx")
    assert imp.file_format == "xlsx" and imp.columns["debit"] == "مدين"
    lines = _lines(db)
    assert lines["حوالة صادرة FT2604099"] == ("matched", wd, "reference")
    assert lines["عمولة"] == ("unmatched", None, None)
    assert db("SELECT amount FROM bank_statement_lines ORDER BY row_no") == [
        (D("-1250.00"),),
        (D("-2.50"),),
    ]


@pytest.mark.asyncio
async def test_a_match_needs_this_account_usd_and_a_whole_reference(client, asession, db):
    await _register(client, "br8@b.com")
    uid = _uid(db, "br8@b.com")
    usd = _account(db)
    other = _account(db)
    eur = _account(db)
    db("UPDATE platform_bank_accounts SET currency='EUR' WHERE id=:i", i=str(eur))
    # sent to the other account: never matched here, even with its reference on the line
    elsewhere = _claim(db, uid, 300, reference="KX7731", sender="Mona Adel")
    db(
        "UPDATE payments SET raw_payload = raw_payload || CAST(:p AS jsonb) WHERE id=:i",
        p=json.dumps({"platform_account_id": str(other)}),
        i=elsewhere,
    )
    # a short reference inside a longer number is not a reference
    _claim(db, uid, 410, reference="260409")
    # the line carries another open claim's reference: it is that claim's money (of another
    # amount), so it is not given to this one by amount and name
    _claim(db, uid, 520, reference="ABC999", sender="Mona Adel")
    _claim(db, uid, 999, reference="DEF111")

    rows = (
        "2026-04-10,Transfer Mona Adel KX7731,,300.00,",
        "2026-04-10,Transfer FT2604099,,410.00,",
        "2026-04-10,Transfer Mona Adel,DEF111,520.00,",
    )
    await _import(asession, usd, _csv(*rows), only_money_in=True)
    assert {v[0] for v in _lines(db).values()} == {"unmatched"}

    # the same 300 on a EUR account: amounts are not compared across currencies
    db(
        "UPDATE payments SET raw_payload = raw_payload - 'platform_account_id' WHERE id=:i",
        i=elsewhere,
    )
    await _import(asession, eur, _csv(rows[0]), name="eur.csv", only_money_in=True)
    assert (
        db(
            "SELECT count(*) FROM bank_statement_lines "
            "WHERE bank_account_id=:a AND status='matched'",
            a=str(eur),
        )[0][0]
        == 0
    )
    # ...while on the USD account it now matches by its reference
    assert await recon.auto_match(asession, bank_account_id=usd) == 1
    await asession.commit()
    assert db(
        "SELECT status FROM bank_statement_lines WHERE bank_account_id=:a AND amount=300",
        a=str(usd),
    ) == [("matched",)]


@pytest.mark.asyncio
async def test_a_match_staff_undid_is_not_made_again_automatically(client, asession, db):
    await _register(client, "br9@b.com")
    uid = _uid(db, "br9@b.com")
    acct = _account(db)
    _claim(db, uid, 640, reference="QW45678")
    await _import(asession, acct, _csv("2026-04-10,ref QW45678,,640.00,"), only_money_in=True)
    (line,) = db("SELECT id FROM bank_statement_lines")[0]
    assert _lines(db)["ref QW45678"][0] == "matched"

    actor = uuid.UUID(str(uid))
    await recon.unmatch_line(asession, line_id=line, actor_id=actor, reason="not this member")
    assert await recon.auto_match(asession, bank_account_id=acct) == 0
    await asession.commit()
    assert _lines(db)["ref QW45678"][0] == "unmatched"


@pytest.mark.asyncio
async def test_reopening_records_what_the_line_was(client, asession, db):
    await _register(client, "br10@b.com")
    actor = uuid.UUID(str(_uid(db, "br10@b.com")))
    acct = _account(db)
    await _import(asession, acct, _csv("2026-04-01,Bank charges,,-5.00,"))
    (line,) = db("SELECT id FROM bank_statement_lines")[0]
    await recon.exclude_line(asession, line_id=line, actor_id=actor, note="monthly fee")
    await recon.reopen_line(asession, line_id=line, actor_id=actor)
    await asession.commit()
    before, after = db(
        "SELECT before, after FROM audit_log WHERE action='bank_statement.line.reopened'"
    )[0]
    assert before["status"] == "excluded" and before["note"] == "monthly fee"
    assert after["status"] == "unmatched"


def _parse(text: str, **kw):
    from app.services.bank_statement_parser import parse_statement

    return parse_statement(text.encode(), "s.csv", **kw)


@pytest.mark.parametrize(
    ("cell", "amount"),
    [
        ("USD -100.00", "-100.00"),
        ("$-100.00", "-100.00"),
        ("−100.00", "-100.00"),
        ("100.00 DR", "-100.00"),
        ("100.00 CR", "100.00"),
        ("(50.00)", "-50.00"),
        ("100-", "-100.00"),
        ("1.234,56", "1234.56"),
        ("1,234.56", "1234.56"),
    ],
)
def test_signs_and_separators_are_read_as_written(cell, amount):
    (line,) = _parse(f'Date,Amount\n2026-04-01,"{cell}"\n2026-04-02,-1\n').lines[:1]
    assert str(line.amount) == amount


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("Date,Amount\n2026-04-01,1e5\n", "STATEMENT_UNREADABLE"),
        # only one side of a debit/credit statement: its other side would be lost
        (
            "Date,Credit,Montant debit\n2026-04-01,10,\n2026-04-02,,5\n",
            "STATEMENT_COLUMNS_NOT_FOUND",
        ),
        # every amount positive and nothing says which are money out
        ("Date,Amount\n2026-04-01,10\n", "STATEMENT_SIGN_UNCLEAR"),
        # a stray quote or an unquoted thousands comma shifts the cells
        ('Date,Desc,Amount\n2026-04-01,"a 12"" b,5\n2026-04-02,c,-9\n', "STATEMENT_UNREADABLE"),
        ("Date,Desc,Amount\n2026-04-01,a,1,500.00\n", "STATEMENT_UNREADABLE"),
        # ... also when the swallowed rows do not start with a date, or the shift lands in a
        # column with no name
        (
            'Ref,Date,Desc,Amount\nA1,2026-04-08,x,1\nA2,2026-04-09,"y,-900\nA3,2026-04-10,z,-5\n',
            "STATEMENT_UNREADABLE",
        ),
        (
            'Date,Desc,Amount\n08 Apr 2026,x,1\n09 Apr 2026,"y,-900\n10 Apr 2026,z,-5\n',
            "STATEMENT_UNREADABLE",
        ),
        ("Date,Desc,Amount,\n2026-04-01,a,-5,\n2026-04-02,b,1,500.00\n", "STATEMENT_UNREADABLE"),
        # 04/10 could be either order, and nothing in the file tells
        ("Date,Amount\n04/10/2026,-1\n05/09/2026,2\n", "DATE_ORDER_UNCLEAR"),
        ("Date,Amount\n2099-01-01,-1\n", "STATEMENT_UNREADABLE"),
        ("Date,Amount,Dr/Cr\n2026-04-01,10,Transfer\n", "STATEMENT_UNREADABLE"),
    ],
)
def test_a_file_that_could_be_misread_is_refused(text, code):
    with pytest.raises(AppError) as e:
        _parse(text)
    assert e.value.code == code


def test_debit_credit_words_dates_and_skipped_rows():
    st = _parse("Date,Amount,Type\n2026-04-01,10,DR\n2026-04-02,5,CR\n")
    assert [str(x.amount) for x in st.lines] == ["-10.00", "5.00"]
    # a "Type" column holding other words is not taken for the debit/credit side
    st = _parse("Date,Amount,Type\n2026-04-01,10,Transfer\n2026-04-02,-5,Card\n")
    assert "direction" in st.columns and [str(x.amount) for x in st.lines] == ["10.00", "-5.00"]
    # a negative credit is money out; a debit is money out with or without its minus
    st = _parse("Date,Debit,Credit\n2026-04-01,,-50\n2026-04-02,-5,\n2026-04-03,7,\n")
    assert [str(x.amount) for x in st.lines] == ["-50.00", "-5.00", "-7.00"]
    st = _parse("Date,Amount\n04/10/2026,-1\n", date_order="mdy")
    assert st.lines[0].booked_on == dt.date(2026, 4, 10)
    st = _parse("Date,Desc,Amount,Balance\n2026-04-01,Opening balance,,100\n2026-04-02,x,-5,95\n")
    assert st.skipped_rows == [2] and len(st.lines) == 1
    # a page footer is not a money line and does not stop the import
    st = _parse("Date,Amount\n2026-04-01,-5\nPage 1 of 2,\nPeriod 01/04/2026 - 30/04/2026,\n")
    assert [str(x.amount) for x in st.lines] == ["-5.00"]


@pytest.mark.asyncio
async def test_the_bank_s_own_reference_does_not_block_a_match_by_amount_and_name(
    client, asession, db
):
    await _register(client, "br11@b.com")
    uid = _uid(db, "br11@b.com")
    acct = _account(db)
    claim = _claim(db, uid, 260, reference="MY55511", sender="Mona Adel")
    await _import(
        asession,
        acct,
        _csv("2026-04-10,Incoming Mona Adel,FT260410777,260.00,"),
        only_money_in=True,
    )
    assert _lines(db)["Incoming Mona Adel"] == ("matched", claim, "amount_date")


def test_an_empty_or_contradicting_debit_credit_word_is_never_guessed():
    # an empty Type column is not a debit/credit column: the sign check still runs
    with pytest.raises(AppError) as e:
        _parse("Date,Description,Amount,Type\n2026-04-01,a,500,\n2026-04-02,b,20,\n")
    assert e.value.code == "STATEMENT_SIGN_UNCLEAR"
    # an explicit Dr/Cr column with an empty cell on an unsigned amount
    with pytest.raises(AppError) as e:
        _parse("Date,Amount,Dr/Cr\n2026-04-01,500,DR\n2026-04-02,20,\n")
    assert e.value.details == {"rows": [3]}
    # a minus on a line the bank calls a credit
    with pytest.raises(AppError) as e:
        _parse("Date,Amount,Type\n2026-04-01,-50,C\n2026-04-02,5,D\n")
    assert e.value.details == {"rows": [2]}


def test_real_layouts_are_read():
    # labels in the date column (opening / closing balance) are skipped, not errors
    st = _parse(
        "Date,Description,Amount,Balance\nOpening balance,,,1000\n"
        "2026-04-10,a,-5,995\nClosing balance,,,995\n"
    )
    assert [x.row_no for x in st.lines] == [3] and st.skipped_rows == []
    # a description on two lines
    st = _parse('Date,Description,Amount\n2026-04-10,"Transfer\nRef ABC123",-5\n')
    assert st.lines[0].description == "Transfer\nRef ABC123"
    # a column with no header name keeps its text
    st = _parse("Date,Description,Amount,\n2026-04-10,a,-5,note\n")
    assert st.lines[0].raw["column 4"] == "note"
    # ...but a number past the last column means the cells moved
    with pytest.raises(AppError):
        _parse("Date,Description,Amount\n2026-04-10,a,1,500.00\n")
    # a word that is not a currency is not dropped from an amount
    with pytest.raises(AppError):
        _parse("Date,Amount\n2026-04-10,100 OUT\n2026-04-11,-1\n")
