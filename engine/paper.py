"""Documents from outside as PDF files that look like what they are: an invoice, a quote, a contract, a permit or notice, a letter.

Everything in them was cleaned first (docs.sanitize_external) and the sums are made by code. How a sender looks comes from engine/brand.py."""
from __future__ import annotations

import io
import math
import random
from xml.sax.saxutils import escape

from .brand import draw_logo, from_name
from .fonts import fonts
from .language import Translate, english

BILLS, OFFICIAL = ("invoice", "quote"), ("notice", "permit")
TITLES = {"invoice": "INVOICE", "quote": "QUOTE", "contract": "CONTRACT", "notice": "NOTICE", "permit": "PERMIT"}
MARGIN, TOP, BOTTOM = 62, 128, 78
GREY = "#5f6770"


def _amount(v: float, cur: str) -> str:
    return f"{cur}{v:,.2f}"


def scribble(canvas, name: str, x: float, y: float, wide: float = 120, high: float = 34) -> None:
    """Somebody's signature: always the same one for the same name."""
    from reportlab.lib.colors import HexColor

    rng = random.Random("signature " + name.strip().lower())
    canvas.saveState()
    canvas.translate(x, y)
    canvas.rotate(rng.uniform(1, 6))
    canvas.setStrokeColor(HexColor(rng.choice(("#1b2f7a", "#1a1a2e", "#23408e"))))
    canvas.setLineCap(1)
    canvas.setLineJoin(1)
    canvas.setLineWidth(1.25)
    steps = max(5, min(11, len(name) // 2 + 2))
    step = wide / (steps + 1)
    p = canvas.beginPath()
    px, py = 0.0, high * rng.uniform(0.1, 0.3)
    p.moveTo(px, py)
    for i in range(steps):
        big = i == 0 or (i == steps // 2 and rng.random() < 0.8)  # the capitals
        top = high * (rng.uniform(0.85, 1.05) if big else rng.uniform(0.3, 0.55))
        nx, ny = px + step * (1.5 if big else rng.uniform(0.7, 1.1)), high * rng.uniform(0.05, 0.22)
        lean = step * rng.uniform(0.2, 0.9)
        p.curveTo(px + lean, py + top * 0.5, px + step * 0.9 + lean, top * 1.15, px + step * 0.5, top)
        p.curveTo(px - lean * 0.3, top * 0.75, nx - step * 0.6, ny - high * rng.uniform(0, 0.25), nx, ny)
        px, py = nx, ny
    p.curveTo(px + step, py + high * 0.3, px + step * 1.5, py, px + step * 2, py + high * rng.uniform(0.1, 0.4))
    canvas.drawPath(p, stroke=1, fill=0)
    if rng.random() < 0.6:  # a line under it
        p = canvas.beginPath()
        p.moveTo(step, -high * 0.1)
        p.curveTo(wide * 0.4, -high * 0.22, wide * 0.7, high * 0.02, wide * 0.95, -high * 0.05)
        canvas.setLineWidth(0.9)
        canvas.drawPath(p, stroke=1, fill=0)
    canvas.restoreState()


def stamp(canvas, brand: dict, name: str, date: str, x: float, y: float, r: float = 46) -> None:
    """A round office stamp with its middle at (x, y)."""
    from reportlab.lib.colors import HexColor

    rng = random.Random("stamp " + name)
    canvas.saveState()
    canvas.translate(x, y)
    canvas.rotate(rng.uniform(-16, 14))
    canvas.setStrokeColor(HexColor(brand["color"]))
    canvas.setFillColor(HexColor(brand["color"]))
    canvas.setStrokeAlpha(0.72)
    canvas.setFillAlpha(0.72)
    canvas.setLineWidth(2)
    canvas.circle(0, 0, r)
    canvas.setLineWidth(0.8)
    canvas.circle(0, 0, r * 0.66)
    font, size = fonts().sans_bold, r * 0.2
    text = " ".join(fonts().clean(name).upper().split())[:44]
    around = math.radians(300)
    size = min(size, size * around * r * 0.76 / max(1, canvas.stringWidth(text, font, size) * 1.12))
    turn = sum(canvas.stringWidth(c, font, size) for c in text) * 1.12 / (r * 0.76) / 2
    for c in text:
        w = canvas.stringWidth(c, font, size) * 1.12 / (r * 0.76)
        canvas.saveState()
        canvas.rotate(math.degrees(turn - w / 2))
        canvas.setFont(font, size)
        canvas.drawCentredString(0, r * 0.76, c)
        canvas.restoreState()
        turn -= w
    small = min(r * 0.2, r * 0.2 * r * 1.15 / max(1, canvas.stringWidth(date, font, r * 0.2)))
    canvas.setFont(font, small)
    canvas.drawCentredString(0, -small * 0.35, date)
    canvas.setLineWidth(0.8)
    for dy in (small * 1.1, -small * 1.1):
        canvas.line(-r * 0.5, dy, r * 0.5, dy)
    canvas.restoreState()


def build_external_pdf(data: dict, company: str, boss: str, boss_title: str, date: str, t: Translate = english, brand: dict | None = None, note: str = "") -> bytes:
    """`note`: the small line at the bottom of every page. Raises fonts.CantWrite if the letters for this language aren't there."""
    from reportlab.lib.colors import HexColor, white
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.platypus import BaseDocTemplate, Flowable, Frame, KeepTogether, NextPageTemplate, PageTemplate, Paragraph, Spacer, Table, TableStyle

    from .docs import invoice_totals

    f, sender, kind = fonts(), data["sender"], data["kind"]
    brand = brand or from_name(sender)
    main, grey = HexColor(brand["color"]), HexColor(GREY)
    pale = HexColor("#" + "".join(f"{round(255 - (255 - int(brand['color'][i : i + 2], 16)) * 0.09):02x}" for i in (1, 3, 5)))
    W, H = A4
    room = W - 2 * MARGIN
    serif = brand["lettering"] == "classic" or kind in OFFICIAL or kind == "contract"
    body, bold = (f.serif, f.serif_bold) if serif else (f.sans, f.sans_bold)
    size = 11 if serif else 10
    middle = kind in OFFICIAL or kind == "contract" or (kind not in BILLS and random.Random(sender).random() < 0.3)

    def style(name="text", **more):
        return ParagraphStyle(name, **{"fontName": body, "fontSize": size, "leading": size * 1.42, "spaceAfter": 8, "splitLongWords": 1, **more})

    def text(s: str, *a, **more) -> Paragraph:
        return Paragraph(escape(f.clean(s)).replace("\n", "<br/>"), style(*a, **more))

    small = {"fontSize": 9, "leading": 12.5, "spaceAfter": 0}

    # --- the paper itself ---
    def footer(c, doc) -> None:
        c.saveState()
        c.setStrokeColor(main)
        c.setLineWidth(0.7)
        c.line(MARGIN, 56, W - MARGIN, 56)
        c.setFillColor(grey)
        c.setFont(f.sans, 7.5)
        c.drawString(MARGIN, 45, f.clean(", ".join([sender, *data["address"]]))[:110])
        if note:
            c.setFont(f.sans_italic, 6)
            c.setFillGray(0.55)
            c.drawString(MARGIN, 24, f.clean(note)[:200])
        c.restoreState()

    def first(c, doc) -> None:
        c.saveState()
        top = H - 84
        if middle:
            draw_logo(c, brand, sender, MARGIN, top, 44, room, "center")
            c.setFillColor(grey)
            c.setFont(f.sans, 8.5)
            c.drawCentredString(W / 2, top - 15, f.clean("  \u00b7  ".join(data["address"]))[:120])
            c.setStrokeColor(main)
            c.setLineWidth(1.6)
            c.line(MARGIN, top - 25, W - MARGIN, top - 25)
            c.setLineWidth(0.5)
            c.line(MARGIN, top - 28, W - MARGIN, top - 28)
        else:
            c.setFillColor(main)
            c.rect(0, H - 9, W, 9, stroke=0, fill=1)
            draw_logo(c, brand, sender, MARGIN, top, 44, room * 0.62)
            c.setFillColor(grey)
            c.setFont(f.sans, 8.5)
            for i, line in enumerate(data["address"]):
                c.drawRightString(W - MARGIN, top + 34 - i * 11.5, f.clean(line)[:60])
        c.restoreState()
        footer(c, doc)

    class Numbered(Canvas):  # "page 1 of 3" is only known at the end
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            self.done = []

        def showPage(self):
            self.done.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            for state in self.done:
                self.__dict__.update(state)
                if len(self.done) > 1:
                    self.setFont(f.sans, 7.5)
                    self.setFillColor(grey)
                    self.drawRightString(W - MARGIN, 45, f.clean(t("Page {page} of {pages}", page=self._pageNumber, pages=len(self.done))))
                super().showPage()
            super().save()

    class Signature(Flowable):
        def wrap(self, *_):
            return 130, 42

        def draw(self):
            scribble(self.canv, data["signatory"] or sender, 2, 9)

    class Stamp(Flowable):
        """Takes no room: it is put on top of what is there, like a real one."""

        def wrap(self, *_):
            return 0, 0

        def draw(self):
            stamp(self.canv, brand, sender, f.clean(date), room - 70, -8)

    # --- what is on it ---
    to = t("To: {boss}", boss=f"{boss}, {boss_title}") + f"\n{company}"
    title = t(TITLES[kind]) if kind in TITLES else ""
    story: list = [NextPageTemplate("later")]
    facts = [(t("Date"), date)] + ([(t("Number"), data["reference"])] if data["reference"] else [])

    def grid(rows, widths, *rules, **more) -> Table:
        return Table(rows, colWidths=widths, style=TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0), *rules]), hAlign="LEFT", **more)

    if kind in BILLS:
        story.append(text(title, fontName=bold, fontSize=24, leading=30, textColor=main, spaceAfter=10))
        meta = grid([[text(k, **small, textColor=grey), text(v, **small, fontName=bold)] for k, v in facts], [70, room * 0.42 - 70], ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 3))
        story += [grid([[text(to, spaceAfter=0), meta]], [room * 0.58, room * 0.42]), Spacer(1, 16)]
        if data["subject"]:
            story.append(text(data["subject"], fontName=bold))
    elif title:
        story.append(text(title, fontName=bold, fontSize=18, leading=24, alignment=1, textColor=main, spaceAfter=4))
        if data["subject"]:
            story.append(text(data["subject"], fontName=bold, alignment=1, fontSize=size + 1, spaceAfter=12))
        if kind == "contract":
            story += [text(" \u00b7 ".join(v for _, v in facts), alignment=1, textColor=grey, spaceAfter=14, fontSize=9),
                      grid([[text(sender + "\n" + "\n".join(data["address"]), spaceAfter=0), text(to, spaceAfter=0)]], [room / 2, room / 2],
                           ("LINEABOVE", (0, 0), (-1, 0), 0.6, main), ("LINEBELOW", (0, 0), (-1, -1), 0.6, main), ("TOPPADDING", (0, 0), (-1, -1), 8), ("BOTTOMPADDING", (0, 0), (-1, -1), 10)),
                      Spacer(1, 14)]
        else:
            rows = [[text(k, **small, textColor=grey), text(v, **small, fontName=bold)] for k, v in facts] + [["", text(to, **small)]]
            story += [grid(rows, [90, room - 90], ("BOX", (0, 0), (-1, -1), 0.7, main), ("BACKGROUND", (0, 0), (-1, -1), pale), ("LEFTPADDING", (0, 0), (-1, -1), 10),
                           ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)), Spacer(1, 16)]
    else:
        story += [text(to, spaceAfter=14), text(date, spaceAfter=14)]
        if data["subject"]:
            story.append(text(data["subject"], fontName=bold, spaceAfter=3 if data["reference"] else 12))
        if data["reference"]:
            story.append(text(t("Reference: {reference}", reference=data["reference"]), textColor=grey, spaceAfter=12, fontSize=9))

    if data["salutation"]:
        story.append(text(data["salutation"]))
    story += [text(p, alignment=4 if kind == "contract" else 0) for p in data["body"]]
    for i, clause in enumerate(data.get("clauses") or [], 1):
        head = text(f"{i}.  {clause['heading']}".strip(), fontName=bold, spaceBefore=6, spaceAfter=3, keepWithNext=1)
        story += [head, text(clause["text"], alignment=4, leftIndent=18)]

    if data["items"]:
        cur = data["currency"]
        amounts, sub, tax, total = invoice_totals(data)
        right = {"alignment": 2, "spaceAfter": 0, "fontSize": 9.5, "leading": 13}
        left = {**right, "alignment": 0}
        rows = [[text(t(h), **(right if i else left), fontName=bold, textColor=white) for i, h in enumerate(("Description", "Qty", "Unit price", "Amount"))]]
        rows += [[text(it["description"], **left), text(f"{it['quantity']:g}", **right), text(_amount(it["unit_price"], cur), **right), text(_amount(a, cur), **right)] for it, a in zip(data["items"], amounts)]
        n = len(rows)
        extra = [(t("Subtotal"), sub)] + ([(t("Tax ({percent}%)", percent=f"{data['tax_percent']:g}"), tax)] if tax else [])
        rows += [["", "", text(label, **right, textColor=grey), text(_amount(v, cur), **right)] for label, v in extra]
        rows.append(["", "", text(t("TOTAL"), **right, fontName=bold), text(_amount(total, cur), **right, fontName=bold)])
        story += [Spacer(1, 6), grid(rows, [room - 230, 40, 90, 100], ("BACKGROUND", (0, 0), (-1, 0), main), ("LEFTPADDING", (0, 0), (0, -1), 8), ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                                     ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6), ("LINEBELOW", (0, 1), (-1, n - 1), 0.4, HexColor("#cfd6dd")),
                                     ("BACKGROUND", (2, -1), (-1, -1), pale), ("LINEABOVE", (2, -1), (-1, -1), 1, main), repeatRows=1), Spacer(1, 14)]
    if data["due_days"] and kind == "invoice":
        rng = random.Random("account " + sender)  # an account number no bank has: too short, and always the same for this sender
        account = f"{rng.randrange(1000, 9999)} {rng.randrange(1000, 9999)} {rng.randrange(10, 99)}"
        lines = [text(t("Payment due within {days} days.", days=data["due_days"]), spaceAfter=3, fontName=bold)]
        lines.append(text(" \u00b7 ".join([sender, f"{t('Account')} {account}", *([data["reference"]] if data["reference"] else [])]), **small))
        story += [KeepTogether(grid([[lines]], [room], ("BACKGROUND", (0, 0), (-1, -1), pale), ("LINEBEFORE", (0, 0), (0, -1), 3, main), ("LEFTPADDING", (0, 0), (-1, -1), 12),
                                    ("TOPPADDING", (0, 0), (-1, -1), 8), ("BOTTOMPADDING", (0, 0), (-1, -1), 9))), Spacer(1, 14)]

    if kind == "contract":  # two places to sign; theirs is done already
        def place(who: str, name: str, signed: bool):
            return [text(t("Signed for {name}", name=who), **small, textColor=grey), Signature() if signed else Spacer(1, 42),
                    grid([[text(name, **small)]], [room / 2 - 24], ("LINEABOVE", (0, 0), (-1, 0), 0.7, HexColor("#333333")), ("TOPPADDING", (0, 0), (-1, -1), 4))]

        story.append(KeepTogether([Spacer(1, 18), grid([[place(sender, data["signatory"] or sender, True), place(company, f"{boss}, {boss_title}", False)]], [room / 2, room / 2])]))
    elif data["closing"] or data["signatory"]:
        end = [text(data["closing"], spaceAfter=0)] if data["closing"] else []
        end += [Stamp()] if kind in OFFICIAL else []
        end += [Signature()] if data["signatory"] and kind not in BILLS else [Spacer(1, 4)]
        end += [text(data["signatory"])] if data["signatory"] else []
        story.append(KeepTogether([Spacer(1, 6), *end]))
    elif kind in OFFICIAL:
        story.append(KeepTogether([Spacer(1, 60), Stamp(), Spacer(1, 60)]))

    buf = io.BytesIO()
    doc = BaseDocTemplate(buf, pagesize=A4, title=f.clean(data["title"]), author=f.clean(sender), pageTemplates=[
        PageTemplate("first", [Frame(MARGIN, BOTTOM, room, H - TOP - BOTTOM, 0, 0, 0, 0)], onPage=first),
        PageTemplate("later", [Frame(MARGIN, BOTTOM, room, H - 60 - BOTTOM, 0, 0, 0, 0)], onPage=footer)])
    doc.build(story, canvasmaker=Numbered)
    return buf.getvalue()
