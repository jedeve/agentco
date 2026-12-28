import io
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from docx import Document  # noqa: E402

from engine.docs import invoice_totals, sanitize_doc, sanitize_external  # noqa: E402
from test_world import make, run  # noqa: E402

DOC = {"title": "Launch readiness memo", "filename": "Launch Readiness!", "sections": [
    {"heading": "Status", "paragraphs": ["The pad is ready."], "bullets": ["Engine test passed", "Range slot booked"]},
    {"heading": "", "paragraphs": [], "bullets": []},  # empty: dropped
]}


def llm(doc=DOC, marker="[[DOC: launch readiness memo]]"):
    def reply(model, system, user):
        if "write documents" in system:
            return doc if isinstance(doc, str) else json.dumps(doc)
        return f"Sure, sending it over. {marker}".strip()
    return reply


async def drain_all(w):
    await w.drain()


class DocTests(unittest.TestCase):
    def test_boss_asks_and_gets_a_real_docx(self):
        w, said, _ = make(reply=llm())

        async def go():
            await w.on_boss_message("mission-control", "@vera can you send me the launch readiness memo?")
            await w.drain()

        run(go())
        self.assertEqual(len(w.files), 1)
        _, who, name, data = w.files[0]
        self.assertEqual((who, name), ("vera", "launch-readiness.docx"))
        doc = Document(io.BytesIO(data))
        text = "\n".join(p.text for p in doc.paragraphs)
        self.assertIn("The pad is ready.", text)
        self.assertIn("Range slot booked", text)
        self.assertIn("recorded figures", text)
        self.assertEqual(doc.tables[0].rows[0].cells[0].text, "cash")  # real stats, written by code
        self.assertTrue(all("[[" not in t for _, _, t in said))
        self.assertIn("launch-readiness.docx", w.state.recent("mission-control", 1)[0]["text"])

    def test_bad_document_gets_a_friendly_failure_when_asked(self):
        for bad in ("garbage", "{}", {"title": "x", "sections": [{"heading": "h"}]}):
            w, said, _ = make(reply=llm(bad))

            async def go():
                await w.on_boss_message("mission-control", "@vera send me a memo")
                await w.drain()

            run(go())
            self.assertEqual(w.files, [])
            self.assertIn("didn't come out right", said[-1][2])

    def test_marker_is_stripped_and_ignored_when_disabled_or_unauthorised(self):
        w, said, _ = make(reply=llm(), docs_enabled=False)
        run(w.on_boss_message("mission-control", "@vera send me a memo"))
        self.assertEqual(w.files, [])
        self.assertTrue(all("[[" not in t for _, _, t in said))
        # an unprompted message may not attach a document unless the budget allows it
        w2, said2, _ = make(reply=lambda m, s, u: "Thinking about the memo. [[DOC: memo]]", max_docs_per_day=0)
        run(w2.speak(w2.s.agent("vera"), w2.s.channel("watercooler"), "chatter"))
        run(w2.drain())
        self.assertEqual(w2.files, [])
        self.assertEqual(said2[0][2], "Thinking about the memo.")

    def test_volunteered_document_is_offered_rarely_and_capped(self):
        w, said, calls = make(reply=llm(), doc_offer_chance=1.0, max_docs_per_day=1, doc_gap_minutes=60)
        ch, vera = w.s.channel("mission-control"), w.s.agent("vera")
        run(w.speak(vera, ch, "chatter"))
        self.assertIn("DOCUMENT (optional)", calls.calls[0][2])
        run(w.drain())
        self.assertEqual(len(w.files), 1)
        self.assertEqual(w.files[0][2], "launch-readiness.docx")
        w.clock[0] += 3 * 3600  # gap passed, but the daily cap is used up
        run(w.speak(vera, ch, "chatter"))
        self.assertNotIn("DOCUMENT (optional)", calls.calls[-1][2])
        run(w.drain())
        self.assertEqual(len(w.files), 1)

    def test_offer_never_in_boss_replies_or_without_a_front_end_or_when_sick(self):
        w, _, calls = make(reply=llm(), doc_offer_chance=1.0)
        run(w.on_boss_message("mission-control", "@vera hi"))
        self.assertNotIn("DOCUMENT (optional)", calls.calls[0][2])
        self.assertIn("DOCUMENT: if the boss asks", calls.calls[0][2])
        w.send_file = None
        self.assertFalse(w.doc_offer_open("chatter"))

    def test_failed_volunteer_document_is_silent(self):
        w, said, _ = make(reply=llm("garbage"), doc_offer_chance=1.0)
        run(w.speak(w.s.agent("vera"), w.s.channel("mission-control"), "chatter"))
        run(w.drain())
        self.assertEqual(w.files, [])
        self.assertEqual(len(said), 1)  # only the original message

    def test_sanitiser_bounds(self):
        d = sanitize_doc({"title": "T" * 500, "sections": [{"heading": "h", "paragraphs": ["p" * 5000] * 20, "bullets": ["b"] * 50}] * 20})
        self.assertLessEqual(len(d["title"]), 90)
        self.assertEqual(len(d["sections"]), 8)
        self.assertEqual(len(d["sections"][0]["paragraphs"]), 6)
        self.assertEqual(len(d["sections"][0]["paragraphs"][0]), 900)
        self.assertEqual(len(d["sections"][0]["bullets"]), 8)
        self.assertIsNone(sanitize_doc({"title": "x"}))
        self.assertIsNone(sanitize_doc("nope"))


