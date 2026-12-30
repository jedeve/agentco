"""The letters used in PDF files. Liberation (which looks like Arial and Times) is installed in the Docker image; elsewhere whatever is found, and otherwise
the letters every PDF reader has, which know no Greek or Cyrillic."""
from __future__ import annotations

import functools
import logging
import unicodedata
from pathlib import Path

log = logging.getLogger("agentco.fonts")
PLACES = ("/usr/share/fonts", "/usr/local/share/fonts", "~/.fonts", "~/.local/share/fonts", "/System/Library/Fonts", "/Library/Fonts", "C:/Windows/Fonts")
FAMILIES = {  # regular, bold, italic, bold italic; the first family that is there in full
    "sans": (("LiberationSans-Regular", "LiberationSans-Bold", "LiberationSans-Italic", "LiberationSans-BoldItalic"), ("arial", "arialbd", "ariali", "arialbi"),
             ("Arial", "Arial Bold", "Arial Italic", "Arial Bold Italic"), ("DejaVuSans", "DejaVuSans-Bold", "DejaVuSans", "DejaVuSans-Bold")),
    "serif": (("LiberationSerif-Regular", "LiberationSerif-Bold", "LiberationSerif-Italic", "LiberationSerif-BoldItalic"), ("times", "timesbd", "timesi", "timesbi"),
              ("Times New Roman", "Times New Roman Bold", "Times New Roman Italic", "Times New Roman Bold Italic"), ("DejaVuSerif", "DejaVuSerif-Bold", "DejaVuSerif", "DejaVuSerif-Bold")),
}
BUILT_IN = {"sans": ("Helvetica", "Helvetica-Bold", "Helvetica-Oblique", "Helvetica-BoldOblique"), "serif": ("Times-Roman", "Times-Bold", "Times-Italic", "Times-BoldItalic")}


class CantWrite(ValueError):
    """There are letters in this text that the fonts here don't have."""


class Fonts:
    def __init__(self):
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont

        files = {}
        for place in PLACES:
            root = Path(place).expanduser()
            if root.is_dir():
                for f in root.rglob("*.ttf"):
                    files.setdefault(f.stem, f)
        self.glyphs: list[set[int] | None] = []  # None: a built-in font
        for kind, families in FAMILIES.items():
            names = BUILT_IN[kind]
            for family in families:
                if all(n in files for n in family):
                    try:
                        faces = [TTFont(f"office-{kind}-{i}", str(files[n])) for i, n in enumerate(family)]
                    except Exception:  # a damaged font file
                        log.warning("Could not use the font %s", family[0], exc_info=True)
                        continue
                    for face in faces:
                        pdfmetrics.registerFont(face)
                    names = tuple(face.fontName for face in faces)
                    self.glyphs.append(set.intersection(*(set(face.face.charToGlyph) for face in faces)))
                    break
            else:
                self.glyphs.append(None)
            pdfmetrics.registerFontFamily(names[0], *names)
            for style, name in zip(("", "_bold", "_italic", "_bold_italic"), names):
                setattr(self, kind + style, name)

    def _has(self, c: str) -> bool:
        for known in self.glyphs:
            if known is None:
                try:
                    c.encode("cp1252")
                except UnicodeEncodeError:
                    return False
            elif ord(c) not in known:
                return False
        return True

    def clean(self, text: str) -> str:
        """The text without signs that can't be printed, such as emoji. Raises CantWrite if letters would go missing, or for writing that runs from right to left."""
        out = []
        for c in unicodedata.normalize("NFC", text):
            if unicodedata.bidirectional(c) in ("R", "AL"):
                raise CantWrite(c)
            if c in "\n\t" or self._has(c):
                out.append(c)
            elif unicodedata.category(c)[0] in "LMN":
                if c not in "\u200d\ufe0f\ufe0e\u20e3":  # glue between emoji
                    raise CantWrite(c)
            elif unicodedata.category(c) == "Zs":
                out.append(" ")
            elif unicodedata.category(c) == "Pd":
                out.append("-")
        return "".join(out)


@functools.lru_cache(maxsize=1)
def fonts() -> Fonts:
    return Fonts()
