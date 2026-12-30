"""What a company looks like on paper: a logo, a colour and a kind of lettering.

The model picks from what is listed here (in the same answer as the document, so it costs no extra call) and code draws it. A company keeps its look
for good: yours is made with the first document somebody writes, an outside sender's with the first one they send. Without a usable choice it follows from the name."""
from __future__ import annotations

import functools
import json
import math
import random
import re

OWN = ""  # the key of your own company
SHAPES = ("none", "circle", "square")
LETTERING = ("modern", "classic", "wide")
COLORS = ("#1f4e79", "#7a2e2e", "#2f6b46", "#5b4a9c", "#8a5a12", "#1f6f86", "#3b4d63", "#a34a22", "#8c2f5c", "#444444")
MAX_KEPT = 300


def _star(n: int, outer: float, inner: float, turn: float = 90) -> list[tuple[float, float]]:
    return [(50 + r * math.cos(math.radians(turn + i * 180 / n)), 50 + r * math.sin(math.radians(turn + i * 180 / n))) for i, r in enumerate([outer, inner] * n)]


def _gear() -> list[tuple[float, float]]:
    out = []
    for i in range(8):
        for turn, r in ((-14, 34), (-9, 47), (9, 47), (14, 34)):
            a = math.radians(i * 45 + turn)
            out.append((50 + r * math.cos(a), 50 + r * math.sin(a)))
    return out


