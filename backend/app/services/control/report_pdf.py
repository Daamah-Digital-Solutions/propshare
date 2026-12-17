"""A Control Center list as a PDF (REQ-104): the same header block as the CSV and Excel files
(REQ-105), then the table, its column names again at the top of every page, and the page
number. Landscape A4; a long cell wraps over up to four lines and is cut with an ellipsis
after them (the full text is in the Excel or CSV file), the narrow columns kept whole; the
filters wrap over up to thirty lines.
Arabic values are joined and ordered for display (``doc_lang.visual``).
"""

from __future__ import annotations

import datetime as dt
import io
from collections.abc import Sequence
from typing import Any

from reportlab.lib.colors import Color
from reportlab.lib.pagesizes import A4, landscape
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfgen import canvas

from app.core.errors import AppError
from app.services.control import export
from app.services.doc_lang import _SANS, _SANS_BOLD, _SANS_SCALE, _register_fonts, visual

PDF_MAX = 20_000  # rows; a longer list is read in Excel or CSV
_W, _H = landscape(A4)
_M = 28.0  # page margin
_SIZE = 7.5
_ROW = 12.0
_INK = Color(0.12, 0.14, 0.16)
_MUTED = Color(0.42, 0.45, 0.5)
_LINE = Color(0.85, 0.87, 0.9)
_BAND = Color(0.95, 0.97, 0.96)
_GREEN = Color(0.06, 0.43, 0.30)
_FONT, _BOLD = "Helvetica", "Helvetica-Bold"


def _text(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "Yes" if v else "No"
    return str(v)


def _drawn(text: str, font: str, size: float) -> tuple[str, str, float]:
    """(what to draw, in which font, at which size). Arabic is joined and ordered; any text
    the standard fonts cannot draw (Greek, Cyrillic, Chinese …) goes in the bundled font."""
    drawn, real = visual(text, font)
    if real == font:
        try:
            text.encode("latin-1")
        except UnicodeEncodeError:
            _register_fonts()
            real = _SANS_BOLD if "Bold" in font else _SANS
    return drawn, real, size if real == font else size * _SANS_SCALE


def text_width(text: str, font: str, size: float) -> float:
    drawn, real, at = _drawn(text, font, size)
    return pdfmetrics.stringWidth(drawn, real, at)


def _say(c: canvas.Canvas, x: float, y: float, text: str, font: str, size: float) -> None:
    drawn, real, at = _drawn(text, font, size)
    c.setFont(real, at)
    c.drawString(x, y, drawn)


def _clip(text: str, font: str, size: float, width: float) -> str:
    if text_width(text, font, size) <= width:
        return text
    lo, hi = 0, len(text)
    while lo < hi:  # the longest start that fits with the ellipsis
        mid = (lo + hi + 1) // 2
        if text_width(text[:mid] + "…", font, size) <= width:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo] + "…"


def _widths(header: Sequence[str], rows: Sequence[Sequence[Any]], size: float) -> list[float]:
    """Each column as wide as its name or its longer values need (from the first 300 rows).
    When they do not all fit, the narrow columns (amounts, dates, codes) keep their width and
    only the widest ones share what is left, so a number is never cut for a long text beside
    it; when they fit, all are widened to the page."""
    sample = rows[:300]
    want = []
    for i, h in enumerate(header):
        longest = max(
            [text_width(h, _BOLD, size)]
            + [text_width(_text(r[i])[:60], _FONT, size) for r in sample if i < len(r)]
        )
        want.append(min(max(longest + 8, 28.0), 220.0))
    room = _W - 2 * _M
    if sum(want) <= room:
        scale = room / (sum(want) or 1)
        return [w * scale for w in want]
    out = list(want)
    rest = list(range(len(want)))
    while rest:
        share = room / len(rest)
        narrow = [i for i in rest if want[i] <= share]
        if not narrow:
            break
        room -= sum(want[i] for i in narrow)
        rest = [i for i in rest if i not in narrow]
    for i in rest:
        out[i] = room / len(rest)
    return out


# the head block's longest value (the filters): wrapped up to this many lines, so a long
# list of what is left out is cut only past them (it is whole in the Excel and CSV files)
_HEAD_LINES = 30
# a table cell: a long value wraps up to this many lines, the last one cut (whole in Excel)
_CELL_LINES = 4


