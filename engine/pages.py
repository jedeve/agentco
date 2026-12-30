"""Files as pictures of their pages, for the document window of the office PC.

A PDF is shown as it is. A Word or text file is first laid out as a PDF here: close to what Word makes of it, not the same."""
from __future__ import annotations

import io
import logging
import re
import threading

from .fonts import CantWrite, fonts
from .reading import MAX_TEXT, TEXT_KINDS, Unreadable, _unpacked, extension, read_file

log = logging.getLogger("agentco.pages")
MAX_SHOWN = 200  # pages
MIN_WIDTH, MAX_WIDTH, MAX_HEIGHT = 200, 2000, 6000  # of a picture
WORD = ("docx", "docm")
NOT_HERE = "This file can't be shown here. Download it to open it on your own computer."
_pdfium = threading.Lock()  # that library can do one thing at a time


def can_show(name: str) -> bool:
    ext = extension(name)
    return ext == "pdf" or ext in WORD or (ext in TEXT_KINDS and ext not in ("csv", "tsv"))


def page_sizes(pdf: bytes) -> list[list[int]]:
    import pypdfium2

    with _pdfium:
        try:
            doc = pypdfium2.PdfDocument(pdf)
        except pypdfium2.PdfiumError as e:
            raise Unreadable(NOT_HERE) from e
        try:
            return [[max(1, round(v)) for v in doc.get_page_size(i)] for i in range(min(len(doc), MAX_SHOWN))]
        finally:
            doc.close()


def page_png(pdf: bytes, number: int, width: int) -> bytes:
    """Page `number` (from 0) as a picture. Raises IndexError if there is no such page."""
    import pypdfium2

    width = max(MIN_WIDTH, min(MAX_WIDTH, width))
    with _pdfium:
        try:
            doc = pypdfium2.PdfDocument(pdf)
        except pypdfium2.PdfiumError as e:
            raise Unreadable(NOT_HERE) from e
        try:
            if not 0 <= number < min(len(doc), MAX_SHOWN):
                raise IndexError(number)
            page = doc[number]
            w, h = page.get_size()
            if w <= 0 or h <= 0:
                raise Unreadable(NOT_HERE)
            picture = page.render(scale=min(width / w, MAX_HEIGHT / h)).to_pil().convert("RGB")
        except pypdfium2.PdfiumError as e:
            raise Unreadable(NOT_HERE) from e
        finally:
            doc.close()
    out = io.BytesIO()
    picture.save(out, "PNG")
    return out.getvalue()


def as_pdf(name: str, data: bytes) -> bytes:
    """Raises Unreadable, with words for the boss."""
    ext = extension(name)
    if ext == "pdf":
        return data
    if not can_show(name):
        raise Unreadable(NOT_HERE)
    try:
        return _word(data) if ext in WORD else _plain(read_file(name, data)[0])
    except Unreadable:
        raise
    except CantWrite:
        raise Unreadable("This file is in a script that can't be shown here. Download it to open it on your own computer.") from None
    except Exception as e:  # a damaged file, or one with something in it nobody thought of
        log.info("Could not lay out %s", name, exc_info=True)
        raise Unreadable(NOT_HERE) from e


def _build(story: list, margin: float = 62) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.platypus import Paragraph, SimpleDocTemplate
    from reportlab.lib.styles import ParagraphStyle

    def number(canvas, doc):
        canvas.setFont(fonts().sans, 8)
        canvas.setFillGray(0.5)
        canvas.drawCentredString(A4[0] / 2, 30, str(doc.page))

    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=margin, rightMargin=margin, topMargin=50, bottomMargin=56).build(
        story or [Paragraph("", ParagraphStyle("empty"))], onFirstPage=number, onLaterPages=number)
    return buf.getvalue()


def _style(name: str, **more):
    from reportlab.lib.styles import ParagraphStyle

    return ParagraphStyle(name, **{"fontName": fonts().sans, "fontSize": 10.5, "leading": 14.5, "spaceAfter": 7, "splitLongWords": 1, **more})


def _plain(text: str) -> bytes:
    from xml.sax.saxutils import escape

    from reportlab.platypus import Paragraph, Spacer

    style = _style("plain", spaceAfter=1)
    return _build([Paragraph(escape(fonts().clean(line.replace("\t", "    "))).replace("  ", "&nbsp; "), style) if line.strip() else Spacer(1, 8) for line in text.split("\n")])


