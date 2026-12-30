"""What came of meetings: to-dos that are followed, "not yet", and outcomes for the everyday ones."""
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from aiohttp import CookieJar  # noqa: E402
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402
from engine.web import OfficePC  # noqa: E402
from test_hr import go  # noqa: E402
from test_meetings import book, hold, world  # noqa: E402
from test_web import PASSWORD, bot  # noqa: E402
from test_world import make, run  # noqa: E402


class TodoTests(unittest.TestCase):
    def held(self, **kw):
        w, said, llm = world(promise_keep_chance=1.0, **kw)
        e = book(w)
        hold(w)
        return w, llm, lambda: w.cal.entry(e["id"])

    def deliver(self, w, llm, text):
        [p] = w.cal.promises()
        llm.reply = text
        w.clock[0] = int(p["deliver_at"]) + 1
        go(w, w.cal._promise_step(p))
        return p

    def test_the_meeting_keeps_its_notes_and_follows_its_todos(self):
        w, llm, e = self.held()
        self.assertIn("**Notes: engine review**", w.meetings.notes(e()))
        [t] = e()["todo"]
        self.assertEqual((t["what"], t["status"]), ("send the test plan", "open"))
        self.deliver(w, llm, "Here is the test plan: two burns, both short.")
        self.assertEqual(e()["todo"][0]["status"], "done")
        for i in range(40):  # promises don't stay on file for long, the outcome does
            w.cal.save([{**p, "id": f"x{i}", "status": "done"} for p in w.cal.entries() if p["kind"] == "promise"][:1] + w.cal.entries())
        self.assertEqual(e()["todo"][0]["status"], "done")

    def test_not_yet_is_not_done(self):
        w, llm, e = self.held()
        for n in range(2):
            p = self.deliver(w, llm, "Still waiting for Teo's numbers. [[NOT YET]]")
            [again] = w.cal.promises()
            self.assertEqual((again["id"], again["waited"]), (p["id"], n + 1))
            self.assertGreater(again["deliver_at"], w.now())
            self.assertLess(again["deliver_at"], again["deadline"])
            self.assertEqual(e()["todo"][0]["status"], "late")
            self.assertNotIn("[[", w.state.recent(p["ch"], 1)[0]["text"])
        self.deliver(w, llm, "Still waiting. [[NOT YET]]")  # not for ever
        self.assertEqual((w.cal.promises(), e()["todo"][0]["status"]), ([], "missed"))

    def test_missed_and_taken_up_again(self):
        w, llm, e = self.held()
        [p] = w.cal.promises()
        w.cal._update({**p, "keeps": False})
        w.clock[0] = int(p["deadline"]) + 1
        go(w, w.cal._promise_step({**p, "keeps": False}))
        [new] = w.cal.promises()
        self.assertEqual((e()["todo"][0]["id"], e()["todo"][0]["status"], e()["todo"][0]["by"]), (new["id"], "late", new["deadline"]))
        self.deliver(w, llm, "Here it is, all of it.")
        self.assertEqual(e()["todo"][0]["status"], "done")

    def test_nobody_needs_it_any_more(self):
        w, llm, e = self.held()
        self.deliver(w, llm, "PASS")
        self.deliver(w, llm, "PASS")
        self.assertEqual(e()["todo"][0]["status"], "dropped")

    def test_notes_from_before_the_calendar_kept_them(self):
        w, _, e = self.held()
        self.assertIn("**Notes", w.meetings.notes({k: v for k, v in e().items() if k != "notes"}))