# On a field of 100 by 100, the origin at the bottom left. ("fill", path or points, ink) and ("line", path, width, ink), ("disc", x, y, r, ink), ("ring", x, y, rx, ry, turn, width, ink).
# Ink 1 is the logo's colour, ink 0 what is behind it.
SYMBOLS: dict[str, list[tuple]] = {
    "spaceship": [("fill", "M34 46 L16 18 L36 26 Z M66 46 L84 18 L64 26 Z", 1), ("fill", "M50 97 C72 76 71 44 65 24 L35 24 C29 44 28 76 50 97 Z", 1), ("disc", 50, 62, 8, 0), ("fill", "M42 19 L50 2 L58 19 Z", 1)],
    "planet": [("disc", 50, 50, 28, 1), ("ring", 50, 50, 47, 14, 20, 11, 0), ("ring", 50, 50, 47, 14, 20, 5, 1)],
    "star": [("fill", _star(5, 48, 20), 1)],
    "compass": [("ring", 50, 50, 44, 44, 0, 6, 1), ("fill", _star(4, 36, 9), 1)],
    "sun": [("fill", _star(12, 48, 34), 1), ("disc", 50, 50, 24, 0), ("disc", 50, 50, 18, 1)],
    "wave": [("line", f"M6 {y} C20 {y + 20} 34 {y + 20} 50 {y} C66 {y - 20} 80 {y - 20} 94 {y}", 10, 1) for y in (74, 50, 26)],
    "leaf": [("fill", "M12 12 C6 68 42 96 92 92 C94 44 68 6 12 12 Z", 1), ("line", "M12 12 C36 36 54 54 74 74", 5, 0)],
    "gear": [("fill", _gear(), 1), ("disc", 50, 50, 15, 0)],
    "bolt": [("fill", [(60, 97), (20, 44), (45, 44), (38, 3), (80, 58), (54, 58)], 1)],
    "drop": [("fill", "M50 97 C56 82 82 56 82 35 C82 16 67 4 50 4 C33 4 18 16 18 35 C18 56 44 82 50 97 Z", 1), ("line", "M32 36 C32 26 38 19 46 18", 5, 0)],
    "flame": [("fill", "M54 97 C58 72 84 62 82 34 C80 14 66 4 50 4 C32 4 18 15 18 35 C18 50 30 56 32 72 C43 66 50 80 54 97 Z", 1), ("fill", "M51 46 C54 36 64 32 63 21 C62 14 57 10 50 10 C43 10 37 15 37 22 C37 32 48 36 51 46 Z", 0)],
    "mountain": [("fill", [(3, 14), (38, 84), (55, 52), (66, 68), (97, 14)], 1), ("fill", [(38, 84), (28, 63), (35, 57), (40, 64), (47, 57), (50, 62)], 0)],
    "anchor": [("ring", 50, 84, 9, 9, 0, 6, 1), ("line", "M50 74 L50 8 M32 62 L68 62 M14 38 C16 18 32 8 50 8 C68 8 84 18 86 38", 8, 1)],
    "antenna": [("line", "M50 52 L30 6 M50 52 L70 6 M39 26 L61 26", 7, 1), ("disc", 50, 62, 9, 1), ("line", "M30 44 C20 54 20 70 30 80 M70 44 C80 54 80 70 70 80 M17 34 C3 50 3 74 17 90 M83 34 C97 50 97 74 83 90", 6, 1)],
    "shield": [("fill", "M50 96 C36 86 22 82 10 82 L10 48 C10 26 28 10 50 3 C72 10 90 26 90 48 L90 82 C78 82 64 86 50 96 Z", 1), ("line", "M30 50 L45 34 L71 64", 9, 0)],
    "scales": [("line", "M50 92 L50 10 M28 10 L72 10 M14 78 L86 78 M20 78 L8 44 M20 78 L32 44 M80 78 L68 44 M80 78 L92 44", 5, 1), ("fill", "M4 44 C8 28 32 28 36 44 Z M64 44 C68 28 92 28 96 44 Z", 1)],
    "columns": [("fill", [(50, 96), (94, 70), (6, 70)], 1), ("fill", "M14 64 L28 64 L28 24 L14 24 Z M43 64 L57 64 L57 24 L43 24 Z M72 64 L86 64 L86 24 L72 24 Z M4 18 L96 18 L96 6 L4 6 Z", 1)],
    "book": [("fill", "M47 82 C34 90 20 90 6 86 L6 18 C20 22 34 22 47 14 Z M53 82 C66 90 80 90 94 86 L94 18 C80 22 66 22 53 14 Z", 1)],
    "key": [("ring", 28, 62, 19, 19, 0, 11, 1), ("line", "M42 52 L88 16 M74 27 L84 40 M62 37 L70 48", 10, 1)],
    "cross": [("fill", "M36 95 L64 95 L64 64 L95 64 L95 36 L64 36 L64 5 L36 5 L36 36 L5 36 L5 64 L36 64 Z", 1)],
    "box": [("fill", [(50, 97), (91, 74), (91, 27), (50, 3), (9, 27), (9, 74)], 1), ("line", "M9 74 L50 50 L91 74 M50 50 L50 3", 5, 0)],
    "tree": [("fill", "M50 97 L22 62 L36 62 L14 32 L43 32 L43 4 L57 4 L57 32 L86 32 L64 62 L78 62 Z", 1)],
    "house": [("fill", "M50 94 L4 52 L16 52 L16 6 L84 6 L84 52 L96 52 Z", 1), ("fill", "M41 6 L59 6 L59 36 L41 36 Z", 0)],
    "bars": [("fill", "M8 6 L26 6 L26 40 L8 40 Z M32 6 L50 6 L50 62 L32 62 Z M56 6 L74 6 L74 50 L56 50 Z M80 6 L98 6 L98 92 L80 92 Z", 1)],
    "wheel": [("ring", 50, 50, 42, 42, 0, 9, 1), ("line", "M50 10 L50 90 M10 50 L90 50 M22 22 L78 78 M22 78 L78 22", 5, 1), ("disc", 50, 50, 11, 1)],
    "music": [("disc", 26, 20, 15, 1), ("disc", 74, 28, 15, 1), ("line", "M38 20 L38 82 L86 90 L86 28", 8, 1)],
    "hexagon": [("fill", [(50 + 48 * math.cos(math.radians(30 + 60 * i)), 50 + 48 * math.sin(math.radians(30 + 60 * i))) for i in range(6)], 1),
                ("fill", [(50 + 28 * math.cos(math.radians(30 + 60 * i)), 50 + 28 * math.sin(math.radians(30 + 60 * i))) for i in range(6)], 0)],
    "initials": [],  # the first letters of the name
}
ASK = (f'"brand": {{"symbol": "{"|".join(SYMBOLS)}", "shape": "{"|".join(SHAPES)}", "color": "#1f4e79", "lettering": "{"|".join(LETTERING)}"}}')


