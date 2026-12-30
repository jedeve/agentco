"""The company language and the setup script."""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from docx import Document
from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine import company_setup as cs  # noqa: E402
from engine import language  # noqa: E402
from engine.reading import read_file  # noqa: E402
from engine.scenario import load_scenario  # noqa: E402
from test_player_name import DOC, LETTER, SHEET  # noqa: E402
from test_world import make, run  # noqa: E402

DUTCH = {s: s.replace("Prepared for", "Opgesteld voor").replace("To:", "Aan:").replace("INVOICE", "FACTUUR").replace("Allocation", "Verdeling").replace("TOTAL", "TOTAAL") for s in language.LABELS}


def person(name, **kw):
    return {"name": name, "role": f"{name} job", "personality": "Nice. Goal: win.", "reports_to": "boss", "salary": 60000, "channels": ["orders"], **kw}


def draft(**kw):
    return {
        "tagline": "Bread.", "setting": "A bakery.", "cash": 10, "reputation": 40,
        "channels": [{"id": "Orders", "topic": "Orders"}, {"id": "baking", "topic": "Dough"}, {"id": "café", "topic": "Fun", "social": True}],
        "people": [person("Ada Bun", hr=True), person("Ben Rye", reports_to="Ada"), person("Zoë Oat", team_size=3, team_salary=30000)], **kw,
    }


ANSWERS = {"company": "Crumb & Co", "about": "a bakery", "language": "Dutch", "tone": "light", "first": "Robin", "last": "Vale", "title": "Owner", "people": 3, "wishes": ""}


class LanguageTests(unittest.TestCase):
    def test_every_model_call_gets_the_rule(self):
        w, _, llm = make()
        w.s.language = "Dutch"
        run(w.on_boss_message("boardroom", "hoi"))
        run(w.complete("m", "sys", "u", 5))
        self.assertTrue(llm.calls and all("this company works in Dutch" in c[1] for c in llm.calls))

    def test_english_adds_nothing(self):
        for name in ("", "English", "en"):
            self.assertEqual(language.rule(name), "")

    def shared(self, data, kind, table=True):
        w, _, llm = make(reply=json.dumps(data), docs_enabled=True)
        w.s.language, sent = "Dutch", []
        if table:
            w.state.put("labels:dutch", json.dumps(DUTCH))

        async def send_file(ch, agent, filename, blob):
            sent.append(blob)
        w.send_file = send_file
        a, ch = w.s.agents[0], w.s.channel("boardroom")
        run(w._share_sheet(a, ch, "x") if kind == "sheet" else w._share_doc(a, ch, "x", True, kind))
        return sent[0], w

    def test_documents_use_translated_labels(self):
        text = "\n".join(p.text for p in Document(io.BytesIO(self.shared(DOC, "doc")[0])).paragraphs)
        self.assertIn("Opgesteld voor ", text)
        invoice = {**LETTER, "kind": "invoice", "items": [{"description": "x", "quantity": 2, "unit_price": 3}]}
        text = read_file("x.pdf", self.shared(invoice, "external")[0])[0]
        for word in ("Aan: ", "FACTUUR", "TOTAAL"):
            self.assertIn(word, text)
        sheet = {**SHEET, "allocation": {"base_stat": "cash", "items": [{"item": "a", "percent": 1}, {"item": "b", "percent": 1}]}}
        self.assertEqual(load_workbook(io.BytesIO(self.shared(sheet, "sheet")[0])).sheetnames[0], "Verdeling")

    def test_failed_translation_falls_back_to_english_and_is_not_kept(self):
        async def broken(*a):
            raise RuntimeError("limit")
        w, _, _ = make()
        w.s.language, w.llm.complete = "Dutch", broken
        self.assertEqual(run(language.labels(w))("To: {boss}", boss="R"), "To: R")
        self.assertIsNone(w.state.get("labels:dutch", None))

    def test_translation_is_made_once(self):
        w, _, llm = make(reply=json.dumps({str(i): DUTCH[s] for i, s in enumerate(language.LABELS)}))
        w.s.language = "Dutch"
        for _ in range(2):
            self.assertEqual(run(language.labels(w))("To: {boss}", boss="R"), "Aan: R")
        self.assertEqual(len(llm.calls), 1)

    def test_broken_placeholders_stay_english(self):
        i = language.LABELS.index("To: {boss}")
        for bad in ("Aan: {baas}", "Aan:", "Aan: {boss", "Aan: {boss.x}", "{} {boss}"):
            self.assertEqual(language.clean_labels(json.dumps({str(i): bad}))["To: {boss}"], "To: {boss}")

    def test_all_labels_and_dates_format(self):
        kw = dict.fromkeys(("recipient", "company", "boss", "reference", "percent", "days", "author", "when", "stat", "name", "page", "pages", "value"), "x")
        for s in language.LABELS:
            language.english(s, **kw)
        self.assertEqual(language.date_text(date(2026, 12, 28), language.english, True), "Monday 28 December 2026")


