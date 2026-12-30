"""Logos, PDF layouts, and files shown as pictures of their pages."""
import io
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from docx import Document  # noqa: E402
from PIL import Image  # noqa: E402

from engine import brand, pages  # noqa: E402
from engine.docs import build_docx, sanitize_doc, sanitize_external  # noqa: E402
from engine.fonts import CantWrite, fonts  # noqa: E402
from engine.paper import build_external_pdf  # noqa: E402
from engine.reading import Unreadable, read_file  # noqa: E402
from engine.state import State  # noqa: E402
from test_docs import DOC, INVOICE, LETTER, ext_llm, llm  # noqa: E402
import test_web  # noqa: E402
from test_world import make, run  # noqa: E402

LOOK = {"symbol": "drop", "shape": "circle", "color": "#1F6F86", "lettering": "wide"}
CONTRACT = {"kind": "contract", "sender": {"name": "Orbital Harvest", "address_lines": ["Quay 4"]}, "subject": "Launch services", "reference": "OH-1", "body": ["What we agree."],
            "clauses": [{"heading": "Price", "text": "The price is <b>fixed</b> & final."}, {"heading": "Empty", "text": ""}, "nonsense"], "signatory": "M. Oduya"}


def pdf(d, **more):
    return build_external_pdf(sanitize_external(d), "Stellar Dynamics", "Boss", "Founder", "30 December 2026", **more)


class BrandTests(unittest.TestCase):
    def test_what_the_model_says_is_checked(self):
        self.assertEqual(brand.sanitize(LOOK, "x"), {**LOOK, "color": "#1f6f86"})
        for bad in (None, "x", [], {"symbol": "skull", "shape": 3, "color": "red; }", "lettering": None}):
            self.assertEqual(brand.sanitize(bad, "Acme"), brand.from_name("Acme"))
        self.assertNotEqual(brand.ink("#ffff00"), "#ffff00")  # unreadable on paper
        self.assertEqual(brand.ink("#000000"), "#000000")

    def test_a_look_is_kept(self):
        s = State()
        first = brand.keep(s, "Brightwater Ltd.", LOOK)
        self.assertEqual(brand.keep(s, "brightwater ltd", {"symbol": "star"}), first)
        self.assertIsNone(brand.known(s, brand.OWN))
        self.assertEqual(brand.keep(s, brand.OWN, None, "Stellar"), brand.from_name("Stellar"))

    def test_every_symbol_can_be_drawn(self):
        for symbol in brand.SYMBOLS:
            for shape in brand.SHAPES:
                png, ratio = brand.logo_png(brand.sanitize({"symbol": symbol, "shape": shape}, "x"), "A Very Long Company Name Of Many Words")
                self.assertTrue(png.startswith(b"\x89PNG") and ratio > 1)


class LayoutTests(unittest.TestCase):
    def test_every_kind(self):
        for d in (INVOICE, {**INVOICE, "kind": "quote"}, LETTER, {**LETTER, "kind": "permit"}, {**LETTER, "kind": "notice", "closing": "", "signatory": ""}, {**LETTER, "kind": "complaint"}, CONTRACT):
            text = read_file("a.pdf", pdf(d, note="Fictional document"))[0]
            for part in (sanitize_external(d)["sender"], "Stellar Dynamics", "Fictional document"):
                self.assertIn(part, text)

    def test_contract(self):
        text = read_file("a.pdf", pdf(CONTRACT))[0]
        self.assertIn("The price is <b>fixed</b> & final.", text)  # text is text, never markup
        self.assertIn("Signed for Stellar Dynamics", text)
        self.assertNotIn("Empty", text)
        self.assertEqual(sanitize_external({**LETTER, "clauses": CONTRACT["clauses"]})["clauses"], [])

    def test_the_longest_one_fits_on_pages(self):
        long = {**CONTRACT, "body": ["word " * 200] * 9, "clauses": [{"heading": "H" * 80, "text": "x" * 1200}] * 20, "sender": {"name": "W" * 80, "address_lines": ["W" * 80] * 4}, "signatory": "W" * 80}
        self.assertGreater(len(pages.page_sizes(pdf(long))), 2)
        many = {**INVOICE, "items": [{"description": "W" * 100, "quantity": 123456789, "unit_price": 987654321.12}] * 12}
        self.assertGreaterEqual(len(pages.page_sizes(pdf(many))), 1)

    def test_letters_that_are_not_there(self):
        self.assertEqual(fonts().clean("Fine \U0001f44d\ufe0f €5"), "Fine  €5")
        for text in ("\u4f60\u597d", "\u05e9\u05dc\u05d5\u05dd"):
            with self.assertRaises(CantWrite):
                fonts().clean(text)

    def test_a_language_without_letters_becomes_a_word_file(self):
        w, _, _ = make(reply=ext_llm({**LETTER, "body": ["\u4f60\u597d"]}))
        run(self.ask(w))
        self.assertTrue(w.files[0][2].endswith(".docx"))
        self.assertIn("\u4f60\u597d", read_file(*w.files[0][2:])[0])

    @staticmethod
    async def ask(w):
        await w.on_boss_message("mission-control", "@vera send me that")
        await w.drain()

    def test_the_company_gets_its_logo_with_its_first_document(self):
        w, _, calls = make(reply=llm({**DOC, "brand": LOOK}))
        run(self.ask(w))
        run(self.ask(w))
        self.assertEqual(brand.known(w.state, brand.OWN)["symbol"], "drop")
        asked = [u for _, s, u in calls.calls if "write documents" in s]
        self.assertEqual(["no logo yet" in u for u in asked], [True, False])
        section = Document(io.BytesIO(w.files[0][3])).sections[0]
        self.assertTrue(any("image" in r.reltype for r in section.header.part.rels.values()))

    def test_a_sender_keeps_its_logo(self):
        w, _, _ = make(reply=ext_llm({**LETTER, "brand": LOOK}))
        run(self.ask(w))
        self.assertEqual(json.loads(w.state.get("brands"))["northern range authority"]["symbol"], "drop")


