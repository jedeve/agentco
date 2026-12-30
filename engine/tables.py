"""One table, for a spreadsheet or in a document: cleaned, with a kind for every column, and how its values are written."""
from __future__ import annotations

import math
import re
from datetime import date, datetime

KINDS = ("text", "number", "money", "percent", "date")
CURRENCIES = {"$", "€", "£", "¥"}
MAX_ROWS, MAX_COLS = 60, 10
WHOLE_ROWS, WHOLE_COLS = 1000, 40  # a new version of a file that exists: nothing may get lost
NUMBER = re.compile(r"[-+]?\d{1,3}(?:,\d{3})+(?:\.\d+)?|[-+]?\d+(?:\.\d+)?")


def _value(v, kind: str):
    """A value as its column wants it, or as text if it isn't that."""
    if v is None or isinstance(v, float) and not math.isfinite(v):
        return ""
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, (int, float, date)):
        return v if not isinstance(v, int) or abs(v) < 1e15 else str(v)
    text = " ".join(str(v).split())[:200]
    if kind == "date" and (m := re.fullmatch(r"(\d{4})-(\d\d)-(\d\d)", text)):
        try:
            return date(*map(int, m.groups()))
        except ValueError:
            return text
    if kind in ("number", "money", "percent"):
        bare = text.strip("$€£¥% ").replace("\u00a0", "")
        if NUMBER.fullmatch(bare):
            n = float(bare.replace(",", ""))
            return int(n) if n.is_integer() and "." not in bare else n
    return text


def _is_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _sums(rows: list[list], c: int) -> float:
    return sum(r[c] for r in rows if _is_number(r[c]))


def clean_table(d, records=None, whole: bool = False) -> dict | None:
    """Never trust the model's JSON. {name, columns: [{name, kind, currency}], rows, total: [column numbers], estimate, filed}; None if there is nothing in it.
    `records`: what is on file (engine/records.py). `whole`: a new version of a file, which may be longer."""
    if not isinstance(d, dict):
        return None
    filed = records.table(d) if records is not None and d.get("source") else None
    if filed:
        columns, rows = filed["columns"], filed["rows"]
    else:
        columns = []
        for c in (d.get("columns") or [])[: WHOLE_COLS if whole else MAX_COLS]:
            c = c if isinstance(c, dict) else {"name": c}
            kind, currency = str(c.get("kind") or "").lower(), str(c.get("currency") or "").strip()
            columns.append({"name": " ".join(str(c.get("name") or "").split())[:40], "kind": kind if kind in KINDS else "", "currency": currency if currency in CURRENCIES else ""})
        rows = [([_value(v, c["kind"]) for v, c in zip(r, columns)] + [""] * len(columns))[: len(columns)]
                for r in (d.get("rows") or [])[: WHOLE_ROWS if whole else MAX_ROWS] if isinstance(r, (list, tuple))]
        rows = [r for r in rows if any(v != "" for v in r)]
        for i, c in enumerate(columns):  # nobody said what is in it, or it was wrong
            values = [r[i] for r in rows if r[i] != ""]
            if not c["kind"]:
                c["kind"] = "number" if values and all(map(_is_number, values)) else "text"
            elif c["kind"] == "date" and any(_is_number(v) for v in values):
                c["kind"] = "number"
    if not columns or not rows:
        return None
    asked = d.get("total", d.get("totals"))
    adds = [i for i, c in enumerate(columns) if c["kind"] in ("number", "money") and any(_is_number(r[i]) for r in rows)]
    if isinstance(asked, list):
        names = {str(x).strip().lower() for x in asked}
        total = [i for i in adds if columns[i]["name"].lower() in names or columns[i].get("field") in names]
    else:
        total = adds if asked is True else []
    if not filed and len(rows) > 2 and rows[-1][0] != "" and not _is_number(rows[-1][0]):  # they wrote the total themselves: code adds it up instead
        last = [i for i in adds if _is_number(rows[-1][i])]
        others = [v for i, v in enumerate(rows[-1]) if i and i not in last and v != ""]
        if last and not others and all(abs(_sums(rows[:-1], i) - rows[-1][i]) < 0.011 for i in last) and any(rows[-1][i] for i in last):
            rows, total = rows[:-1], last
    numbers = any(_is_number(v) for r in rows for v in r)
    return {"name": " ".join(str(d.get("name") or "").split())[:60], "columns": [{k: c[k] for k in ("name", "kind", "currency")} for c in columns], "rows": rows,
            "total": [i for i in total if i], "filed": bool(filed), "estimate": not filed and numbers and (d.get("estimate") is True if whole else d.get("estimate") is not False)}


