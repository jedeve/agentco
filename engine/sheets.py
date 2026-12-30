"""Excel files that characters can share.

A file opens on the table that was asked for, one tab per table, with the company's logo. What the company has on file (engine/records.py) is filled in by code; the model only
chooses columns and rows of it, and writes the other tables, which say so when their numbers are estimates. Totals are formulas. An allocation divides a real figure: the model
gives percentages and code applies them, so the amounts always add up exactly."""
from __future__ import annotations

import io
import logging
import math
import re
import unicodedata
import zipfile
from datetime import date

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .language import Translate, english
from .tables import clean_table, number_format, on_the_right, show, total_row

log = logging.getLogger("agentco.sheets")
MAX_TABLES, MAX_ITEMS = 3, 15
WHOLE_TABLES = 12  # in a new version of a file that exists
HEAD_ROW = 6


def slug(text: str, default: str = "report") -> str:
    text = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode()  # é -> e
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or default


def sanitize_sheet(d, stat_names, whole: bool = False, records=None) -> dict | None:
    """Never trust the model's JSON: bound sizes, drop junk, normalise shares to exactly 100. `whole`: a new version of a file, which may be longer."""
    try:
        title = " ".join(str(d.get("title") or "").split())[:80] or "Report"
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
        tables = [t for t in (clean_table(x, records, whole) for x in (d.get("tables") or [])[: WHOLE_TABLES if whole else MAX_TABLES]) if t]
        if not alloc and not tables:
            return None
        return {"title": title, "filename": slug(d.get("filename") or title), "allocation": alloc, "tables": tables}
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def _sheet_name(name: str, used: set[str]) -> str:
    base = re.sub(r"[\[\]:*?/\\]", " ", name).strip().strip("'")[:31] or "Sheet"
    out, n = base, 2
    while out.lower() in used:
        out = f"{base[:28]} {n}"
        n += 1
    used.add(out.lower())
    return out


def _allocation(a: dict, stats: dict[str, float], t: Translate) -> dict:
    base = float(stats[a["base_stat"]])
    amounts = [round(base * i["percent"] / 100) for i in a["items"]]
    amounts[-1] = round(base) - sum(amounts[:-1])
    return {"name": a["label"] or t("Allocation"), "tab": t("Allocation"), "filed": False, "estimate": False, "total": [1, 2],
            "note": t("The shares are an estimate, applied to the real {stat}: {value}.", stat=a["base_stat"], value=show(base, "#,##0")),
            "columns": [{"name": t(n), "kind": k, "currency": ""} for n, k in (("Item", "text"), ("Share", "percent"), ("Amount", "money"), ("Note", "text"))],
            "rows": [[i["item"], i["percent"], amt, i["note"]] for i, amt in zip(a["items"], amounts)]}