class PageTests(unittest.TestCase):
    def memo(self):
        return build_docx(sanitize_doc(DOC), "Stellar Dynamics", "Vera", "COO", "today")

    def test_word_and_text_files(self):
        text = read_file("a.pdf", pages.as_pdf("memo.docx", self.memo()))[0]
        for part in ("Launch readiness memo", "The pad is ready.", "Range slot booked"):
            self.assertIn(part, text)
        self.assertIn("a <b> & c", read_file("a.pdf", pages.as_pdf("a.txt", b"a <b> & c\n\nd"))[0])

    def test_what_cannot_be_shown(self):
        for name, data in (("a.xlsx", b"PK"), ("a.zip", b"PK"), ("a.docx", b"nonsense"), ("a.txt", "\u4f60\u597d".encode())):
            with self.assertRaises(Unreadable):
                pages.as_pdf(name, data)
        with self.assertRaises(Unreadable):
            pages.page_sizes(b"nonsense")

    def test_a_picture_has_bounds(self):
        doc = pdf(LETTER)
        for asked, got in ((1, 200), (99999, 2000), (800, 800)):
            self.assertAlmostEqual(Image.open(io.BytesIO(pages.page_png(doc, 0, asked))).width, got, delta=2)
        for page in (-1, 1):
            with self.assertRaises(IndexError):
                pages.page_png(doc, page, 800)


class ViewerTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp, client, login = test_web.WebTests.asyncSetUp, test_web.WebTests.client, test_web.WebTests.login

    async def test_pages_over_http(self):
        fid = self.w.state.add_file(1.0, "vera", "Out", "Letter", "letter.pdf", pdf(LETTER))
        at = f"/api/files/chat/{fid}/pages"
        for path in (at, at + "/0?w=800"):
            self.assertEqual((await self.c.get(path)).status, 401)
        await self.login()
        d = await (await self.c.get(at)).json()
        self.assertEqual(d["pages"], [[595, 842]])
        r = await self.c.get(at + "/0?w=800")
        self.assertEqual((r.status, r.content_type), (200, "image/png"))
        self.assertTrue((await r.read()).startswith(b"\x89PNG"))
        for path, status in ((at + "/1?w=800", 404), (at + "/0", 400), (at + "/0?w=x", 400), (at + "?c=pirate_radio", 404), ("/api/files/chat/99/pages", 404), ("/api/files/mail/1/pages", 404)):
            self.assertEqual((await self.c.get(path)).status, status, path)

    async def test_files_that_cannot_be_shown_say_so(self):
        await self.login()
        for i, (name, data) in enumerate((("a.xlsx", b"PK"), ("a.docx", b"nonsense"), ("a.pdf", b"nonsense"))):
            fid = self.w.state.add_file(float(i), "vera", "Vera", "x", name, data)
            r = await self.c.get(f"/api/files/chat/{fid}/pages")
            self.assertEqual(r.status, 400)
            self.assertIn("Download it", (await r.json())["error"])
            self.assertEqual((await self.c.get(f"/api/files/chat/{fid}/pages/0?w=800")).status, 404)


if __name__ == "__main__":
    unittest.main()
