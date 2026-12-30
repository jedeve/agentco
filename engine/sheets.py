"""Excel files that characters can share.

Honesty rule: numbers about the company's real state (stats, history) are written by code from the
live database. The model only proposes *structure* and *estimates*: allocation shares (percentages that
code applies to the real figure, so they always add up exactly) and clearly labelled estimate tables."""
from __future__ import annotations

import io
import math
import re
import unicodedata

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .language import Translate, english

MAX_TABLES, MAX_ROWS, MAX_COLS, MAX_ITEMS = 2, 30, 8, 15
WHOLE = (12, 1000, 40)  # tables, rows and columns in a new version of a file that exists: nothing may get lost
HEAD = Font(bold=True, color="FFFFFF")
HEAD_FILL = PatternFill("solid", fgColor="305496")
NOTE = Font(italic=True, color="7F7F7F")
BOLD = Font(bold=True)
NUM = "#,##0"


def slug(text: str, default: str = "report") -> str:
    text = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode()  # é -> e
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or default


def _cell(v):
    if isinstance(v, bool) or v is None:
        return "" if v is None else str(v)
    if isinstance(v, (int, float)):
        return v if math.isfinite(v) else ""
    return str(v)[:200]


def sanitize_sheet(d, stat_names, whole: bool = False) -> dict | None:
    """Never trust the model's JSON: bound sizes, drop junk, normalise shares to exactly 100. `whole`: a new version of a file, which may be longer."""
    n_tables, n_rows, n_cols = WHOLE if whole else (MAX_TABLES, MAX_ROWS, MAX_COLS)
    try:
        title = str(d.get("title") or "").strip()[:80] or "Report"
        alloc = None
        a = d.get("allocation")
        if isinstance(a, dict) and str(a.get("base_stat")) in stat_names:
            items = []
            for i in (a.get("items") or [])[:MAX_ITEMS]:
                name, pct = str(i.get("item", "")).strip()[:60], float(i["percent"])
                if name and pct > 0 and math.isfinite(pct):
                    items.append({"item": name, "percent": pct, "note": str(i.get("note", "")).strip()[:120]})
            if len(items) >= 2:
                total = sum(i["percent"] for i in items)
                for i in items:
                    i["percent"] = round(100 * i["percent"] / total, 1)
                items[-1]["percent"] = round(100 - sum(i["percent"] for i in items[:-1]), 1)
                alloc = {"base_stat": str(a["base_stat"]), "label": str(a.get("label", "")).strip()[:100], "items": items}
        tables = []
        for t in (d.get("tables") or [])[:n_tables]:
            cols = [str(c)[:40] for c in t["columns"][:n_cols]]
            rows = [([_cell(v) for v in list(r)[: len(cols)]] + [""] * len(cols))[: len(cols)] for r in t["rows"][:n_rows]]
            if cols and rows:
                tables.append({"name": str(t.get("name", "Estimates"))[:31], "columns": cols, "rows": rows, "totals": bool(t.get("totals")), "given": whole})
        if not alloc and not tables:
            return None
        return {"title": title, "filename": slug(d.get("filename") or title), "allocation": alloc, "tables": tables}
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def _header(ws, row: int, values) -> None:
    for c, v in enumerate(values, 1):
        cell = ws.cell(row=row, column=c, value=v)
        cell.font, cell.fill = HEAD, HEAD_FILL


def _widths(ws, widths: dict[str, int]) -> None:
    for col, w in widths.items():
        ws.column_dimensions[col].width = w


def _sheet_name(name: str, used: set[str]) -> str:
    base = re.sub(r"[\[\]:*?/\\]", " ", name).strip()[:31] or "Sheet"
    out, n = base, 2
    while out.lower() in used:
        out = f"{base[:28]} {n}"
        n += 1
    used.add(out.lower())
    return out