INVOICE = {
    "kind": "invoice", "sender": {"name": "Brightwater Cryogenics Ltd", "address_lines": ["12 Dock Road", "Portlin"]},
    "subject": "Invoice 4471 - liquid oxygen", "reference": "INV-4471", "salutation": "Dear Boss,",
    "body": ["Please find our invoice for October."], "closing": "Regards,", "signatory": "A. Fenn, Accounts",
    "currency": "£", "items": [{"description": "Liquid oxygen, tonnes", "quantity": 3, "unit_price": 1250.5},
                               {"description": "Delivery", "quantity": 1, "unit_price": 199.99}],
    "tax_percent": 20, "due_days": 30, "filename": "Invoice 4471",
}
LETTER = {
    "kind": "letter", "sender": {"name": "Northern Range Authority", "address_lines": ["Range House"]},
    "subject": "Launch window notice", "reference": "NRA/22", "salutation": "Dear Founder,",
    "body": ["Your requested window is confirmed.", "Please file the safety case."], "closing": "Yours faithfully,", "signatory": "R. Hale",
}


def ext_llm(doc, marker="[[EXTERNAL: invoice from Brightwater Cryogenics]]"):
    def reply(model, system, user):
        if "arrive from outside" in system:
            return doc if isinstance(doc, str) else json.dumps(doc)
        return f"Let me check. {marker}"
    return reply


class ExternalDocTests(unittest.TestCase):
    def ask(self, w, text="@vera can you show me the invoice from our oxygen supplier?"):
        async def go():
            await w.on_boss_message("mission-control", text)
            await w.drain()

        run(go())

    def test_invoice_math_is_computed_by_code_and_file_is_labelled_fictional(self):
        w, said, _ = make(reply=ext_llm(INVOICE))
        self.ask(w)
        self.assertEqual(len(w.files), 1)
        self.assertEqual(w.files[0][2], "invoice-4471.docx")
        doc = Document(io.BytesIO(w.files[0][3]))
        text = "\n".join(p.text for p in doc.paragraphs)
        self.assertIn("Brightwater Cryogenics Ltd", text)
        self.assertIn("INVOICE", text)
        self.assertIn("Fictional document", text)
        cells = [c.text for r in doc.tables[0].rows for c in r.cells]
        # 3 x 1250.50 = 3751.50 + 199.99 = 3951.49; tax 20% = 790.30; total 4741.79
        for expected in ("£3,751.50", "£3,951.49", "£790.30", "£4,741.79"):
            self.assertIn(expected, cells)
        self.assertTrue(all("[[" not in t for _, _, t in said))

    def test_letter_has_sender_addressee_and_body_and_is_remembered(self):
        w, _, _ = make(reply=ext_llm(LETTER), memory_enabled=True)
        self.ask(w, "@vera is there a letter from the range authority?")
        doc = Document(io.BytesIO(w.files[0][3]))
        text = "\n".join(p.text for p in doc.paragraphs)
        for part in ("Northern Range Authority", "Boss, Founder & CEO", "Stellar Dynamics", "Please file the safety case.", "R. Hale"):
            self.assertIn(part, text)
        self.assertEqual(len(doc.tables), 0)
        self.assertEqual(w.inbox()[0]["sender"], "Northern Range Authority")
        self.assertIn("Northern Range Authority", " ".join(w.memory_lines("*")))

    def test_later_external_documents_see_earlier_ones(self):
        w, _, calls = make(reply=ext_llm(LETTER), memory_enabled=True)
        self.ask(w)
        self.ask(w, "@vera and anything else from them?")
        prompts = [u for _, s, u in calls.calls if "arrive from outside" in s]
        self.assertIn("none", prompts[0].split("do not contradict them or reuse their reference numbers):")[1][:12])
        self.assertIn("NRA/22", prompts[1])

    def test_bad_external_documents_fail_politely_and_invoice_needs_items(self):
        for bad in ("garbage", "{}", {**INVOICE, "items": []}, {"kind": "letter", "sender": {"name": ""}, "body": ["x"]}):
            w, said, _ = make(reply=ext_llm(bad))
            self.ask(w)
            self.assertEqual(w.files, [])
            self.assertIn("didn't come out right", said[-1][2])

    def test_sanitiser_bounds_and_computation(self):
        d = sanitize_external({**INVOICE, "tax_percent": 900, "currency": "BTC", "due_days": 9999,
                               "items": [{"description": "x", "quantity": -1, "unit_price": 5}, {"description": "ok", "quantity": 2, "unit_price": 10},
                                         {"description": "nan", "quantity": 1, "unit_price": float("nan")}]})
        self.assertEqual((d["tax_percent"], d["currency"], d["due_days"]), (30.0, "$", 120))
        self.assertEqual(len(d["items"]), 1)
        self.assertEqual(invoice_totals(d), ([20.0], 20.0, 6.0, 26.0))

    def test_the_character_can_volunteer_an_incoming_letter_within_the_budget(self):
        w, said, calls = make(reply=ext_llm(LETTER, "[[EXTERNAL: notice from the range authority]]"), doc_offer_chance=1.0)
        run(w.speak(w.s.agent("vera"), w.s.channel("mission-control"), "report", subject="A letter arrived from the range authority"))
        self.assertIn("[[EXTERNAL:", calls.calls[0][2])
        run(w.drain())
        self.assertEqual(len(w.files), 1)
        self.assertTrue(all("[[" not in t for _, _, t in said))
        w.clock[0] += 60  # inside the gap: no second one
        run(w.speak(w.s.agent("vera"), w.s.channel("mission-control"), "report", subject="again"))
        run(w.drain())
        self.assertEqual(len(w.files), 1)

    def test_external_documents_can_be_switched_off_with_docs(self):
        w, said, _ = make(reply=ext_llm(LETTER), docs_enabled=False)
        self.ask(w)
        self.assertEqual(w.files, [])
        self.assertTrue(all("[[" not in t for _, _, t in said))


if __name__ == "__main__":
    unittest.main()
