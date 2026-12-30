"""A spreadsheet as rows of text with some looks, for the document window of the office PC."""
from __future__ import annotations

import io
import logging
import re
import zipfile
from datetime import date

from .reading import Unreadable, extension, read_file
from .tables import show

log = logging.getLogger("agentco.grid")
KINDS = ("xlsx", "xlsm", "csv", "tsv")
MAX_SHEETS, MAX_ROWS, MAX_COLS = 20, 1000, 60
MAX_UNPACKED = 12 * 1024 * 1024  # a workbook takes many times this in memory
NOT_HERE = "This spreadsheet can't be shown here. Download it to open it on your own computer."


def can_grid(name: str) -> bool:
    return extension(name) in KINDS


def grid(name: str, data: bytes) -> dict:
    """{sheets: [{name, widths, rows, cut, head}]}. A cell is "" or {t: text, and if there is any: b, i, r (on the right), c (ink), f (behind it), s: [rows, columns]}.
    Widths are in letters. `head`: how many rows stay in sight. Raises Unreadable."""
    try:
        return _text(name, data) if extension(name) in ("csv", "tsv") else _excel(data)
    except Unreadable:
        raise
    except Exception as e:  # a damaged file raises all sorts of things
        log.info("Could not show %s", name, exc_info=True)
        raise Unreadable(NOT_HERE) from e


def _text(name: str, data: bytes) -> dict:
    rows = [line.split(" | ")[:MAX_COLS] for line in read_file(name, data)[0].split("\n")]
    wide = max(map(len, rows))
    widths = [max(8, min(50, max(len(r[i]) for r in rows[:MAX_ROWS] if i < len(r)) + 2)) for i in range(wide)]
    return {"sheets": [{"name": name.rsplit(".", 1)[0], "widths": widths, "rows": [[{"t": v} if v else "" for v in r] for r in rows[:MAX_ROWS]], "cut": len(rows) > MAX_ROWS, "head": 0}]}


def _ink(color) -> str:
    """A colour a cell was given itself. Those of a theme are left out."""
    rgb = getattr(color, "rgb", None) if color is not None and color.type == "rgb" else None
    return "#" + rgb[-6:].lower() if isinstance(rgb, str) and re.fullmatch(r"[0-9A-Fa-f]{6,8}", rgb) else ""


def _excel(data: bytes) -> dict:
    from openpyxl import load_workbook
    from openpyxl.utils import get_column_letter

    with zipfile.ZipFile(io.BytesIO(data)) as z:
        if sum(i.file_size for i in z.infolist()) > MAX_UNPACKED:
            raise Unreadable("This spreadsheet is too big to show here. Download it to open it on your own computer.")
    book, formulas = load_workbook(io.BytesIO(data), data_only=True), None
    unsure, sheets = b"<f>" in b"".join(_parts(data)), []
    for ws in [ws for ws in book.worksheets if ws.sheet_state == "visible"][:MAX_SHEETS]:
        last, wide = min(ws.max_row, MAX_ROWS), min(ws.max_column, MAX_COLS)
        spans = {(m.min_row, m.min_col): [min(m.max_row, last) - m.min_row + 1, min(m.max_col, wide) - m.min_col + 1] for m in ws.merged_cells.ranges if m.min_row <= last and m.min_col <= wide}
        covered = {(r, c) for (y, x), (h, w) in spans.items() for r in range(y, y + h) for c in range(x, x + w)} - set(spans)
        rows = []
        for row in ws.iter_rows(min_row=1, max_row=last, max_col=wide):
            out = []
            for cell in row:
                if (cell.row, cell.column) in covered:
                    out.append(None)  # under the cell that spreads over it
                    continue
                looks = {"t": show(cell.value, cell.number_format)}
                if cell.has_style:
                    fill = _ink(cell.fill.fgColor) if cell.fill.fill_type == "solid" else ""
                    looks |= {k: v for k, v in (("b", bool(cell.font.b)), ("i", bool(cell.font.i)), ("c", _ink(cell.font.color)), ("f", fill)) if v and v != "#000000"}
                side = cell.alignment.horizontal if cell.has_style else None
                if side in ("right", "center") or not side and isinstance(cell.value, (int, float, date)) and not isinstance(cell.value, bool):
                    looks["r"] = side or "right"
                if (span := spans.get((cell.row, cell.column))) and span != [1, 1]:
                    looks["s"] = span
                out.append(looks if looks != {"t": ""} else "")
            rows.append(out)
        if unsure and any(cell == "" for row in rows for cell in row):  # sums that no program has worked out yet: better the formula than nothing
            formulas = formulas or load_workbook(io.BytesIO(data))
            for y, row in enumerate(rows, 1):
                for x, cell in enumerate(row, 1):
                    if cell == "" and isinstance(v := formulas[ws.title].cell(y, x).value, str) and v.startswith("="):
                        row[x - 1] = {"t": v}
        for row in rows:
            while row and row[-1] == "":
                row.pop()
        while rows and not rows[-1]:
            rows.pop()
        widths = []
        for i in range(1, max(map(len, rows), default=0) + 1):
            d = ws.column_dimensions.get(get_column_letter(i))
            widths.append(round(max(3, min(80, d.width if d is not None and d.width else 9)), 1))
        head = int(m[1]) - 1 if (m := re.fullmatch(r"[A-Z]+(\d+)", str(ws.freeze_panes or ""))) else 0
        sheets.append({"name": ws.title, "widths": widths, "rows": rows, "cut": ws.max_row > last or ws.max_column > wide, "head": head, "logo": bool(ws._images)})
    if not sheets:
        raise Unreadable(NOT_HERE)
    return {"sheets": sheets}


def _parts(data: bytes) -> list[bytes]:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return [z.read(n) for n in z.namelist() if n.startswith("xl/worksheets/") and n.endswith(".xml")]


def picture(data: bytes, number: int) -> bytes | None:
    """The first picture on a tab, as PNG: the logo, in the files made here."""
    from openpyxl import load_workbook
    from PIL import Image

    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if sum(i.file_size for i in z.infolist()) > MAX_UNPACKED:
                return None
        ws = [ws for ws in load_workbook(io.BytesIO(data)).worksheets if ws.sheet_state == "visible"][number]
        with Image.open(io.BytesIO(ws._images[0]._data())) as img:
            if img.width * img.height > 20_000_000:
                return None
            img.thumbnail((1200, 600))
            out = io.BytesIO()
            img.convert("RGBA").save(out, "PNG")
            return out.getvalue()
    except Exception:
        log.info("No picture from this spreadsheet", exc_info=True)
        return None