def total_row(table: dict, word: str) -> list | None:
    return [word if i == 0 else _sums(table["rows"], i) if i in table["total"] else "" for i in range(len(table["columns"]))] if table["total"] else None


def number_format(table: dict, i: int) -> str:
    """How Excel should write this column."""
    c, values = table["columns"][i], [r[i] for r in table["rows"] if _is_number(r[i])]
    if c["kind"] == "date":
        return "d mmm yyyy"
    digits = max((min(2, len(f"{v:.4f}".rstrip("0").split(".")[1])) for v in values), default=0)
    if c["kind"] == "money":
        return (f'"{c["currency"]}"' if c["currency"] else "") + "#,##0" + (".00" if digits else "")
    if c["kind"] == "percent":
        return "0" + ("." + "0" * digits if digits else "") + "%"
    if values and all(isinstance(v, int) and 1900 <= v <= 2100 for v in values):
        return "0"  # years
    return "#,##0" + ("." + "0" * digits if digits else "")


def show(v, fmt: str = "General") -> str:
    """A value as Excel would write it: the formats used here, and the common ones in the files of others."""
    if v is None:
        return ""
    if isinstance(v, bool):
        return str(v).upper()
    if isinstance(v, (datetime, date)):
        text = f"{v.day} {v:%b %Y}"
        return text + (f" {v:%H:%M}" if isinstance(v, datetime) and (v.hour or v.minute) else "")
    if not isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, float) and not math.isfinite(v):
        return ""
    fmt = (fmt or "General").split(";")[0]
    literal = re.sub(r"\[\$([^\]-]*)[^\]]*\]", lambda m: f'"{m[1]}"', fmt)
    literal = re.sub(r"\[[^\]]*\]|_.|\*.", "", literal)
    m = re.search(r"[#0?][#0?,.]*", re.sub(r'"[^"]*"', lambda q: "\x00" * len(q[0]), literal))
    if m is None:
        return f"{v:.10g}" if abs(v) < 1e10 else f"{v:,.0f}"
    percent = "%" in literal
    v = v * 100 if percent else v
    body = m[0]
    digits = len(re.sub(r"[^#0?]", "", body.split(".", 1)[1])) if "." in body else 0
    before, after = (re.sub(r'["\\]', "", x) for x in (literal[: m.start()], literal[m.end():]))
    number = f"{abs(v):{',' if ',' in body else ''}.{digits}f}"
    minus = "-" if v < 0 and re.search(r"[1-9]", number) else ""
    return f"{minus}{before}{number}{after}"


def cells(table: dict, word: str) -> tuple[list[list[str]], bool]:
    """(every row as text, the total last; whether there is a total), for in a document."""
    formats = [number_format(table, i) for i in range(len(table["columns"]))]
    total = total_row(table, word)
    return [[show(v / 100 if table["columns"][i]["kind"] == "percent" and _is_number(v) else v, formats[i]) if _is_number(v) or isinstance(v, date) else str(v) for i, v in enumerate(r)]
            for r in table["rows"] + ([total] if total else [])], bool(total)


def on_the_right(table: dict, i: int) -> bool:
    return table["columns"][i]["kind"] in ("number", "money", "percent")
