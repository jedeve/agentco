import json
import re
import sys
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine.everyday import AWAY_MINUTES, WEEKS  # noqa: E402
from test_world import make, run  # noqa: E402

DAY = 86400


def answer(model, system, user):
    """A model that gives everybody asked for two entries a day."""
    if "FILL IN THE CALENDARS OF" not in user:
        return "ok"
    days = re.findall(r"(\d{4}-\d\d-\d\d) \(", user)
    ids = re.findall(r"^\[([\w-]+)\]", user.split("FILL IN THE CALENDARS OF")[1], re.M)
    return json.dumps([x for i, a in enumerate(ids) for d in days for x in (
        {"who": [a, ids[i - 1]], "kind": "meeting", "day": d, "at": "10:30", "minutes": 30, "what": f"Drawing review {a}"},
        {"who": [a], "kind": "desk", "day": d, "at": "14:00", "minutes": 60, "what": f"Write test notes {a}"})])


class EverydayTests(unittest.TestCase):
    """Tuesday 29 December, 11:00."""

    def setUp(self):
        self.w, self.said, self.llm = make(reply=answer, calendar_enabled=True, everyday_enabled=True, promise_keep_chance=1.0)
        self.day, self.cal = self.w.everyday, self.w.cal

    def go(self):
        async def both():
            self.day.step()
            await self.w.drain()
        run(both())

    def filled(self):
        self.go()
        self.go()

    def asked(self):
        return [u for _, _, u in self.llm.calls if "FILL IN THE CALENDARS OF" in u]

    def test_everybody_has_something_every_day_and_later_weeks_are_emptier(self):
        self.filled()
        for a in self.w.s.agents:
            for d in (1, 2, 6, 7, 8):  # wednesday, thursday, and next week
                start = self.w.now() - 11 * 3600 + d * DAY
                self.assertGreaterEqual(len(self.day.view(a.id, start, start + DAY)), 2, (a.id, d))
        self.assertGreater(len(self.day.view(since=self.w.now(), until=self.w.now() + 7 * DAY)), len(self.day.view(since=self.w.now() + 14 * DAY, until=self.w.now() + 21 * DAY)))
        self.assertTrue(self.day.view(since=self.w.now() + (WEEKS - 1) * 7 * DAY))

    def test_a_stand_up_is_in_the_morning_or_not_at_all(self):
        self.w.clock[0] += 3 * 3600  # 14:00
        self.go()
        times = [datetime.fromtimestamp(e["start"], self.w.tz) for e in self.day.view() if e["key"].startswith("daily")]
        self.assertTrue(times)
        self.assertTrue(all(t.hour < 12 for t in times))

    def test_nobody_is_in_two_places_and_not_away_for_too_long(self):
        self.filled()
        for a in self.w.s.agents:
            mine, away = self.day.view(a.id), {}
            for x, y in zip(mine, mine[1:]):
                self.assertLessEqual(x["end"], y["start"])
            for e in mine:
                d = datetime.fromtimestamp(e["start"], self.w.tz)
                self.assertLess(d.weekday(), 5)
                self.assertTrue(9 <= d.hour < 18)
                if not e.get("desk"):
                    away[d.date()] = away.get(d.date(), 0) + (e["end"] - e["start"]) / 60
            self.assertLessEqual(max(away.values()), AWAY_MINUTES)

    def test_each_week_is_asked_once_and_a_new_colleague_is_added(self):
        self.filled()
        n = len(self.asked())
        self.go()
        self.assertEqual(len(self.asked()), n)
        full = json.loads(self.w.state.get("everyday_filled"))
        self.w.state.put("everyday_filled", json.dumps({k: [i for i in v if i != "teo"] for k, v in full.items()}))
        self.go()
        self.assertEqual(len(self.asked()), n + 1)
        self.assertIn("[teo]", self.asked()[-1].split("FILL IN THE CALENDARS OF")[1])
        self.assertNotIn("[vera]", self.asked()[-1].split("FILL IN THE CALENDARS OF")[1])

    def test_a_useless_answer_waits_an_hour(self):
        self.llm.reply = "no idea"
        self.go()
        self.go()
        self.assertEqual(len(self.asked()), 1)
        self.w.clock[0] += 3700
        self.go()
        self.assertEqual(len(self.asked()), 2)

    def test_no_calls_when_paused_or_without_the_rest(self):
        self.w.s.settings.everyday_each = 0
        self.go()
        self.assertEqual(self.asked(), [])
        self.assertTrue(self.day.view())  # the standing meetings need no model
        self.w.s.settings.everyday_enabled = False
        self.assertEqual(self.day.view(), [])

    def meeting(self, aid="teo"):
        """An everyday meeting tomorrow, with the clock set to the middle of it."""
        self.filled()
        e = next(e for e in self.day.view(aid, self.w.now() + 13 * 3600) if not e.get("desk") and len(e["with"]) == 1)
        self.w.clock[0] = int(e["start"]) + 300
        return e

    def test_away_during_a_meeting_but_not_at_their_desk(self):
        self.meeting()
        self.assertIsNotNone(self.cal.in_meeting("teo"))
        self.assertEqual(self.w.status_of("teo")[2], "In a meeting")
        self.assertIsNone(self.cal.in_meeting("teo", everyday=False))
        desk = next(e for e in self.day.view("teo", self.w.now()) if e.get("desk"))
        self.w.clock[0] = int(desk["start"]) + 300
        self.assertIsNone(self.cal.in_meeting("teo"))

    def test_it_gives_way_to_what_is_real(self):
        e = self.meeting()
        self.w.clock[0] = int(e["start"]) - 3600
        when = datetime.fromtimestamp(e["start"], self.w.tz).strftime("%H:%M")
        real = self.cal.add_event(self.w.s.agent("teo"), None, when, "Insurer visit", others=[], movable=True)
        self.assertEqual(real["start"], e["start"])  # not pushed to another time
        self.assertNotIn(e["id"], [x["id"] for x in self.day.view()])
        self.assertEqual(self.cal.clash_text(real), "")
        self.cal._update({**real, "status": "cancelled"})
        self.assertIn(e["id"], [x["id"] for x in self.day.view()])

    def test_a_promise_is_not_late_because_of_it(self):
        e = self.meeting()
        self.w.clock[0] = int(e["start"]) - 1800
        p = self.cal.add_promise(self.w.s.agent("teo"), self.w.s.channel("engineering"), "in 35 minutes", "the pressure numbers")
        self.w.clock[0] = int(e["start"]) + 60
        self.cal._update({**p, "deliver_at": self.w.now() - 1})
        self.assertIsNotNone(self.cal.in_meeting("teo"))
        run(self.cal.step())
        self.assertEqual(self.cal.entry(p["id"])["status"], "done")

    def test_the_boss_can_have_one_removed_and_it_stays_away(self):
        self.filled()
        a, ch = self.w.s.agent("nova"), self.w.s.channel("engineering")
        e = next(e for e in self.day.view("nova", self.w.now()) if e["key"].startswith("leads"))
        self.w.clock[0] = int(e["start"]) - 3600
        self.assertIn(f"{e['id'][-4:]}: Leads meeting", self.cal.change_rule(a, ch))
        self.assertEqual(self.cal.change(a, ch, f"remove | {e['id'][-4:]}"), "")
        self.day._planned = None
        self.go()
        self.assertNotIn(e["key"], [x["key"] for x in self.day.view()])

    def test_a_change_of_supervisor_changes_the_standing_meetings(self):
        self.filled()
        ones = lambda: {frozenset((e["agent"], *e["with"])) for e in self.day.view(since=self.w.now()) if e["key"].startswith("one:")}  # noqa: E731
        self.assertIn({"nova", "teo"}, ones())
        before = {e["id"] for e in self.day.view() if e["key"].startswith("leads")}
        self.w.s.agent("teo").reports_to = "vera"
        self.go()
        self.assertNotIn({"nova", "teo"}, ones())
        self.assertIn({"vera", "teo"}, ones())
        self.assertEqual({e["id"] for e in self.day.view() if e["key"].startswith("leads")}, before)

    def test_fewer_meetings_means_fewer(self):
        self.go()
        n = len(self.day.view())
        self.w.policy.put({"meetings": "fewer"})
        self.go()
        self.assertLess(len([e for e in self.day.view() if not e["key"].startswith("own")]), n)

    def test_holidays_and_sick_people(self):
        self.w.holiday_name = lambda d: "New Year's Day" if (d.month, d.day) == (1, 1) else None
        self.filled()
        self.assertFalse([e for e in self.day.view() if datetime.fromtimestamp(e["start"], self.w.tz).strftime("%d-%m") == "01-01"])
        self.w.state.put("absent:teo", json.dumps({"until": self.w.now() + 2 * DAY, "reason": "sick"}))
        self.assertEqual(self.day.view("teo", self.w.now(), self.w.now() + DAY), [])

    def test_they_know_their_own_day_and_you_can_list_it(self):
        self.filled()
        s = self.cal.prompt_section(self.w.s.agent("teo"))
        self.assertIn("Write test notes teo", s)
        self.assertNotIn("Write test notes vera", s)
        self.assertIn("Write test notes teo", self.cal.calendar_text("teo"))
        self.assertNotIn("Write test notes", self.cal.calendar_text())

    def test_saying_it_in_the_chat_does_not_make_a_second_one(self):
        self.filled()
        e = next(e for e in self.day.view("teo", self.w.now() + 13 * 3600) if e["title"].startswith("Write test"))
        when = datetime.fromtimestamp(e["start"], self.w.tz).strftime("tomorrow %H:%M")
        self.assertIsNone(self.cal.add_event(self.w.s.agent("teo"), None, when, "write the test notes"))

    def test_junk_is_left_out(self):
        self.llm.reply = json.dumps([{"who": ["ghost"], "day": "2026-12-30", "at": "10:00", "what": "Haunting"}, "x", {"who": 3}, {"who": ["teo"], "day": "2030-01-01", "at": "10:00", "what": "Far away"},
                                     {"who": ["teo", "ghost"], "day": "2026-12-30", "at": "10:00", "minutes": "long", "what": "Valve check"}])
        self.go()
        self.assertEqual([(e["title"], e["with"]) for e in self.day.view() if e["key"].startswith("own")], [("Valve check", [])])


if __name__ == "__main__":
    unittest.main()