def _wrap(text: str, font: str, size: float, width: float, most: int) -> list[str]:
    """The text in lines that fit ``width``, at most ``most`` of them (the last one cut)."""
    lines: list[str] = []
    line = ""
    words = text.split(" ")
    for k, word in enumerate(words):
        if len(lines) == most - 1:
            # the last line takes the rest, cut once (no measuring every word of a long text)
            line = " ".join([line, *words[k:]] if line else words[k:])
            break
        test = f"{line} {word}" if line else word
        if text_width(test, font, size) <= width or not line:
            line = test
        else:
            lines.append(line)
            line = word
    if line:
        lines.append(line)
    if len(lines) > most:
        lines = lines[: most - 1] + [_clip(" ".join(lines[most - 1 :]), font, size, width)]
    return [_clip(x, font, size, width) for x in lines]


def render(
    title: str,
    filters_text: str,
    at: dt.datetime,
    email: str,
    header: Sequence[str],
    rows: Sequence[Sequence[Any]],
) -> bytes:
    if len(rows) > PDF_MAX:
        raise AppError(
            "CC_EXPORT_TOO_LARGE",
            f"A PDF holds at most {PDF_MAX:,} rows. Take this list as Excel or CSV.",
            status_code=422,
        )
    size = _SIZE if len(header) <= 12 else 6.5
    widths = _widths(header, rows, size)
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(_W, _H))
    c.setTitle(f"{export.PLATFORM} — {title}")
    page = 0

    def columns_line(y: float) -> float:
        c.setFillColor(_GREEN)
        c.rect(_M, y - 3, _W - 2 * _M, _ROW + 1, stroke=0, fill=1)
        c.setFillColor(Color(1, 1, 1))
        x = _M
        for h, w in zip(header, widths, strict=True):
            _say(c, x + 3, y, _clip(h, _BOLD, size, w - 6), _BOLD, size)
            x += w
        c.setFillColor(_INK)
        return y - _ROW - 2

    def new_page() -> float:
        nonlocal page
        if page:
            c.showPage()
        page += 1
        c.setFillColor(_MUTED)
        c.setFont(_FONT, 7)
        c.drawString(_M, _M - 12, f"{export.PLATFORM} — {title}"[:140])
        c.drawRightString(_W - _M, _M - 12, f"Page {page}")
        y = _H - _M - 8
        if page == 1:
            block = export.head_block(title, filters_text, at, email, len(rows), header)
            c.setFillColor(_GREEN)
            _say(c, _M, y, block[0][0], _BOLD, 13)
            c.setFillColor(_INK)
            _say(c, _M, y - 16, _clip(_text(block[0][1]), _BOLD, 11, _W - 2 * _M), _BOLD, 11)
            y -= 34
            for label, value in block[1:]:
                c.setFillColor(_MUTED)
                _say(c, _M, y, label, _FONT, 8)
                c.setFillColor(_INK)
                # the filters say what the list holds and what it leaves out: wrapped, not cut
                for line in _wrap(_text(value), _FONT, 8, _W - 2 * _M - 90, _HEAD_LINES):
                    _say(c, _M + 90, y, line, _FONT, 8)
                    y -= 11
            y -= 8
        return columns_line(y)

    y = new_page()
    if not rows:
        c.setFillColor(_MUTED)
        _say(c, _M + 3, y, "No rows match these filters.", _FONT, size)
    step = size + 2  # a wrapped cell's next line
    for n, row in enumerate(rows):
        # a long value wraps in its cell, up to _CELL_LINES lines, and the row grows with it
        cells = [
            _wrap(_text(row[i]) if i < len(row) else "", _FONT, size, w - 6, _CELL_LINES)
            for i, w in enumerate(widths)
        ]
        extra = (max([len(x) for x in cells] + [1]) - 1) * step
        if y - extra < _M + 8:
            y = new_page()
        if n % 2:
            c.setFillColor(_BAND)
            c.rect(_M, y - 3 - extra, _W - 2 * _M, _ROW + extra, stroke=0, fill=1)
        c.setFillColor(_INK)
        x = _M
        for lines, w in zip(cells, widths, strict=True):
            for k, line in enumerate(lines):
                _say(c, x + 3, y - k * step, line, _FONT, size)
            x += w
        c.setStrokeColor(_LINE)
        c.setLineWidth(0.3)
        c.line(_M, y - 3 - extra, _W - _M, y - 3 - extra)
        y -= _ROW + extra
    c.save()
    return buf.getvalue()
