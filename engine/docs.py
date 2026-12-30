"""Word documents that characters can share (memos, reports, plans, briefs).

Honesty rule, as with the spreadsheets: the model writes the prose, code bounds it and adds a table with the
company's real recorded figures, plus a note that any other number in the text is the author's estimate."""
from __future__ import annotations

import io

from docx import Document
from docx.shared import Pt, RGBColor

from .language import Translate, english
from .sheets import slug

MAX_SECTIONS, MAX_PARAS, MAX_BULLETS = 8, 6, 8
WHOLE = 60  # of each, in a new version of a file that exists: nothing may get lost


def _txt(v, limit: int) -> str:
    return " ".join(str(v).split())[:limit]


def sanitize_doc(d, whole: bool = False) -> dict | None:
    """Never trust the model's JSON: bound sizes, drop empty parts. `whole`: a new version of a file, which may be longer."""
    n_sections, n_paras, n_bullets, length = (WHOLE, WHOLE, WHOLE, 4000) if whole else (MAX_SECTIONS, MAX_PARAS, MAX_BULLETS, 900)
    try:
        title = _txt(d.get("title") or "", 90) or "Document"
        sections = []
        for s in (d.get("sections") or [])[:n_sections]:
            paras = [p for p in (_txt(x, length) for x in (s.get("paragraphs") or [])[:n_paras]) if p]
            bullets = [b for b in (_txt(x, 1000 if whole else 220) for x in (s.get("bullets") or [])[:n_bullets]) if b]
            if paras or bullets:
                sections.append({"heading": _txt(s.get("heading") or "", 80), "paragraphs": paras, "bullets": bullets})
        if not sections:
            return None
        return {"title": title, "filename": slug(d.get("filename") or title, "document"), "sections": sections}
    except (AttributeError, TypeError, ValueError):
        return None


def build_docx(data: dict, company: str, author: str, role: str, when: str, stats: dict[str, float], recipient: str = "", t: Translate = english) -> bytes:
    doc = Document()
    doc.styles["Normal"].font.name = "Calibri"
    doc.styles["Normal"].font.size = Pt(11)
    doc.add_heading(data["title"], 0)
    meta = doc.add_paragraph(f"{company} · {author}, {role} · {when}" + ("\n" + t("Prepared for {recipient}", recipient=recipient) if recipient else ""))
    meta.runs[0].italic = True
    meta.runs[0].font.color.rgb = RGBColor(0x7F, 0x7F, 0x7F)
    for s in data["sections"]:
        if s["heading"]:
            doc.add_heading(s["heading"], 1)
        for p in s["paragraphs"]:
            doc.add_paragraph(p)
        for b in s["bullets"]:
            doc.add_paragraph(b, style="List Bullet")
    if stats:
        doc.add_heading(t("Company figures when this was written"), 2)
        table = doc.add_table(rows=0, cols=2)
        table.style = "Light List Accent 1"
        for k, v in stats.items():
            row = table.add_row().cells
            row[0].text = str(k)
            row[1].text = f"{v:,.0f}" if abs(v) >= 1000 or float(v).is_integer() else f"{v:,.2f}"
        note = doc.add_paragraph(t("These are the company's recorded figures. Any other number in this document is the author's estimate."))
        note.runs[0].italic = True
        note.runs[0].font.size = Pt(9)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


# --- documents from outside the company: letters, invoices, notices, quotes ---------------------------------
CURRENCIES = {"$", "€", "£"}
MAX_ITEMS = 12
EXTERNAL_NOTE = "Fictional document generated for the {company} simulation. The sender, names and amounts are invented."


def _money(v: float, cur: str) -> str:
    return f"{cur}{v:,.2f}"


