"""Read a bank statement file (CSV or Excel) into signed lines (Control Center DF-07).

Banks lay out their exports differently, so the columns are found by their header (English,
Arabic or French names), or named by staff with ``columns`` ({field: header}). A statement
either has one signed ``amount`` column (optionally with a debit/credit ``direction`` column)
or separate ``credit`` and ``debit`` columns.

A row that has a date and an amount becomes a line; empty rows, titles and balance-only rows
are skipped. A row whose date or amount cannot be read stops the import with its row number:
a statement must never lose a money line quietly.

Dates such as 03/04/2026 are read day-first unless the file itself shows month-first (a
second part above 12); a file that shows both is refused.
"""

from __future__ import annotations

import csv
import dataclasses
import datetime as dt
import decimal
import io
import re
import unicodedata
import zipfile
from collections.abc import Iterator

from app.core.errors import AppError

FIELDS = (
    "date",
    "amount",
    "credit",
    "debit",
    "direction",
    "description",
    "reference",
    "counterparty",
    "balance",
)

# Normalised header names, most specific first (booking date wins over value date).
_ALIASES: dict[str, tuple[str, ...]] = {
    "date": (
        "booking date",
        "booked date",
        "posting date",
        "post date",
        "transaction date",
        "trans date",
        "date",
        "value date",
        "تاريخ العملية",
        "تاريخ الحركة",
        "تاريخ القيد",
        "التاريخ",
        "تاريخ",
        "date operation",
        "date d operation",
        "date comptable",
        "date valeur",
    ),
    "amount": ("amount", "transaction amount", "المبلغ", "القيمة", "montant"),
    "credit": (
        "credit",
        "credit amount",
        "credits",
        "deposit",
        "deposits",
        "money in",
        "paid in",
        "دائن",
        "إيداع",
        "ايداع",
        "credit eur",
    ),
    "debit": (
        "debit",
        "debit amount",
        "debits",
        "withdrawal",
        "withdrawals",
        "money out",
        "paid out",
        "مدين",
        "سحب",
    ),
    "direction": (
        "dr cr",
        "cr dr",
        "d c",
        "c d",
        "debit credit",
        "credit debit",
        "credit debit indicator",
        "dr cr indicator",
        "direction",
        "sens",
        "type",
        "transaction type",
        "indicator",
        "نوع الحركة",
        "النوع",
    ),
    "description": (
        "description",
        "details",
        "transaction details",
        "narrative",
        "particulars",
        "memo",
        "البيان",
        "الوصف",
        "التفاصيل",
        "libelle",
        "libelle operation",
    ),
    "reference": (
        "reference",
        "ref",
        "ref no",
        "reference no",
        "reference number",
        "transaction reference",
        "transaction id",
        "المرجع",
        "رقم المرجع",
        "الرقم المرجعي",
        "reference operation",
    ),
    "counterparty": (
        "counterparty",
        "beneficiary",
        "payer",
        "remitter",
        "sender",
        "name",
        "counterparty name",
        "الاسم",
        "المستفيد",
        "المحول",
        "contrepartie",
        "beneficiaire",
    ),
    "balance": ("balance", "running balance", "الرصيد", "solde"),
}

_DEBIT_WORDS_RAW = ("d", "dr", "debit", "withdrawal", "out", "مدين", "سحب", "débit")
_CREDIT_WORDS_RAW = ("c", "cr", "credit", "deposit", "in", "دائن", "إيداع", "crédit")

_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹٫٬", "01234567890123456789.,")
_CENTS = decimal.Decimal("0.01")
_HEADER_SCAN_ROWS = 30
MAX_ROWS = 50_000
MAX_COLUMNS = 60
MAX_UNPACKED = 100 * 1024 * 1024  # an xlsx is a zip: its content, not its file, is the limit
# names that may hold something else (a transfer type): only used when every word is known
_LOOSE_DIRECTION = frozenset({"type", "transaction type", "indicator", "النوع", "نوع الحركة"})
_MAX_ERRORS_SHOWN = 10

_MONTHS = {
    m: i
    for i, names in enumerate(
        (
            ("jan", "janv", "january", "janvier"),
            ("feb", "fev", "february", "fevrier"),
            ("mar", "mars", "march"),
            ("apr", "avr", "april", "avril"),
            ("may", "mai"),
            ("jun", "juin", "june"),
            ("jul", "juil", "july", "juillet"),
            ("aug", "aou", "august", "aout"),
            ("sep", "sept", "september", "septembre"),
            ("oct", "october", "octobre"),
            ("nov", "november", "novembre"),
            ("dec", "december", "decembre"),
        ),
        start=1,
    )
    for m in names
}


