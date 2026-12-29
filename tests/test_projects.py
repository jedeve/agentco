"""Projects: made up as the company goes, and what your decisions lead to. And the files you were given."""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine.projects import SYSTEM  # noqa: E402
from test_docs import DOC  # noqa: E402
from test_world import make, run  # noqa: E402

NEW = {"title": "Weather balloon launch", "about": "Fly a balloon for a school.", "customer": "Tarn Hill School", "owner": "nova", "team": ["teo", "ghost"], "channel": "engineering",
       "days": 7, "budget": 100000, "income": 200000, "good": {"reputation": 3, "cash": 9e9}, "bad": {"morale": -4}, "news": "Tarn Hill School wants a balloon."}
ASK = {"question": "Test again or fly now?", "options": [{"label": "Test again", "days": 2, "cost": 20000, "progress": 0, "risk": 0},
                                                          {"label": "Fly now", "days": 0, "cost": 0, "progress": 10, "risk": 80, "if_bad": "The balloon bursts."}]}


class ProjectTests(unittest.TestCase):
    def setUp(self):
        self.next, self.reply = NEW, "Sure thing."
        self.w, self.said, self.llm = make(reply=lambda m, system, u: json.dumps(self.next) if system.startswith(SYSTEM) else self.reply,
                                           projects_enabled=True, project_chance=1.0, max_projects=1, payroll_stat="cash", memory_enabled=True)
        self.nova = self.w.s.agent("nova")

    def step(self, **update):
        """The project's next update."""
        self.next = {"text": "The envelope arrived.", "progress": 20, "tell": True, **update}
        p = self.p
        self.w.clock[0] = int(max(self.w.now(), p["next"])) + 1
        return run(self.go(self.w.projects.step()))

    async def go(self, coro):
        out = await coro
        await self.w.drain()
        return out

    @property
    def p(self):
        return self.w.projects.all()[0]

    @property
    def cash(self):
        return self.w.state.stats()["cash"]

    def begin(self, **change):
        self.next = {**NEW, **change}
        self.assertTrue(run(self.go(self.w.projects.step())))

    def boss_hears(self, reply, agent=None, channel="engineering", mode="reply"):
        self.reply = reply
        run(self.go(self.w.speak(agent or self.nova, self.w.s.channel(channel), mode)))

    def test_one_starts_by_itself_and_code_checks_it(self):
        self.begin(budget=9e12, days="soon")
        p = self.p
        self.assertEqual((p["owner"], p["team"], p["ch"], p["budget"]), ("nova", ["teo"], "engineering", 500000))
        self.assertNotIn("cash", p["good"])
        self.assertEqual(self.w.projects._day(p["deadline"]), "Friday 01 January")  # at least three days
        self.assertEqual(self.said[0][:2], ("engineering", "nova"))
        self.assertIn("Weather balloon launch", self.w.system_prompt(self.w.s.agent("vera"), self.w.s.channel("boardroom"), "reply"))
        self.assertFalse(run(self.w.projects.step()))  # one is enough

    def test_nothing_usable_means_no_project(self):
        for bad in ({}, {**NEW, "owner": "ghost"}, {**NEW, "title": ""}):
            self.next = bad
            self.assertIsNone(run(self.w.projects.start()))
        self.assertEqual((self.w.projects.all(), self.said), ([], []))

    def test_work_costs_money_and_a_customer_pays_at_the_end(self):
        self.begin()
        start = self.cash
        self.assertTrue(self.step(progress=500))  # a jump is cut back
        self.assertEqual((self.p["progress"], start - self.cash), (30, 30000))
        for _ in range(3):
            self.step(progress=30)
        self.assertEqual((self.p["status"], self.cash - start), ("done", 100000))
        self.assertEqual(self.w.state.stats()["reputation"], 43)
        self.assertEqual(self.w.projects.lines(), [])
        self.assertIn("finished", self.w.state.ledger(1)[0]["reason"] + self.w.state.ledger(2)[1]["reason"])

    def test_late_pays_less_and_far_too_late_ends_it(self):
        self.begin()
        start = self.cash
        self.w.state.put("projects", json.dumps([self.p | {"progress": 90.0, "next": self.p["deadline"] + 2 * 86400}]))
        self.step(progress=20)
        self.assertEqual((self.p["status"], self.cash - start), ("done", 140000 - 10000))
        self.w.state.put("projects", json.dumps([self.p | {"status": "active", "progress": 10.0, "next": self.p["deadline"] + 30 * 86400}]))
        self.step(progress=5)
        self.assertEqual((self.p["status"], self.w.state.stats()["morale"]), ("failed", 66))

    def test_you_are_asked_and_your_choice_counts(self):
        self.begin()
        self.step(ask=ASK)
        self.assertEqual(self.p["ask"]["question"], "Test again or fly now?")
        self.assertEqual(self.said[-1][:2], ("engineering", "nova"))
        self.assertTrue(self.said[-1][2].startswith("@Boss"))
        self.assertFalse(run(self.w.projects.step()))  # they wait for you
        self.assertEqual(self.w.pick_responders(self.w.s.channel("engineering"), "take the time"), [self.nova])
        before, cash = self.p["deadline"], self.cash
        self.boss_hears("We'll test again. [[PROJECT: choose | p1 | 1]]")
        self.assertIsNone(self.p["ask"])
        self.assertGreaterEqual(self.p["deadline"], before + 2 * 86400)
        self.assertEqual(cash - self.cash, 20000)
        self.assertNotIn("[[", "".join(t for *_, t in self.said))

    def test_a_risk_can_backfire(self):
        self.begin()
        self.step(ask=ASK)
        self.w.rng.random = lambda: 0.1
        self.boss_hears("Up it goes! [[PROJECT: choose | p1 | 2]]")
        had = self.p["progress"]
        self.step(progress=25)
        self.assertIn("The balloon bursts.", self.llm.calls[-2][2] + self.llm.calls[-1][2] + "".join(c[2] for c in self.llm.calls))
        self.assertEqual((self.p["progress"], self.p["trouble"]), (had - 10, ""))

    def test_without_an_answer_they_choose(self):
        self.begin()
        self.step(ask=ASK)
        self.step(choice=99, progress=0)
        self.assertIsNone(self.p["ask"])
        self.assertIn("without an answer from the boss", self.p["wishes"][-1])

    def test_stop_change_and_who_may(self):
        self.begin()
        before = self.p["deadline"]
        self.boss_hears("Ok. [[PROJECT: stop | p1]]", agent=self.w.s.agent("marcus"), channel="finance")
        self.assertEqual(self.p["status"], "active")  # not Marcus's to pass on
        self.boss_hears("[[PROJECT: stop | p1]] nice day", mode="chatter")
        self.assertEqual(self.p["status"], "active")  # you said nothing
        self.boss_hears("A week more then. [[PROJECT: change | p1 | 7 days | 10,000 | use a bigger balloon]]")
        self.assertEqual((self.p["budget"], self.p["deadline"] >= before + 7 * 86400), (110000, True))
        self.boss_hears("Shame, but ok. [[PROJECT: stop | p1]]")
        self.assertEqual(self.p["status"], "stopped")

    def test_you_ask_for_one(self):
        self.boss_hears("Love it. [[PROJECT: new | a balloon for Tarn Hill School]]")
        self.assertEqual(self.p["title"], "Weather balloon launch")
        self.assertIn('asked for this project: "a balloon for Tarn Hill School"', "".join(c[2] for c in self.llm.calls))

    def test_deciding_by_mail(self):
        self.begin()
        self.w.mail.open, self.w.rng.random = True, lambda: 0.1
        self.reply = "Hi Boss,\n\nTest again or fly?\n\nNova"
        self.step(ask=ASK)
        [m] = self.w.state.mails(5)
        self.assertEqual((m["person"], m["subject"]), ("nova", "Weather balloon launch: your decision"))
        self.reply = "Hi Boss,\n\nThen we test.\n\nNova [[PROJECT: choose | p1 | 1]]"

        async def answer():
            self.w.mail.write("Test it again please.", reply_to=m["id"])
        run(self.go(answer()))
        self.assertIsNone(self.p["ask"])
        self.assertNotIn("[[", self.w.state.mails(1)[0]["body"])

    def test_the_owner_leaves(self):
        self.begin()
        self.w.s.agents.remove(self.nova)
        self.assertTrue(self.step())
        self.assertEqual(self.p["owner"], "teo")

    def test_a_company_without_money(self):
        self.w.state.db.execute("DELETE FROM stats WHERE key='cash'")
        self.w.s.settings.payroll_stat = ""
        self.begin()
        self.step(ask=ASK)
        self.assertEqual((self.p["budget"], self.p["income"], self.p["ask"]["options"][0]["cost"]), (0, 0, 0))


class FilesTests(unittest.TestCase):
    def test_files_from_chat_and_mail_in_one_place(self):
        w, _, _ = make(reply=json.dumps(DOC))
        vera, ch = w.s.agent("vera"), w.s.channel("boardroom")
        for where in ("chat", "mail", "both"):
            run(w._hand_over(vera, ch, where, "Memo", f"{where}.docx", b"PK" + where.encode(), "x"))
        self.assertEqual(sorted(f["name"] for f in w.state.files()), ["both.docx", "chat.docx", "mail.docx"])  # each once
        for f in w.state.files():
            self.assertEqual(w.state.file(f["place"], f["id"])[0], f["name"])
        for m in w.state.mails(5):
            w.state.update_mail(m["id"], deleted=1)
        self.assertEqual(len(w.state.files()), 3)
        self.assertIsNone(w.state.file("chat", 99))


if __name__ == "__main__":
    unittest.main()