def ink(color) -> str | None:
    """A colour that can be read on white paper: too light a one is made darker."""
    if not (m := re.fullmatch(r"#?([0-9a-fA-F]{6})", str(color or "").strip())):
        return None
    rgb = [int(m[1][i : i + 2], 16) / 255 for i in (0, 2, 4)]
    light = lambda c: sum(k * (v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4) for k, v in zip((0.2126, 0.7152, 0.0722), c))  # noqa: E731
    while light(rgb) > 0.18:
        rgb = [v * 0.92 for v in rgb]
    return "#" + "".join(f"{round(v * 255):02x}" for v in rgb)


def from_name(name: str) -> dict:
    rng = random.Random(name.strip().lower())
    return {"symbol": "initials", "shape": rng.choice(("circle", "square")), "color": rng.choice(COLORS), "lettering": rng.choice(LETTERING)}


def sanitize(d, name: str) -> dict:
    out = from_name(name)
    if isinstance(d, dict):
        for key, allowed in (("symbol", SYMBOLS), ("shape", SHAPES), ("lettering", LETTERING)):
            if isinstance(d.get(key), str) and d[key].strip().lower() in allowed:
                out[key] = d[key].strip().lower()
        out["color"] = ink(d.get("color")) or out["color"]
    if out["symbol"] == "initials" and out["shape"] == "none":
        out["shape"] = "square"
    return out


def _key(name: str) -> str:
    return " ".join(re.sub(r"[^\w ]+", " ", name.lower()).split())


def known(state, name: str) -> dict | None:
    return json.loads(state.get("brands", "{}")).get(_key(name) if name else OWN)


def keep(state, name: str, given, full_name: str = "") -> dict:
    """How this sender looks (`name` OWN: your own company, called `full_name`). What was kept before wins over what is given now."""
    if (b := known(state, name)):
        return b
    kept = json.loads(state.get("brands", "{}"))
    b = sanitize(given, name or full_name)
    kept[_key(name) if name else OWN] = b
    while len(kept) > MAX_KEPT:
        kept.pop(next(k for k in kept if k != OWN))
    state.put("brands", json.dumps(kept))
    return b


def initials(name: str) -> str:
    words = [w for w in re.findall(r"\w+", name) if w.lower() not in ("the", "of", "and", "de", "het", "van", "ltd", "inc", "bv", "gmbh", "llc")] or [name or "?"]
    return "".join(w[0] for w in words[:2]).upper()


# --- drawing, on a reportlab canvas -------------------------------------------------------------------------
def _path(canvas, what):
    p = canvas.beginPath()
    if not isinstance(what, str):
        p.moveTo(*what[0])
        for point in what[1:]:
            p.lineTo(*point)
        p.close()
        return p
    for op, numbers in re.findall(r"([MLCZ])([^MLCZ]*)", what):
        n = [float(x) for x in numbers.split()]
        {"M": p.moveTo, "L": p.lineTo, "C": p.curveTo, "Z": p.close}[op](*n)
    return p