@dataclasses.dataclass(frozen=True)
class ParsedLine:
    row_no: int
    booked_on: dt.date
    amount: decimal.Decimal
    description: str | None
    reference: str | None
    counterparty: str | None
    balance_after: decimal.Decimal | None
    raw: dict[str, str]


@dataclasses.dataclass(frozen=True)
class ParsedStatement:
    file_format: str
    columns: dict[str, str]  # field -> header as written in the file
    lines: list[ParsedLine]
    skipped_rows: list[int]  # dated rows with no amount (opening balance, totals)


def _plain(text: object) -> str:
    """Lower-case, accents and Arabic marks dropped, punctuation to spaces."""
    s = unicodedata.normalize("NFKD", str(text or "")).translate(_DIGITS)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = re.sub(r"\(.*?\)", " ", s.lower())
    s = re.sub(r"[^\w]+", " ", s)
    return " ".join(s.split())


_DEBIT_WORDS = frozenset(_plain(w) for w in _DEBIT_WORDS_RAW)
_CREDIT_WORDS = frozenset(_plain(w) for w in _CREDIT_WORDS_RAW)


def _cell_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, dt.datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, dt.date):
        return value.isoformat()
    return str(value).replace("\x00", "").strip()


# --------------------------------------------------------------------------- reading the file


def file_format_of(file_name: str, data: bytes) -> str:
    name = file_name.lower()
    if name.endswith((".xlsx", ".xlsm")):
        return "xlsx"
    if name.endswith((".csv", ".txt")):
        return "csv"
    if name.endswith(".xls"):
        raise AppError(
            "UNSUPPORTED_FORMAT",
            "Old Excel files (.xls) cannot be read. Save the statement as .xlsx or CSV.",
            status_code=422,
        )
    if data[:2] == b"PK":
        return "xlsx"
    return "csv"