class EverydayOutcomeTests(unittest.TestCase):
    """Tuesday 29 December, 11:00."""

    def setUp(self):
        self.w, self.said, self.llm = make(reply=self.answer, calendar_enabled=True, everyday_enabled=True, everyday_results=True, everyday_each=0, memory_enabled=True)
        self.day, self.extra = self.w.everyday, {}

    def answer(self, model, system, user):
        if "what came of ordinary meetings" not in system:
            return "[]"
        return json.dumps([{"id": i, "result": f"The label printer is broken, case {i}.", "action": {"who": "nova", "what": "Ask for a new printer."}, **self.extra} for i in re.findall(r"^\[(d\d+)\]", user, re.M)])

    def asked(self):
        return [u for _, s, u in self.llm.calls if "what came of ordinary meetings" in s]

    def meeting(self, people, key="one:nova:teo:2026-12-28", ago=1800, **kw):
        e = {**self.day._new(key, "One-on-one", people, self.w.now() - ago - 900, 15), **kw}
        self.day._save([*self.day.all(), e])
        return e["id"]

    def go(self):
        go(self.w, self.tick())

    async def tick(self):
        self.day.step()

    def get(self, i):
        return next(e for e in self.day.all() if e["id"] == i)

    def test_one_call_for_all_and_only_those_who_were_there_know(self):
        a, b = self.meeting(["nova", "teo"]), self.meeting(["vera", "marcus"], "own:2026-12-28")
        desk = self.meeting(["juno"], "own:2026-12-28", desk=True)
        self.go()
        self.assertEqual(len(self.asked()), 1)
        self.assertIn("label printer", self.get(a)["result"])
        self.assertEqual(self.get(a)["action"], "Dr. Nova Reyes: Ask for a new printer")
        self.assertNotIn("action", self.get(b))  # Nova wasn't there
        self.assertNotIn("result", self.get(desk))
        self.assertIn(a, self.w.state.memories("teo")[0]["text"])
        self.assertIn("Ask for a new printer", self.w.state.memories("teo")[0]["text"])
        self.assertEqual(self.w.state.memories("juno"), [])
        self.assertEqual(self.said, [])
        self.assertNotIn("touched", self.get(a))
        self.go()
        self.assertEqual(len(self.asked()), 1)

    def test_at_most_once_an_hour_and_the_next_one_goes_on_from_it(self):
        self.meeting(["nova", "teo"], ago=7200)
        self.go()
        self.meeting(["nova", "teo"], "one:nova:teo:2027-01-04")
        self.go()
        self.assertEqual(len(self.asked()), 1)
        self.w.clock[0] += 3601
        self.go()
        self.assertEqual(len(self.asked()), 2)
        self.assertRegex(self.asked()[1], r"Last time: The label printer is broken.*To do, Dr\. Nova Reyes: Ask")

    def test_nothing_private_goes_in(self):
        self.w.cal.add_promise(self.w.s.agent("nova"), self.w.s.channel("dm-nova") or self.w.s.channel("dm-dana"), "tomorrow 12:00", "SECRET raise for Teo")
        self.w.cal.add_promise(self.w.s.agent("nova"), self.w.s.channel("engineering"), "tomorrow 13:00", "valve report")
        self.w.state.add_memory("nova", "SECRET thought", 3, self.w.now())
        self.meeting(["nova", "teo"])
        self.go()
        self.assertNotIn("SECRET", self.asked()[0])
        self.assertIn("valve report", self.asked()[0])

    def test_figures_out_of_nowhere_and_nonsense(self):
        self.extra = {"result": "It will cost 48123 in total."}
        i = self.meeting(["nova", "teo"])
        self.go()
        self.assertEqual(self.get(i)["result"], "")
        self.assertEqual(self.w.state.memories("nova"), [])
        self.llm.reply = "I'd rather not."
        self.w.clock[0] += 3601
        j = self.meeting(["nova", "teo"], ago=60)
        self.go()
        self.assertNotIn("result", self.get(j))  # tried again later
        self.llm.reply = self.answer
        self.extra = {}
        self.go()
        self.assertNotIn("result", self.get(j))
        self.w.clock[0] += 3601
        self.go()
        self.assertTrue(self.get(j)["result"])

    def test_off_and_paused(self):
        self.meeting(["nova", "teo"])
        self.w.s.settings.everyday_results = False
        self.go()
        self.w.s.settings.everyday_results = True
        self.w.set_paused(True)
        self.go()
        self.assertEqual(self.asked(), [])


class PageTests(unittest.IsolatedAsyncioTestCase):
    async def test_what_the_calendar_shows(self):
        w, _, _ = make(calendar_enabled=True, everyday_enabled=True)
        e = w.cal.add_event(w.s.agent("nova"), None, "11:30-12:00", "review", live={"kind": "meeting", "boss": False, "agenda": []})
        w.cal._update({**e, "status": "done", "notes": "boardroom~bg1", "todo": [{"id": "c1", "who": "Nova", "what": "x", "status": "open"}]})
        w.state.add_message("boardroom~bg1", "system", "Meeting", "system", "**Notes: review**\nAll fine.", False, ts=w.now())
        w.everyday._save([{**w.everyday._new("own:x", "Call", ["vera"], w.now() - 3600, 15), "result": "They call back."}])
        c = TestClient(TestServer(OfficePC(bot(w), PASSWORD).app()), cookie_jar=CookieJar(unsafe=True))
        await c.start_server()
        self.addAsyncCleanup(c.close)
        self.assertEqual((await c.get(f"/api/calendar/{e['id']}/notes")).status, 401)
        await c.post("/api/login", json={"password": PASSWORD})
        shown = {x["title"]: x for x in (await (await c.get("/api/state")).json())["calendar"]}
        self.assertEqual((shown["review"]["held"], shown["review"]["todo"][0]["what"]), (True, "x"))
        self.assertEqual(shown["Call"]["result"], "They call back.")
        self.assertEqual((await (await c.get(f"/api/calendar/{e['id']}/notes")).json())["notes"], "**Notes: review**\nAll fine.")
        self.assertEqual((await c.get("/api/calendar/c99/notes")).status, 404)


if __name__ == "__main__":
    unittest.main()