def build_workbook(data: dict, *, company: str, author: str, role: str, when: str, stats: dict[str, float], recipient: str = "",
                   ongoing: list[str], ledger: list[tuple], t: Translate = english) -> bytes:
    """ledger rows: (date_text, stat, delta, new_value, reason), newest first."""
    wb = Workbook()
    used: set[str] = set()
    ws = wb.active
    ws.title = _sheet_name(t("Summary"), used)
    ws["A1"], ws["A1"].font = f"{company}: {data['title']}", Font(bold=True, size=14)
    ws["A2"] = (
        t("Prepared by {author} for {recipient}. {when}", author=f"{author}, {role}", recipient=recipient, when=when) if recipient
        else t("Prepared by {author}. {when}", author=f"{author}, {role}", when=when)
    )
    ws["A3"], ws["A3"].font = t("Sections marked REAL come from the live company state. Anything marked ESTIMATE is illustrative."), NOTE
    ws["A5"], ws["A5"].font = t("Company stats (REAL, right now)"), BOLD
    _header(ws, 6, [t("Stat"), t("Value")])
    r = 7
    for k, v in stats.items():
        ws.cell(row=r, column=1, value=k)
        c = ws.cell(row=r, column=2, value=v)
        c.number_format = NUM
        r += 1
    if ongoing:
        r += 1
        ws.cell(row=r, column=1, value=t("Ongoing situations (REAL)")).font = BOLD
        for line in ongoing:
            r += 1
            ws.cell(row=r, column=1, value=line)
    _widths(ws, {"A": 46, "B": 18})

    a = data.get("allocation")
    if a:
        base = float(stats[a["base_stat"]])
        sh = wb.create_sheet(_sheet_name(t("Allocation"), used))
        sh["A1"], sh["A1"].font = a["label"] or t("How the current {stat} is planned to be used", stat=a["base_stat"]), BOLD
        sh["A2"], sh["B2"] = t("Base: {stat} (REAL)", stat=a["base_stat"]), round(base)
        sh["B2"].number_format = NUM
        sh["A3"], sh["A3"].font = t("The split is an ESTIMATE; amounts are the shares applied to the real figure, so they add up exactly."), NOTE
        _header(sh, 5, [t("Item"), t("Share %"), t("Amount"), t("Note")])
        amounts = [round(base * i["percent"] / 100) for i in a["items"]]
        amounts[-1] = round(base) - sum(amounts[:-1])
        for n, (i, amt) in enumerate(zip(a["items"], amounts), 6):
            sh.cell(row=n, column=1, value=i["item"])
            sh.cell(row=n, column=2, value=i["percent"])
            sh.cell(row=n, column=3, value=amt).number_format = NUM
            sh.cell(row=n, column=4, value=i["note"])
        last = 6 + len(amounts)
        for col, val in ((1, t("Total")), (2, round(sum(i["percent"] for i in a["items"]), 1)), (3, sum(amounts))):
            c = sh.cell(row=last, column=col, value=val)
            c.font = BOLD
            if col == 3:
                c.number_format = NUM
        _widths(sh, {"A": 34, "B": 10, "C": 16, "D": 60})

    for tb in data["tables"]:
        sh = wb.create_sheet(_sheet_name(tb["name"], used))
        sh["A1"], sh["A1"].font = tb["name"] if tb.get("given") else t("{name} (ESTIMATE, illustrative)", name=tb["name"]), BOLD
        _header(sh, 3, tb["columns"])
        for n, row in enumerate(tb["rows"], 4):
            for c, v in enumerate(row, 1):
                cell = sh.cell(row=n, column=c, value=v)
                if isinstance(v, (int, float)):
                    cell.number_format = NUM
        if tb["totals"]:
            n = 4 + len(tb["rows"])
            sh.cell(row=n, column=1, value=t("Total")).font = BOLD
            for c in range(2, len(tb["columns"]) + 1):
                vals = [row[c - 1] for row in tb["rows"] if isinstance(row[c - 1], (int, float))]
                if vals:
                    cell = sh.cell(row=n, column=c, value=sum(vals))
                    cell.font, cell.number_format = BOLD, NUM
        for c in range(1, len(tb["columns"]) + 1):
            sh.column_dimensions[get_column_letter(c)].width = 20
        sh.freeze_panes = "A4"

    if ledger:
        sh = wb.create_sheet(_sheet_name(t("Changes"), used))
        sh["A1"], sh["A1"].font = t("Recent changes to the company stats (REAL)"), BOLD
        _header(sh, 3, [t("When"), t("Stat"), t("Change"), t("New value"), t("Why")])
        for n, (when_text, stat, delta, new, why) in enumerate(ledger, 4):
            sh.cell(row=n, column=1, value=when_text)
            sh.cell(row=n, column=2, value=stat)
            sh.cell(row=n, column=3, value=delta).number_format = NUM
            sh.cell(row=n, column=4, value=new).number_format = NUM
            c = sh.cell(row=n, column=5, value=why)
            c.alignment = Alignment(wrap_text=True)
        _widths(sh, {"A": 18, "B": 14, "C": 14, "D": 16, "E": 70})
        sh.freeze_panes = "A4"

    for sheet in wb.worksheets:  # we never write formulas: text that starts with "=" (from the model) must stay text
        for row in sheet.iter_rows():
            for cell in row:
                if cell.data_type == "f":
                    cell.data_type = "s"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
