"""First name in chat, full name in documents."""
import json
import sys
import unittest
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine.reading import read_file  # noqa: E402
from test_world import make, run  # noqa: E402

DOC = {"title": "Plan", "filename": "plan", "sections": [{"heading": "A", "paragraphs": ["Text."]}]}
LETTER = {"kind": "letter", "sender": {"name": "Orbit Supplies", "address_lines": []}, "subject": "Hi", "body": ["Text."], "filename": "l"}
SHEET = {"title": "Budget", "filename": "b", "tables": [{"name": "T", "columns": ["a", "b"], "rows": [["x", 1]]}]}


def world(last, reply):
    w, _, llm = make(reply=json.dumps(reply), docs_enabled=True)
    w.s.player_name, w.s.player_last_name = "Robin", last
    sent = []

    async def send_file(ch, agent, filename, data):
        sent.append(data)
    w.send_file = send_file
    return w, llm, sent


class PlayerNameTests(unittest.TestCase):
    def doc(self, last, kind):
        w, llm, sent = world(last, LETTER if kind == "external" else DOC)
        run(w._share_doc(w.s.agents[0], w.s.channel("boardroom"), "x", True, kind))
        return read_file("x.pdf" if kind == "external" else "x.docx", sent[0])[0], llm.calls[0][2]

    def test_documents_use_the_full_name(self):
        for kind, label in (("doc", "Prepared for"), ("external", "To:")):
            text, prompt = self.doc("Vale", kind)
            self.assertIn(f"{label} Robin Vale, ", text)
            self.assertIn("Robin Vale", prompt)

    def test_last_name_is_optional(self):
        self.assertIn("Prepared for Robin, ", self.doc("", "doc")[0])

    def test_chat_keeps_the_first_name(self):
        w, _, _ = world("Vale", {})
        p = w.system_prompt(w.s.agents[0])
        self.assertIn(f"The company founder is Robin ({w.s.player_title})", p)
        self.assertIn("in chat it's Robin.", p)
        w.s.player_last_name = ""
        self.assertNotIn("full name", w.system_prompt(w.s.agents[0]))


if __name__ == "__main__":
    unittest.main()