def _decode(data: bytes) -> str:
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16")
    for encoding in ("utf-8-sig", "cp1256"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")  # pragma: no cover - cp1256 decodes nearly everything


def _csv_tables(data: bytes) -> Iterator[Iterator[list[object]]]:
    """The file read with each usual separator, the sniffed one first: title lines above the
    header can mislead the sniffer, so the header search decides which reading is right."""
    text = _decode(data).replace("\x00", "")  # Postgres text holds no NUL, and csv refuses it
    order = [",", ";", "\t", "|"]
    try:
        sniffed = csv.Sniffer().sniff(text[:4096], delimiters="".join(order)).delimiter
        order.remove(sniffed)
        order.insert(0, sniffed)
    except csv.Error:
        pass
    for d in order:
        yield (list(r) for r in csv.reader(io.StringIO(text), delimiter=d))


def _xlsx_sheets(data: bytes) -> Iterator[Iterator[list[object]]]:
    from openpyxl import load_workbook

    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            unpacked = sum(i.file_size for i in z.infolist())
    except zipfile.BadZipFile as exc:
        raise AppError(
            "STATEMENT_UNREADABLE", "The Excel file could not be opened.", status_code=422
        ) from exc
    if unpacked > MAX_UNPACKED:
        raise AppError(
            "STATEMENT_UNREADABLE",
            "The Excel file is too large once opened. Save it as CSV.",
            status_code=422,
        )
    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:  # noqa: BLE001 - any unreadable workbook is the same answer
        raise AppError(
            "STATEMENT_UNREADABLE", "The Excel file could not be opened.", status_code=422
        ) from exc
    try:
        for ws in wb.worksheets:
            yield (list(r[:MAX_COLUMNS]) for r in ws.iter_rows(values_only=True))
    finally:
        wb.close()


# --------------------------------------------------------------------------- columns


def _find_columns(header: list[object], wanted: dict[str, str] | None) -> dict[str, int] | None:
    names = [_plain(h) for h in header]
    found: dict[str, int] = {}
    if wanted:
        for field, label in wanted.items():
            if field not in FIELDS:
                raise AppError(
                    "INVALID_COLUMNS", f"Unknown statement field: {field}.", status_code=422
                )
            target = _plain(label)
            if target in names:
                found[field] = names.index(target)
    for field in FIELDS:
        if field in found:
            continue
        for alias in _ALIASES[field]:
            alias_plain = _plain(alias)
            hits = [i for i, n in enumerate(names) if n == alias_plain and i not in found.values()]
            if hits:
                found[field] = hits[0]
                break
    if wanted and any(field not in found for field in wanted):
        return None
    if "date" not in found:
        return None
    if "amount" in found:
        found.pop("credit", None)
        found.pop("debit", None)
    elif not ("credit" in found and "debit" in found):
        # one side alone would drop every line of the other side
        return None
    return found


# --------------------------------------------------------------------------- values

_MINUS = str.maketrans({c: "-" for c in "−‐‑‒–—―﹣－"})
_SIDE = re.compile(r"^(.*?)[\s.]*\b(dr|cr|d|c)\.?$", re.IGNORECASE)
_CODES = "USD|EUR|GBP|AED|SAR|EGP|KWD|QAR|BHD|OMR|JOD|CHF|TRY|MAD|CAD|AUD|JPY|CNY"
_CURRENCY = re.compile(
    rf"^(?:(?:{_CODES})\b|US\$|[$€£¥])\s*|\s*(?:\b(?:{_CODES})|US\$|[$€£¥])$", re.IGNORECASE
)
_NUMBER = re.compile(r"^[\d.,'\s  ]+$")


def parse_amount(value: object, *, strict: bool = True) -> decimal.Decimal | None:
    """A money cell as Decimal (None when empty). Anything that is not clearly a number (a
    word left over, more than two decimals) is refused, never guessed: a sign or a digit read
    the wrong way would turn a payment out into money in."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float, decimal.Decimal)):
        exact = decimal.Decimal(str(value))
        # a float's binary noise (30.000000000000004) is not a third decimal
        if exact.quantize(decimal.Decimal("0.000001")) != exact.quantize(_CENTS):
            raise ValueError(f"more than two decimals: {value!r}")
        return exact.quantize(_CENTS, rounding=decimal.ROUND_HALF_UP)
    s = str(value).strip().translate(_DIGITS).translate(_MINUS)
    if not s:
        return None
    negative = False
    side = _SIDE.match(s)
    if side and re.search(r"\d", side.group(1)):
        negative = side.group(2).lower().startswith("d")
        s = side.group(1).strip()
    if s.startswith("(") and s.endswith(")"):
        negative, s = True, s[1:-1].strip()
    if s.endswith("-"):
        negative, s = True, s[:-1].strip()
    # a currency before or after the number, and a sign on either side of it
    for _ in range(2):
        s = s.lstrip("+").strip()
        if s.startswith("-"):
            negative, s = True, s[1:].strip()
        s = _CURRENCY.sub("", s, count=1).strip()
    if not s:
        if not strict:
            return None
        raise ValueError(f"not an amount: {value!r}")
    if not _NUMBER.match(s) or not re.search(r"\d", s):
        if not strict:
            return None
        raise ValueError(f"not an amount: {value!r}")
    s = re.sub(r"['\s  ]", "", s)
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        head, _, tail = s.rpartition(",")
        if s.count(",") == 1 and len(tail) in (1, 2):
            s = f"{head}.{tail}"
        else:
            s = s.replace(",", "")
    elif s.count(".") > 1:
        s = s.replace(".", "")
    amount = decimal.Decimal(s)
    if amount != amount.quantize(_CENTS):
        raise ValueError(f"more than two decimals: {value!r}")
    amount = amount.quantize(_CENTS)
    return -amount if negative else amount


_ISO = re.compile(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})$")
_NUMERIC = re.compile(r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})$")
_NAMED = re.compile(r"^(\d{1,2})[\s\-/]+([a-z]+)\.?[\s\-/,]+(\d{2,4})$")
# a line break followed by what starts a statement row: a date
_SWALLOWED = re.compile(r"\n\s*\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}")


def _year(text: str) -> int:
    y = int(text)
    return y + 2000 if y < 100 else y


def _date_text(value: object) -> str:
    s = _cell_text(value).translate(_DIGITS)
    s = re.split(r"[T\s](?=\d{1,2}:\d{2})", s)[0].strip()  # drop a time part
    return s


def _day_first(values: list[object], date_order: str | None) -> bool:
    """dd/mm or mm/dd for the whole file: what staff said, else what the file shows. A file
    whose dates could be read both ways, with nothing to tell, is refused."""
    first_big = second_big = ambiguous = False
    for v in values:
        if isinstance(v, (dt.date, dt.datetime)):
            continue
        m = _NUMERIC.match(_date_text(v))
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            first_big |= a > 12
            second_big |= b > 12
            ambiguous |= a != b and a <= 12 and b <= 12
    if date_order is not None:
        if date_order not in ("dmy", "mdy"):
            raise AppError("INVALID_DATE_ORDER", "date_order is dmy or mdy.", status_code=422)
        if (date_order == "dmy" and second_big) or (date_order == "mdy" and first_big):
            raise AppError(
                "DATE_ORDER_MISMATCH",
                "The dates in this statement are not in the order given.",
                status_code=422,
            )
        return date_order == "dmy"
    if first_big and second_big:
        raise AppError(
            "STATEMENT_UNREADABLE",
            "The dates in this statement are written in two different orders.",
            status_code=422,
        )
    if ambiguous and not (first_big or second_big):
        raise AppError(
            "DATE_ORDER_UNCLEAR",
            "The dates could be day/month or month/day. Say which (dmy or mdy).",
            status_code=422,
        )
    return not second_big


def parse_date(value: object, *, day_first: bool = True) -> dt.date | None:
    if value is None:
        return None
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    s = _date_text(value)
    if not s:
        return None
    m = _ISO.match(s)
    if m:
        return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = _NUMERIC.match(s)
    if m:
        a, b, y = int(m.group(1)), int(m.group(2)), _year(m.group(3))
        day, month = (a, b) if day_first else (b, a)
        return dt.date(y, month, day)
    m = _NAMED.match(s.lower())
    if m and _plain(m.group(2)) in _MONTHS:
        return dt.date(_year(m.group(3)), _MONTHS[_plain(m.group(2))], int(m.group(1)))
    raise ValueError(f"not a date: {value!r}")


def _is_number(value: object) -> bool:
    try:
        return parse_amount(value) is not None
    except (ValueError, decimal.InvalidOperation):
        return False


def _direction(value: object) -> int | None:
    """+1 / -1 for a known word, 0 for an empty cell, None for a word we do not know."""
    word = _plain(value)
    if not word:
        return 0
    if word in _DEBIT_WORDS:
        return -1
    if word in _CREDIT_WORDS:
        return 1
    return None


# --------------------------------------------------------------------------- the statement


def _lines_from(
    rows: list[list[object]],
    header_at: int,
    cols: dict[str, int],
    *,
    fmt: str,
    date_order: str | None,
    only_money_in: bool,
) -> tuple[list[ParsedLine], list[int]]:
    header = [_cell_text(h) for h in rows[header_at]]
    width = len(header)

    def cell(row: list[object], field: str) -> object:
        i = cols.get(field)
        return row[i] if i is not None and i < len(row) else None

    body = [
        (row_no, row)
        for row_no, row in enumerate(rows[header_at + 1 :], start=header_at + 2)
        if any(_cell_text(c) for c in row)
    ]
    if len(body) > MAX_ROWS:
        raise AppError(
            "STATEMENT_TOO_LONG",
            f"A statement can have up to {MAX_ROWS} rows. Split it by period.",
            status_code=413,
        )
    day_first = _day_first([cell(r, "date") for _, r in body], date_order)

    # A column found by a loose name ("type") only counts as the debit/credit side when every
    # word in it is one we know; an explicit one makes an unknown word a row error.
    direction = "direction" in cols
    if direction and _plain(header[cols["direction"]]) in _LOOSE_DIRECTION:
        words = [_direction(cell(r, "direction")) for _, r in body]
        direction = all(w is not None for w in words) and any(words)

    lines: list[ParsedLine] = []
    errors: list[int] = []
    skipped: list[int] = []
    today = dt.date.today()
    for row_no, row in body:
        raw_date = cell(row, "date")
        try:
            # a number pushed past the last column (an unquoted thousands separator), or a cell
            # that swallowed the next row (a stray quote): the cells are out of line
            if any(re.search(r"\d", _cell_text(c)) for c in row[width:]):
                raise ValueError("cells out of line (a stray separator)")
            # an amount in a column with no name is where a shifted number lands
            if fmt == "csv" and any(
                not header[i] and _is_number(c) for i, c in enumerate(row[:width])
            ):
                raise ValueError("cells out of line (a number in a column with no name)")
            if fmt == "csv" and any(_SWALLOWED.search(_cell_text(c)) for c in row[:width]):
                raise ValueError("cells out of line (a stray quote)")
            if "amount" in cols:
                amount = parse_amount(cell(row, "amount"))
                if amount and direction:
                    sign = _direction(cell(row, "direction"))
                    if sign is None:
                        raise ValueError("unknown debit/credit word")
                    if sign == 0 and amount > 0:
                        raise ValueError("no debit/credit word on an unsigned amount")
                    if sign > 0 and amount < 0:
                        raise ValueError("a minus on a line the bank calls a credit")
                    if sign < 0:
                        amount = -abs(amount)
            else:
                credit = parse_amount(cell(row, "credit"))
                debit = parse_amount(cell(row, "debit"))
                if credit and debit:
                    raise ValueError("both credit and debit")
                # a credit as written (a negative one is money out); a debit is money out
                # whether or not the bank writes its minus
                amount = credit if credit else (-abs(debit) if debit else None)
            if not amount:
                # a row that swallowed the rows after it (a stray quote) ends with no amount:
                # an error, never a quiet skip
                if fmt == "csv" and any("\n" in _cell_text(c) for c in row):
                    raise ValueError("cells out of line (a stray quote)")
                # an opening balance, a total, a page footer: listed when dated, never an error
                try:
                    if parse_date(raw_date, day_first=day_first) is not None:
                        skipped.append(row_no)
                except ValueError:
                    pass
                continue
            booked_on = parse_date(raw_date, day_first=day_first)
            if booked_on is None or booked_on > today + dt.timedelta(days=1):
                raise ValueError("no date, or a date in the future")
            balance = parse_amount(cell(row, "balance"), strict=False)
        except (ValueError, decimal.InvalidOperation):
            errors.append(row_no)
            continue

        def text(field: str, _row: list[object] = row) -> str | None:
            return _cell_text(cell(_row, field)) or None

        lines.append(
            ParsedLine(
                row_no=row_no,
                booked_on=booked_on,
                amount=amount,
                description=text("description"),
                reference=text("reference"),
                counterparty=text("counterparty"),
                balance_after=balance,
                raw={
                    (header[i] or f"column {i + 1}"): _cell_text(v)
                    for i, v in enumerate(row)
                    if i < len(header) and _cell_text(v)
                },
            )
        )
    if errors:
        shown = ", ".join(str(n) for n in errors[:_MAX_ERRORS_SHOWN])
        more = len(errors) - _MAX_ERRORS_SHOWN
        raise AppError(
            "STATEMENT_UNREADABLE",
            f"Could not read row(s) {shown}"
            + (f" and {more} more" if more > 0 else "")
            + ". Nothing was imported.",
            status_code=422,
            details={"rows": errors},
        )
    unsigned = "amount" in cols and not direction
    if unsigned and lines and all(p.amount > 0 for p in lines) and not only_money_in:
        raise AppError(
            "STATEMENT_SIGN_UNCLEAR",
            "Every amount is positive and there is no debit/credit column. Name that column, "
            "or confirm the statement only has money in.",
            status_code=422,
        )
    return lines, skipped


def parse_statement(
    data: bytes,
    file_name: str,
    columns: dict[str, str] | None = None,
    *,
    date_order: str | None = None,
    only_money_in: bool = False,
) -> ParsedStatement:
    fmt = file_format_of(file_name, data)
    tables = _xlsx_sheets(data) if fmt == "xlsx" else _csv_tables(data)
    try:
        for table in tables:
            rows: list[list[object]] = []
            for row in table:
                rows.append(row)
                if len(rows) > MAX_ROWS + _HEADER_SCAN_ROWS:
                    break
            for at, row in enumerate(rows[:_HEADER_SCAN_ROWS]):
                cols = _find_columns(list(row), columns)
                if cols is None:
                    continue
                if len(rows) > MAX_ROWS + _HEADER_SCAN_ROWS:
                    raise AppError(
                        "STATEMENT_TOO_LONG",
                        f"A statement can have up to {MAX_ROWS} rows. Split it by period.",
                        status_code=413,
                    )
                header = [_cell_text(h) for h in row]
                lines, skipped = _lines_from(
                    rows, at, cols, fmt=fmt, date_order=date_order, only_money_in=only_money_in
                )
                return ParsedStatement(
                    file_format=fmt,
                    columns={field: header[i] for field, i in cols.items()},
                    lines=lines,
                    skipped_rows=skipped,
                )
    except csv.Error as exc:
        raise AppError(
            "STATEMENT_UNREADABLE", "The CSV file could not be read.", status_code=422
        ) from exc
    raise AppError(
        "STATEMENT_COLUMNS_NOT_FOUND",
        "Could not find the date and amount columns. Name them in the import "
        "(date, and amount or both credit and debit).",
        status_code=422,
    )