class SetupTests(unittest.TestCase):
    def test_build_repairs_small_mistakes(self):
        d = cs.build(ANSWERS, draft())
        self.assertEqual([c["id"] for c in d["channels"]], ["orders", "baking", "cafe"])
        self.assertEqual([p["id"] for p in d["agents"]], ["ada", "ben", "zoe"])
        self.assertEqual([p["reports_to"] for p in d["agents"]], ["player", "ada", "player"])
        for c in d["channels"]:
            self.assertGreaterEqual(sum(c["id"] in p["channels"] for p in d["agents"]), 2)
        self.assertEqual(d["stats"]["cash"], 270000)  # a year of salaries
        cs.check_loads(cs.to_yaml(d))

    def test_reporting_circle_is_broken(self):
        d = draft()
        d["people"][0]["reports_to"] = "Ben"
        cs.check_loads(cs.to_yaml(cs.build(ANSWERS, d)))

    def test_unusable_drafts_are_refused(self):
        same = draft(people=[person("Ada A", hr=True), person("Ada B"), person("Cy C")])
        boss = draft(people=[person("Robin X", hr=True), person("Bo B"), person("Cy C")])
        no_hr = draft(people=[person("Al A"), person("Bo B"), person("Cy C")])
        for bad in (same, boss, no_hr, draft(channels=[]), draft(people=[]), []):
            with self.assertRaises(cs.SetupError):
                cs.build(ANSWERS, bad)

    def setup_run(self, root, inputs, replies):
        calls = []

        class LLM:
            async def complete(self, model, system, user, tokens):
                calls.append((system, user))
                return replies.pop(0)
        out = io.StringIO()
        with mock.patch("builtins.input", side_effect=inputs), mock.patch("getpass.getpass", side_effect=["tok"]), contextlib.redirect_stdout(out):
            code = cs.run(root, LLM)
        return code, calls, out.getvalue()

    def test_whole_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = "# my notes\nDISCORD_TOKEN=secret\nDISCORD_GUILD_ID=123456789012345678\nOWNER_ID=\nCLAUDE_CODE_OAUTH_TOKEN=\nTZ=\nSCENARIO=old\n"
            (root / ".env").write_text(env)
            (root / "scenarios" / "old").mkdir(parents=True)
            (root / "scenarios" / "old" / "scenario.yaml").write_text("company: Old Co\n")
            inputs = ["abc", "111111111111111111", "Mars/Base", "Europe/Amsterdam",  # .env, with two mistakes
                      "old co", "Crumb & Co", "a bakery", "Dutch", "", "Robin", "Vale", "", "3", "",
                      "more drama", "", "maybe", "next"]
            with mock.patch.dict("os.environ"):
                code, calls, out = self.setup_run(root, inputs, ["nonsense", json.dumps(draft()), json.dumps(draft(tagline="Drama."))])
            self.assertEqual(code, 0, out)
            self.assertIn("rejected", calls[1][1])
            self.assertIn("more drama", calls[2][1])
            self.assertIn("works in Dutch", calls[0][0])
            s = load_scenario(root / "scenarios" / "crumb_co")
            self.assertEqual((s.company, s.tagline, s.language, s.player_full_name), ("Crumb & Co", "Drama.", "Dutch", "Robin Vale"))
            text = (root / ".env").read_text()
            self.assertEqual(text, "# my notes\nDISCORD_TOKEN=secret\nDISCORD_GUILD_ID=123456789012345678\nOWNER_ID=111111111111111111\n"
                                   "CLAUDE_CODE_OAUTH_TOKEN=tok\nTZ=Europe/Amsterdam\nSCENARIO=old,crumb_co\n")
            self.assertNotIn("secret", out)
            self.assertEqual((root / "scenarios" / "old" / "scenario.yaml").read_text(), "company: Old Co\n")

    def test_stopping_saves_no_company(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".env").write_text("DISCORD_TOKEN=a\nDISCORD_GUILD_ID=1\nOWNER_ID=1\nCLAUDE_CODE_OAUTH_TOKEN=x\nTZ=UTC\n")
            base = ["Crumb & Co", "a bakery", "", "", "Robin", "", "", "3", ""]
            with mock.patch.dict("os.environ"):
                self.assertEqual(self.setup_run(root, [*base, "q"], [json.dumps(draft())])[0], 1)
                self.assertEqual(self.setup_run(root, [*base, "n"], ["x", "x"])[0], 1)
                self.assertEqual(self.setup_run(root, ["Crumb", KeyboardInterrupt()], [])[0], 1)
            self.assertFalse((root / "scenarios").exists())


if __name__ == "__main__":
    unittest.main()