def draw_symbol(canvas, brand: dict, name: str, x: float, y: float, size: float, paper: str = "#ffffff") -> None:
    from reportlab.lib.colors import HexColor

    from .fonts import fonts

    color, behind = HexColor(brand["color"]), HexColor(paper)
    canvas.saveState()
    canvas.translate(x, y)
    canvas.scale(size / 100, size / 100)
    if brand["shape"] != "none":
        canvas.setFillColor(color)
        if brand["shape"] == "circle":
            canvas.circle(50, 50, 50, stroke=0, fill=1)
        else:
            canvas.roundRect(0, 0, 100, 100, 16, stroke=0, fill=1)
        color, behind = behind, color
        canvas.translate(21, 21)
        canvas.scale(0.58, 0.58)
    canvas.setLineCap(1)
    canvas.setLineJoin(1)
    if brand["symbol"] == "initials":
        text, font = fonts().clean(initials(name)) or "?", fonts().serif_bold if brand["lettering"] == "classic" else fonts().sans_bold
        wide = canvas.stringWidth(text, font, 100)
        high = min(100, 100 * 112 / max(wide, 1))
        canvas.setFillColor(color)
        canvas.setFont(font, high)
        canvas.drawCentredString(50, 50 - high * 0.35, text)
    for op, *a in SYMBOLS[brand["symbol"]]:
        tint = color if a[-1] else behind
        canvas.setFillColor(tint)
        canvas.setStrokeColor(tint)
        if op == "fill":
            canvas.drawPath(_path(canvas, a[0]), stroke=0, fill=1)
        elif op == "line":
            canvas.setLineWidth(a[1])
            canvas.drawPath(_path(canvas, a[0]), stroke=1, fill=0)
        elif op == "disc":
            canvas.circle(a[0], a[1], a[2], stroke=0, fill=1)
        else:
            cx, cy, rx, ry, turn, width = a[:6]
            canvas.saveState()
            canvas.translate(cx, cy)
            canvas.rotate(turn)
            canvas.setLineWidth(width)
            canvas.ellipse(-rx, -ry, rx, ry, stroke=1, fill=0)
            canvas.restoreState()
    canvas.restoreState()


def _lettering(canvas, brand: dict, name: str, width: float, high: float) -> tuple[str, float, float, list[str]]:
    """(font, size, space between letters, lines): the name as large as it fits, on one line or two."""
    from .fonts import fonts

    font = fonts().serif_bold if brand["lettering"] == "classic" else fonts().sans_bold
    text = fonts().clean(name) or "?"
    text = text.upper() if brand["lettering"] == "wide" else text
    gap = 0.12 if brand["lettering"] == "wide" else 0
    long = lambda s: canvas.stringWidth(s, font, 1) + gap * len(s)  # noqa: E731
    words = text.split()
    one = min(high * 0.52, width / long(text))
    if len(words) > 1:
        halves = min(([" ".join(words[:i]), " ".join(words[i:])] for i in range(1, len(words))), key=lambda h: max(map(long, h)))
        two = min(high * 0.40, width / max(map(long, halves)))
        if two > one:
            return font, two, gap * two, halves
    return font, one, gap * one, [text]


def draw_logo(canvas, brand: dict, name: str, x: float, y: float, high: float, width: float, align: str = "left") -> float:
    """Symbol and name, with (x, y) the lower left corner of the space for it. Returns how wide it became."""
    from reportlab.lib.colors import HexColor

    space = high * 0.28
    font, size, gap, lines = _lettering(canvas, brand, name, width - high - space, high)
    wide = high + space + max(canvas.stringWidth(s, font, size) + gap * (len(s) - 1) for s in lines)
    x += {"left": 0, "center": (width - wide) / 2, "right": width - wide}[align]
    draw_symbol(canvas, brand, name, x, y, high)
    step = size * 1.12
    canvas.saveState()  # the space between letters would stay on otherwise
    base = y + high / 2 + step * (len(lines) - 1) / 2 - size * 0.35
    for i, s in enumerate(lines):
        t = canvas.beginText(x + high + space, base - i * step)
        t.setFont(font, size)
        t.setCharSpace(gap)
        t.setFillColor(HexColor(brand["color"]))
        t.textOut(s)
        canvas.drawText(t)
    canvas.restoreState()
    return wide


@functools.lru_cache(maxsize=32)
def _logo_png(brand: tuple, name: str) -> tuple[bytes, float]:
    import io

    from reportlab.pdfgen.canvas import Canvas

    from .pages import page_png

    b, high = dict(brand), 40
    wide = draw_logo(Canvas(io.BytesIO()), b, name, 0, 0, high, 320)  # only to measure
    buf = io.BytesIO()
    c = Canvas(buf, pagesize=(wide + 2, high))
    draw_logo(c, b, name, 0, 0, high, 320)
    c.save()
    return page_png(buf.getvalue(), 0, 900), (wide + 2) / high


def logo_png(brand: dict, name: str) -> tuple[bytes, float]:
    """The logo as a picture, for in a Word file, and how much wider than high it is."""
    return _logo_png(tuple(sorted(brand.items())), name)
