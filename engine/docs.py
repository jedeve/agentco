"""Word documents that characters can share (memos, reports, plans, briefs).

The model writes the prose and code bounds it. The company's figures are background for whoever writes: they are not added to the document."""
from __future__ import annotations

import io
import logging

from docx import Document
from docx.shared import Inches, Pt, RGBColor

from .language import Translate, english
from .sheets import slug
from .tables import cells, clean_table, on_the_right

log = logging.getLogger("agentco.docs")
MAX_SECTIONS, MAX_PARAS, MAX_BULLETS = 8, 6, 8
WHOLE = 60  # of each, in a new version of a file that exists: nothing may get lost


def _txt(v, limit: int) -> str:
    return " ".join(str(v).split())[:limit]


def sanitize_doc(d, whole: bool = False, records=None) -> dict | None:
    """Never trust the model's JSON: bound sizes, drop empty parts. `whole`: a new version of a file, which may be longer."""
    n_sections, n_paras, n_bullets, length = (WHOLE, WHOLE, WHOLE, 4000) if whole else (MAX_SECTIONS, MAX_PARAS, MAX_BULLETS, 900)
    try:
        title = _txt(d.get("title") or "", 90) or "Document"
        sections = []
        for s in (d.get("sections") or [])[:n_sections]:
            paras = [p for p in (_txt(x, length) for x in (s.get("paragraphs") or [])[:n_paras]) if p]
            bullets = [b for b in (_txt(x, 1000 if whole else 220) for x in (s.get("bullets") or [])[:n_bullets]) if b]
            table = clean_table(s.get("table"), records, whole)
            if paras or bullets or table:
                sections.append({"heading": _txt(s.get("heading") or "", 80), "paragraphs": paras, "bullets": bullets, "table": table})
        if not sections:
            return None
        return {"title": title, "filename": slug(d.get("filename") or title, "document"), "sections": sections}
    except (AttributeError, TypeError, ValueError):
        return None


def _letterhead(doc, company: str, brand: dict) -> None:
    """The company's logo above the first page, its colour in the headings, and page numbers."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    from .brand import logo_png

    color = RGBColor.from_string(brand["color"][1:].upper())
    for name in ("Title", "Heading 1", "Heading 2"):
        style = doc.styles[name]
        style.font.color.rgb = color
        style.font.name = "Calibri"
        style.element.get_or_add_rPr().get_or_add_rFonts().attrib.pop(qn("w:asciiTheme"), None)  # or Word keeps the letters of its own theme
        for border in style.element.iter(qn("w:pBdr")):
            for side in border:
                side.set(qn("w:color"), brand["color"][1:].upper())
                side.attrib.pop(qn("w:themeColor"), None)
    section = doc.sections[0]
    section.different_first_page_header_footer = False
    head = section.header.paragraphs[0]
    try:
        png, ratio = logo_png(brand, company)
        high = min(0.5, 4.5 / ratio)
        head.add_run().add_picture(io.BytesIO(png), width=Inches(high * ratio))
    except Exception:  # letters the logo can't be drawn with, for one
        log.info("No logo in this document", exc_info=True)
        run = head.add_run(company)
        run.bold, run.font.size, run.font.color.rgb = True, Pt(14), color
    foot = section.footer.paragraphs[0]
    foot.alignment = 1
    run = foot.add_run()
    run.font.size = Pt(9)
    for tag, text in (("begin", None), (None, "PAGE"), ("end", None)):
        part = OxmlElement("w:fldChar" if tag else "w:instrText")
        if tag:
            part.set(qn("w:fldCharType"), tag)
        else:
            part.text = text
        run._r.append(part)


def _table(doc, table: dict, color: str, t: Translate) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    def paint(cell, fill: str | None, below: str) -> None:
        more = cell._tc.get_or_add_tcPr()
        borders = OxmlElement("w:tcBorders")
        side = OxmlElement("w:bottom")
        for k, v in (("val", "single"), ("sz", "4"), ("space", "0"), ("color", below)):
            side.set(qn(f"w:{k}"), v)
        borders.append(side)
        more.append(borders)
        if fill:
            shade = OxmlElement("w:shd")
            for k, v in (("val", "clear"), ("color", "auto"), ("fill", fill)):
                shade.set(qn(f"w:{k}"), v)
            more.append(shade)

    if table["name"]:
        title = doc.add_paragraph()
        title.add_run(table["name"]).bold = True
        title.paragraph_format.keep_with_next, title.paragraph_format.space_after = True, Pt(3)
    rows, total = cells(table, t("Total"))
    grid = doc.add_table(rows=0, cols=len(table["columns"]))
    for n, row in enumerate([[c["name"] for c in table["columns"]], *rows]):
        for i, (cell, text) in enumerate(zip(grid.add_row().cells, row)):
            p = cell.paragraphs[0]
            p.paragraph_format.space_after = p.paragraph_format.space_before = Pt(2)
            p.alignment = 2 if on_the_right(table, i) else 0
            run = p.add_run(text)
            run.font.size = Pt(10)
            run.bold = n == 0 or total and n == len(rows)
            if n == 0:
                run.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
            paint(cell, color if n == 0 else None, color if total and n == len(rows) - 1 else "D5DBE1")
    after = doc.add_paragraph()
    if table["estimate"]:
        run = after.add_run(t("The numbers in this table are estimates."))
        run.italic, run.font.size, run.font.color.rgb = True, Pt(9), RGBColor(0x7F, 0x7F, 0x7F)


def build_docx(data: dict, company: str, author: str, role: str, when: str, recipient: str = "", t: Translate = english, brand: dict | None = None) -> bytes:
    from .brand import from_name

    doc = Document()
    doc.styles["Normal"].font.name = "Calibri"
    doc.styles["Normal"].font.size = Pt(11)
    brand = brand or from_name(company)
    _letterhead(doc, company, brand)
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
        if s["table"]:
            _table(doc, s["table"], brand["color"][1:].upper(), t)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


# --- documents from outside the company: letters, invoices, notices, quotes ---------------------------------
CURRENCIES = {"$", "€", "£"}
MAX_ITEMS = 12
MAX_CLAUSES = 14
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
        clauses = []
        for c in (d.get("clauses") or [])[:MAX_CLAUSES] if kind == "contract" else []:
            if isinstance(c, dict) and (words := _txt(c.get("text") or "", 1200)):
                clauses.append({"heading": _txt(c.get("heading") or "", 80), "text": words})
        if not name or not (paras or items or clauses) or (kind == "invoice" and not items):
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
            "salutation": _txt(d.get("salutation") or "", 60), "body": paras, "clauses": clauses, "closing": _txt(d.get("closing") or "", 40),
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
    """Only for a language the PDF fonts have no letters for; otherwise see engine/paper.py."""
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
    for i, clause in enumerate(data["clauses"], 1):
        doc.add_paragraph().add_run(f"{i}. {clause['heading']}".strip()).bold = True
        doc.add_paragraph(clause["text"])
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