def build_workbook(data: dict, *, company: str, author: str, role: str, when: str, stats: dict[str, float], t: Translate = english, brand: dict | None = None) -> bytes:
    from .brand import from_name, logo_png

    brand = brand or from_name(company)
    color = brand["color"][1:].upper()
    pale = "".join(f"{round(255 - (255 - int(color[i : i + 2], 16)) * 0.07):02X}" for i in (0, 2, 4))
    line = Side(style="thin", color="D5DBE1")
    try:
        logo = logo_png(brand, company)
    except Exception:  # letters it can't be drawn with, for one
        log.info("No logo in this spreadsheet", exc_info=True)
        logo = None
    wb, used, added = Workbook(), set(), {}
    wb.remove(wb.active)
    tables = ([_allocation(data["allocation"], stats, t)] if data.get("allocation") else []) + data["tables"]
    for number, tb in enumerate(tables, 1):
        columns, rows = tb["columns"], tb["rows"]
        name = tb["name"] or data["title"]
        ws = wb.create_sheet(_sheet_name(tb.get("tab") or name, used))
        ws.sheet_view.showGridLines = False
        ws.row_dimensions[1].height = 34
        if logo:
            from openpyxl.drawing.image import Image

            picture = Image(io.BytesIO(logo[0]))
            picture.height, picture.width = 38, round(38 * logo[1])
            ws.add_image(picture, "A1")
        else:
            ws["A1"], ws["A1"].font = company, Font(bold=True, size=14, color=color)
        ws["A2"], ws["A2"].font = name, Font(bold=True, size=15, color=color)
        ws["A3"], ws["A3"].font = f"{author}, {role}. {when}", Font(color="6B7480")
        note = tb.get("note") or (t("From the company's own records.") if tb["filed"] else t("The numbers in this table are estimates.") if tb["estimate"] else "")
        if note:
            ws["A4"], ws["A4"].font = note, Font(italic=True, color="6B7480")
        formats = [number_format(tb, i) for i in range(len(columns))]
        for i, c in enumerate(columns, 1):
            cell = ws.cell(row=HEAD_ROW, column=i, value=c["name"])
            cell.font, cell.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor=color)
            cell.alignment = Alignment(horizontal="right" if on_the_right(tb, i - 1) else "left", vertical="center", wrap_text=True)
        ws.row_dimensions[HEAD_ROW].height = 22
        first, last, total = HEAD_ROW + 1, HEAD_ROW + len(rows), total_row(tb, t("Total"))
        for n, row in enumerate(rows + ([total] if total else []), first):
            for i, v in enumerate(row, 1):
                share = columns[i - 1]["kind"] == "percent" and isinstance(v, (int, float))
                cell = ws.cell(row=n, column=i, value=round(v / 100, 6) if share else v if v != "" else None)
                if isinstance(v, (int, float, date)):
                    cell.number_format = formats[i - 1]
                cell.alignment = Alignment(horizontal="right" if on_the_right(tb, i - 1) else "left", vertical="top", wrap_text=columns[i - 1]["kind"] == "text")
                cell.border = Border(bottom=line)
                if n > last:
                    cell.font, cell.border = Font(bold=True), Border(top=Side(style="medium", color=color))
                    if i - 1 in tb["total"]:
                        letter = get_column_letter(i)
                        added[(number, cell.coordinate)] = cell.value
                        cell.value = f"=SUM({letter}{first}:{letter}{last})"
                elif (n - first) % 2:
                    cell.fill = PatternFill("solid", fgColor=pale)
        for i, c in enumerate(columns):
            words = [show(v / 100 if c["kind"] == "percent" else v, formats[i]) if isinstance(v, (int, float, date)) else str(v) for v in [r[i] for r in rows] + ([total[i]] if total else [])]
            ws.column_dimensions[get_column_letter(i + 1)].width = max(9, min(46, max(map(len, [c["name"], *words])) * 1.1 + 3))
        ws.freeze_panes = f"A{first}"
        if len(rows) > 7:
            ws.auto_filter.ref = f"A{HEAD_ROW}:{get_column_letter(len(columns))}{last}"
        ws.page_setup.orientation = "landscape" if len(columns) > 5 else "portrait"
        ws.page_setup.fitToWidth, ws.page_setup.fitToHeight, ws.sheet_properties.pageSetUpPr.fitToPage = 1, 0, True

        for row in ws.iter_rows():  # text that starts with "=" (from the model) must stay text; only the totals are formulas
            for cell in row:
                if cell.data_type == "f" and (number, cell.coordinate) not in added:
                    cell.data_type = "s"
    buf = io.BytesIO()
    wb.save(buf)
    return _worked_out(buf.getvalue(), added)


def _worked_out(data: bytes, added: dict[tuple[int, str], float]) -> bytes:
    """Write the outcome beside each total, as Excel does. Otherwise a phone, a preview and whoever reads the file here would see nothing."""
    if not added:
        return data
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as old, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as new:
        for item in old.infolist():
            part = old.read(item)
            if (m := re.fullmatch(r"xl/worksheets/sheet(\d+)\.xml", item.filename)):
                text = part.decode()
                for (number, at), value in added.items():
                    if number == int(m[1]):
                        text = re.sub(rf'(<c r="{at}"[^>]*><f>[^<]*</f>)<v\s*(?:/>|></v>)', lambda f: f"{f[1]}<v>{value!r}</v>", text)
                part = text.encode()
            new.writestr(item, part)
    return out.getvalue()