def _word(data: bytes) -> bytes:
    from docx import Document
    from docx.oxml.ns import qn
    from docx.table import Table as WordTable
    from reportlab.lib.colors import HexColor
    from reportlab.pdfbase import pdfmetrics
    from reportlab.platypus import Image, Paragraph, Spacer, Table, TableStyle
    from xml.sax.saxutils import escape

    _unpacked(data)
    doc = Document(io.BytesIO(data))
    room, left = 595 - 2 * 62, MAX_TEXT

    def color_of(style) -> str:
        while style is not None:
            try:
                if style.font.color is not None and style.font.color.rgb is not None:
                    return f"#{style.font.color.rgb}"
            except (AttributeError, ValueError):
                break
            style = style.base_style
        return "#000000"

    def words(p, bold: bool = False) -> str:
        out = []
        for r in p.runs:
            t = escape(fonts().clean(r.text)).replace("\n", "<br/>")
            if not t:
                continue
            if r.bold or bold:
                t = f"<b>{t}</b>"
            if r.italic:
                t = f"<i>{t}</i>"
            rgb = r.font.color.rgb if r.font.color is not None and r.font.color.type is not None else None
            if rgb is not None:
                t = f'<font color="#{rgb}">{t}</font>'
            if r.font.size:
                t = f'<font size="{max(5, min(40, r.font.size.pt)):g}">{t}</font>'
            out.append(t)
        return "".join(out) or escape(fonts().clean(p.text))  # a link has no runs of its own

    def pictures(p, part) -> list:
        from PIL import Image as Picture

        out = []
        for blip in p._p.iter(qn("a:blip")):
            try:
                blob = part.related_parts[blip.get(qn("r:embed"))].blob
                extent = next(p._p.iter(qn("wp:extent")))
                w, h = int(extent.get("cx")) / 12700, int(extent.get("cy")) / 12700
                with Picture.open(io.BytesIO(blob)) as img:
                    if img.width * img.height > 40_000_000 or w <= 0 or h <= 0:
                        continue
                shrink = min(1, room / w, 600 / h)
                out.append(Image(io.BytesIO(blob), w * shrink, h * shrink, hAlign="LEFT"))
            except Exception:  # a picture of a kind that can't be shown is left out
                log.debug("A picture was left out", exc_info=True)
        return out

    def paragraph(p, number: int) -> object:
        style = p.style.name if p.style is not None else ""
        extra = {"alignment": {0: 0, 1: 1, 2: 2, 3: 4}.get(p.alignment if p.alignment is not None else 0, 0)}
        bullet = None
        if style == "Title" or style.startswith("Heading"):
            big = {"Title": 22, "Heading 1": 14.5, "Heading 2": 12.5}.get(style, 11)
            extra |= {"fontSize": big, "leading": big * 1.25, "spaceBefore": 0 if style == "Title" else 9, "spaceAfter": 5, "textColor": HexColor(color_of(p.style)), "keepWithNext": 1}
            return Paragraph(words(p, True), _style("heading", **extra))
        if style.startswith("List") or p._p.find(f".//{qn('w:numPr')}") is not None:
            extra |= {"leftIndent": 18, "bulletIndent": 6, "spaceAfter": 3}
            bullet = f"{number}." if "Number" in style else "\u2022"
        return Paragraph(words(p), _style("text", **extra), bulletText=bullet)

    def table(t) -> object:
        rows, painted = [], []
        for y, row in enumerate(t.rows):
            rows.append([])
            for x, c in enumerate(row.cells):
                side = {1: 1, 2: 2}.get(c.paragraphs[0].alignment, 0) if c.paragraphs else 0
                rows[-1].append(Paragraph("<br/>".join(words(p) for p in c.paragraphs), _style("cell", fontSize=9.5, leading=12.5, spaceAfter=0, alignment=side)))
                shade = c._tc.find(f"{qn('w:tcPr')}/{qn('w:shd')}")
                if shade is not None and re.fullmatch(r"[0-9A-Fa-f]{6}", shade.get(qn("w:fill")) or ""):
                    painted.append(("BACKGROUND", (x, y), (x, y), HexColor("#" + shade.get(qn("w:fill")))))
        wide = max((len(r) for r in rows), default=0)
        if not wide:
            return Spacer(1, 1)
        rows = [r + [""] * (wide - len(r)) for r in rows]
        # As Word does it: a column with more in it gets more room.
        need = [max([6] + [min(40, max(map(len, c.text.split("\n")))) for row in t.rows for c in row.cells[x : x + 1]]) for x in range(wide)]
        # But never less than its longest word, as long as that fits.
        least = [12 + max([0] + [pdfmetrics.stringWidth(w, fonts().sans_bold, 9.5) for row in t.rows for c in row.cells[x : x + 1] for w in fonts().clean(c.text).split()]) for x in range(wide)]
        spare = room - sum(least)
        widths = [low + spare * n / sum(need) for low, n in zip(least, need)] if spare > 0 else [room * n / sum(need) for n in need]
        return Table(rows, colWidths=widths, spaceBefore=4, spaceAfter=10, style=TableStyle([
            ("LINEBELOW", (0, 0), (-1, -1), 0.5, HexColor("#c3ccd6")), ("LINEABOVE", (0, 0), (-1, 0), 0.5, HexColor("#c3ccd6")), ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 5), *painted]))

    story, number = [], 0
    for section in doc.sections[:1]:  # the letterhead
        for p in section.header.paragraphs:
            story += pictures(p, section.header.part)
            if p.text.strip():
                story.append(paragraph(p, 0))
        if story:
            story.append(Spacer(1, 14))
    for item in doc.iter_inner_content():
        if left <= 0:
            story.append(Paragraph("(This is only the first part. Download the file for the rest.)", _style("rest")))
            break
        if isinstance(item, WordTable):
            left -= sum(len(c.text) for row in item.rows for c in row.cells)
            story.append(table(item))
            continue
        left -= len(item.text)
        story += pictures(item, doc.part)
        number = number + 1 if item.style is not None and "Number" in item.style.name else 0
        if item.text.strip():
            story.append(paragraph(item, number))
    return _build(story)