def sanitize_external(d) -> dict | None:
    """Bound everything the model wrote. Invoice arithmetic is never taken from the model: code computes it."""
    import math

    try:
        sender = d.get("sender") or {}
        name = _txt(sender.get("name") or "", 80)
        kind = _txt(d.get("kind") or "letter", 20).lower()
        paras = [p for p in (_txt(x, 900) for x in (d.get("body") or [])[:MAX_PARAS]) if p]
        items = []
        for i in (d.get("items") or [])[:MAX_ITEMS]:
            try:
                qty, price = float(i.get("quantity", 1)), float(i["unit_price"])
            except (KeyError, TypeError, ValueError):
                continue
            desc = _txt(i.get("description") or "", 100)
            if desc and math.isfinite(qty) and math.isfinite(price) and qty > 0 and price >= 0:
                items.append({"description": desc, "quantity": qty, "unit_price": price})
        if not name or not (paras or items) or (kind == "invoice" and not items):
            return None
        try:
            tax = max(0.0, min(30.0, float(d.get("tax_percent") or 0)))
        except (TypeError, ValueError):
            tax = 0.0
        cur = str(d.get("currency") or "$").strip()
        subject = _txt(d.get("subject") or d.get("title") or "", 120)
        return {
            "kind": kind, "sender": name, "address": [a for a in (_txt(x, 80) for x in (sender.get("address_lines") or [])[:4]) if a],
            "subject": subject, "title": subject or f"{kind.title()} from {name}", "reference": _txt(d.get("reference") or "", 40),
            "salutation": _txt(d.get("salutation") or "", 60), "body": paras, "closing": _txt(d.get("closing") or "", 40),
            "signatory": _txt(d.get("signatory") or "", 80), "items": items, "tax_percent": tax,
            "currency": cur if cur in CURRENCIES else "$", "due_days": max(0, min(120, int(float(d.get("due_days") or 0)))),
            "filename": slug(d.get("filename") or f"{kind}-{name}", "document"),
        }
    except (AttributeError, TypeError, ValueError):
        return None


def invoice_totals(data: dict) -> tuple[list[float], float, float, float]:
    amounts = [round(i["quantity"] * i["unit_price"], 2) for i in data["items"]]
    sub = round(sum(amounts), 2)
    tax = round(sub * data["tax_percent"] / 100, 2)
    return amounts, sub, tax, round(sub + tax, 2)


def build_external_docx(data: dict, company: str, boss: str, boss_title: str, date: str, t: Translate = english) -> bytes:
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    doc = Document()
    doc.styles["Normal"].font.name = "Calibri"
    doc.styles["Normal"].font.size = Pt(11)
    p = doc.add_paragraph()
    p.add_run(data["sender"]).bold = True
    for line in data["address"]:
        p.add_run("\n" + line)
    doc.add_paragraph(date)
    doc.add_paragraph(t("To: {boss}", boss=f"{boss}, {boss_title}") + f"\n{company}")
    if data["kind"] == "invoice":
        doc.add_heading(t("INVOICE"), 1)
    if data["subject"]:
        doc.add_paragraph().add_run(data["subject"]).bold = True
    if data["reference"]:
        doc.add_paragraph(t("Reference: {reference}", reference=data["reference"]))
    if data["salutation"]:
        doc.add_paragraph(data["salutation"])
    for para in data["body"]:
        doc.add_paragraph(para)
    if data["items"]:
        cur = data["currency"]
        amounts, sub, tax, total = invoice_totals(data)
        table = doc.add_table(rows=1, cols=4)
        table.style = "Light List Accent 1"
        for cell, h in zip(table.rows[0].cells, ("Description", "Qty", "Unit price", "Amount")):
            cell.text = t(h)
        for it, amt in zip(data["items"], amounts):
            qty = f"{it['quantity']:g}"
            row = table.add_row().cells
            for cell, val in zip(row, (it["description"], qty, _money(it["unit_price"], cur), _money(amt, cur))):
                cell.text = val
        extra = [(t("Subtotal"), sub)] + ([(t("Tax ({percent}%)", percent=f"{data['tax_percent']:g}"), tax)] if tax else []) + [(t("TOTAL"), total)]
        for label, val in extra:
            row = table.add_row().cells
            row[2].text, row[3].text = label, _money(val, cur)
            if label == t("TOTAL"):
                for c in (row[2], row[3]):
                    c.paragraphs[0].runs[0].bold = True
        for row in table.rows:
            for c in row.cells[1:]:
                c.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.RIGHT
        if data["due_days"]:
            doc.add_paragraph(t("Payment due within {days} days.", days=data["due_days"]))
    if data["closing"]:
        doc.add_paragraph(data["closing"])
    if data["signatory"]:
        doc.add_paragraph(data["signatory"])
    note = doc.add_paragraph(t(EXTERNAL_NOTE, company=company))
    note.runs[0].italic = True
    note.runs[0].font.size = Pt(8)
    note.runs[0].font.color.rgb = RGBColor(0x7F, 0x7F, 0x7F)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
