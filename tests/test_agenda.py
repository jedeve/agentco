import json
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine.agenda import hhmm, parse_when  # noqa: E402
from test_world import TUESDAY_11, make, run  # noqa: E402


def world(reply="ok", **kw):
    return make(reply=reply, calendar_enabled=True, **{"promise_keep_chance": 1.0, **kw})


def say_event(w, text="Sure. [[EVENT: 15:00-16:00 | design review with @Vera]]", agent="nova", ch="engineering"):
    w.llm.reply = text
    run(w.speak(w.s.agent(agent), w.s.channel(ch), "chatter"))


class ParseTests(unittest.TestCase):
    NOW = datetime.fromisoformat("2026-12-29T11:00:00+00:00")  # a Tuesday

    def p(self, text, **kw):
        r = parse_when(text, self.NOW, **kw)
        return None if r is None else (r[0].strftime("%a %H:%M"), r[1].strftime("%H:%M") if r[1] else None)

    def test_formats(self):
        self.assertEqual(self.p("15:00-16:00"), ("Tue 15:00", "16:00"))
        self.assertEqual(self.p("3pm"), ("Tue 15:00", None))
        self.assertEqual(self.p("3 to 4"), ("Tue 15:00", "16:00"))  # nobody meets at 3am
        self.assertEqual(self.p("tomorrow 09:30-10:30"), ("Wed 09:30", "10:30"))
        self.assertEqual(self.p("friday 14:00"), ("Fri 14:00", None))
        self.assertEqual(self.p("in 20 minutes"), ("Tue 11:20", None))
        self.assertEqual(self.p("in 2 hours for 30 minutes"), ("Tue 13:00", "13:30"))
        self.assertEqual(self.p("eod"), ("Tue 18:00", None))

    def test_past_times_roll_forward_and_junk_is_rejected(self):
        self.assertEqual(self.p("09:00"), ("Wed 09:00", None))  # already past today
        self.assertEqual(self.p("monday 09:00"), ("Mon 09:00", None))  # the next Monday, never the past
        for junk in ("", "soon", "whenever", "25:00", "15:70", "tomorrow", "next week"):
            self.assertIsNone(self.p(junk), junk)
        self.assertEqual(self.p("tomorrow", day_only_ok=True), ("Wed 11:00", None))


class LoosePromiseTests(unittest.TestCase):
    """Promises with a loose time, without a marker, or that need a colleague first."""
    NOW = datetime.fromisoformat("2026-12-29T11:00:00+00:00")  # a Tuesday

    def test_days_without_a_clock_time(self):
        def p(text, now=self.NOW):
            r = parse_when(text, now, day_only_ok=True)
            return r and r[0].strftime("%a %H:%M")

        for text in ("today", "later today", "end of today", "by the end of the day", "today eod", "sometime today", "tonight"):
            self.assertEqual(p(text), "Tue 18:00", text)
        self.assertEqual(p("this afternoon"), "Tue 17:00")
        self.assertEqual(p("tomorrow morning"), "Wed 12:00")
        self.assertEqual(p("end of tomorrow"), "Wed 18:00")
        self.assertEqual(p("friday"), "Fri 11:00")
        self.assertEqual(p("today", self.NOW.replace(hour=17, minute=50)), "Tue 18:50")
        self.assertEqual(p("today", self.NOW.replace(hour=22)), "Wed 11:00")
        self.assertIsNone(p("soon"))
        self.assertIsNone(parse_when("this afternoon", self.NOW))  # a meeting needs a real time

    def dm(self, found, says="I'll catch Vera today and come back to you with the number.", **kw):
        def reply(model, system, user):
            if "memory notebooks" in system:
                return json.dumps(found)
            if "comes to you in private" in user:
                return "Vera Okonkwo: We have 120,000 of headroom. [[PROMISE: 15:00 | x]]"
            return says

        w, said, llm = world(reply, memory_enabled=True, **kw)

        async def go():
            await w.on_boss_message("dm-dana", "Can you ask what is left in the budget?")
            await w.drain()
        run(go())
        return w, said, llm

    FOUND = {"promise": "the budget headroom", "who": "dana", "when": "later today", "ask": "vera"}

    def test_a_promise_without_a_marker_is_caught_and_the_colleague_is_really_asked(self):
        w, said, llm = self.dm([self.FOUND, {"who": "dana", "note": "Boss wants the headroom", "importance": 2}])
        [p] = w.cal.promises("dana")
        self.assertEqual((p["ask"], hhmm(p["deadline"], w.tz)), ("vera", "18:00"))
        self.assertTrue(any("wants the headroom" in x for x in w.memory_lines("dana")))
        self.assertIn("you don't have the answer", w.system_prompt(w.s.agent("dana")))
        w.clock[0] = int(p["deliver_at"]) + 1
        said.clear()
        self.assertTrue(run(w.cal.step()))
        self.assertEqual([x[:2] for x in said], [("dm-dana", "dana")])  # the talk with Vera stays out of sight
        ask, deliver = llm.calls[-2:]
        self.assertIn("You are Vera", ask[1])
        self.assertIn('who answered: "We have 120,000 of headroom."', deliver[2])
        self.assertEqual(w.cal.promises(), [])

    def test_a_marker_is_not_counted_twice(self):
        w, _, llm = self.dm([self.FOUND], says="Will do. [[PROMISE: today | the headroom number | @Vera]]")
        [p] = w.cal.promises("dana")
        self.assertEqual((p["what"], p["ask"]), ("the headroom number", "vera"))

    def test_nonsense_from_the_model_is_ignored(self):
        for bad in ({"promise": "x y z", "who": "teo"}, {"promise": "x y z", "who": ["dana"]}, {"promise": "the forecast", "who": "dana", "when": "next month"}, "text"):
            w, _, _ = self.dm([bad])
            self.assertEqual(w.cal.promises(), [], bad)

    def test_a_late_answer_is_looked_at_too(self):
        w, _, _ = self.dm([])
        ch = w.s.channel("dm-dana")
        w.llm.reply = lambda m, s, u: json.dumps([self.FOUND]) if "memory notebooks" in s else "I'll ask Vera and report back."
        run(w._late_reply(w.s.agent("dana"), ch, 60, [w.s.agent("dana")], False))
        self.assertEqual(len(w.cal.promises("dana")), 1)

    def test_a_colleague_who_is_away_or_does_not_answer(self):
        w, said, llm = self.dm([self.FOUND])
        [p] = w.cal.promises("dana")
        good, w.llm.reply = w.llm.reply, ""
        w.clock[0] = int(p["deliver_at"]) + 1
        said.clear()
        self.assertFalse(run(w.cal.step()))
        self.assertEqual(said, [])
        self.assertGreater(w.cal.promises("dana")[0]["deliver_at"], w.clock[0])  # asks again later
        w.llm.reply = good
        w.absence = lambda aid: {"until": w.clock[0] + 86400, "reason": "sick"} if aid == "vera" else None
        w.clock[0] += 601
        self.assertTrue(run(w.cal.step()))
        self.assertIn("You could not ask Vera", llm.calls[-1][2])


class EventTests(unittest.TestCase):
    def test_event_marker_creates_entry_with_attendees_and_never_leaks(self):
        w, said, _ = world()
        say_event(w)
        self.assertEqual(said[0][2], "Sure.")
        e = w.cal.entries()[0]
        self.assertEqual((e["kind"], e["agent"], e["with"]), ("event", "nova", ["vera"]))
        self.assertEqual(hhmm(e["start"], w.tz), "15:00")
        say_event(w)  # the same meeting said again is the same meeting
        self.assertEqual(len(w.cal.entries()), 1)

    def test_bad_times_and_disabled_calendar_store_nothing(self):
        w, said, _ = world()
        say_event(w, "ok [[EVENT: sometime | chat]] [[EVENT: 99:00 | x]]")
        self.assertEqual(w.cal.entries(), [])
        self.assertEqual(said[0][2], "ok")
        w2, _, _ = make(reply="ok [[EVENT: 15:00-16:00 | design review]]", calendar_enabled=False)
        run(w2.speak(w2.s.agent("nova"), w2.s.channel("engineering"), "chatter"))
        self.assertEqual(w2.cal.entries(), [])

    def test_people_in_a_meeting_are_away_then_back(self):
        w, _, llm = world()
        say_event(w, "Sure. [[EVENT: in 10 minutes | design review with @Vera]]")
        nova = w.s.agent("nova")
        self.assertIsNone(w.cal.in_meeting("nova"))
        w.clock[0] += 11 * 60
        self.assertIsNotNone(w.cal.in_meeting("nova"))
        self.assertIsNotNone(w.cal.in_meeting("vera"))  # attendees too
        members = w.s.members("boardroom")
        self.assertNotIn("vera", [a.id for a in w.present(members)])
        prompt = w.system_prompt(nova)
        self.assertIn("YOU ARE IN A MEETING until", prompt)
        self.assertIn("In a meeting right now", w.system_prompt(w.s.agent("marcus")))
        # addressed anyway: a very short reply and no extras offered
        llm.reply = "in a meeting, later"
        run(w.on_boss_message("engineering", "@nova status?"))
        self.assertIn("phone because you are in a meeting", llm.calls[-1][2])
        self.assertNotIn("SCHEDULE (rarely", llm.calls[-1][2])
        w.clock[0] += 3600
        self.assertIsNone(w.cal.in_meeting("nova"))
        self.assertIn("nova", [a.id for a in w.present(w.s.members("engineering"))])

    def test_recap_after_a_meeting_and_calendar_text(self):
        w, said, llm = world(meeting_recap_chance=1.0)
        say_event(w, "Sure. [[EVENT: in 10 minutes | design review with @Vera]]")
        self.assertIn("design review", w.cal.calendar_text())
        w.clock[0] += 11 * 60
        self.assertIn("▶ **now**", w.cal.calendar_text())
        self.assertEqual(w.cal.calendar_text("marcus").count("design review"), 0)
        w.clock[0] += 30 * 60  # just after it ended
        n = len(said)
        llm.reply = "That went long."
        self.assertTrue(run(w.cal.step()))
        self.assertEqual(said[n][2], "That went long.")
        self.assertIn("Nothing scheduled", w.cal.calendar_text())

    def test_boss_scheduled_meeting(self):
        w, _, _ = world()
        e = w.cal.add_event(w.s.agent("nova"), None, "in 30 minutes", "budget call @marcus", source="boss")
        self.assertEqual(e["with"], ["marcus"])
        self.assertIsNone(w.cal.add_event(w.s.agent("nova"), None, "garbage", "x"))


class PromiseTests(unittest.TestCase):
    def promise(self, w, text="I'll get you the numbers before 15:00. [[PROMISE: 15:00 | the cash forecast]]"):
        w.llm.reply = text
        run(w.speak(w.s.agent("marcus"), w.s.channel("finance"), "reply"))

    def test_promise_is_invisible_but_in_the_agents_own_prompt_and_memory(self):
        w, said, _ = world(memory_enabled=True)
        self.promise(w)
        self.assertEqual(said[0][2], "I'll get you the numbers before 15:00.")
        p = w.cal.promises("marcus")[0]
        self.assertLess(p["deliver_at"], p["deadline"])  # somewhere in the window, before the deadline
        self.assertNotIn("cash forecast", w.cal.calendar_text())
        self.assertIn("cash forecast", w.cal.calendar_text(hidden=True))
        self.assertIn("You promised to get back by today 15:00", w.system_prompt(w.s.agent("marcus")))
        self.assertNotIn("cash forecast", w.system_prompt(w.s.agent("vera")))
        self.assertTrue(any("cash forecast" in m for m in w.memory_lines("marcus")))

    def test_vague_or_impossible_promises_are_ignored_and_duplicates_collapse(self):
        w, _, _ = world()
        self.promise(w, "later [[PROMISE: soon | something]]")
        self.promise(w, "x [[PROMISE: 10:00 | already past?]]")  # rolls to tomorrow: still valid, fine
        before = len(w.cal.promises())
        self.promise(w, "x [[PROMISE: 10:00 | already past?]]")
        self.assertEqual(len(w.cal.promises()), before)

    def test_kept_promise_is_delivered_before_the_deadline_with_the_real_answer(self):
        w, said, llm = world()
        self.promise(w)
        p = w.cal.promises("marcus")[0]
        self.assertFalse(run(w.cal.step()))  # not yet
        w.clock[0] = int(p["deliver_at"]) + 1
        llm.reply = "Here is the forecast: runway looks fine."
        self.assertTrue(run(w.cal.step()))
        self.assertEqual(said[-1][2], "Here is the forecast: runway looks fine.")
        self.assertIn("Earlier you promised", llm.calls[-1][2])
        self.assertIn("the cash forecast", llm.calls[-1][2])
        self.assertLess(w.now(), p["deadline"])
        self.assertEqual(w.cal.promises(), [])
        self.assertFalse(run(w.cal.step()))  # delivered once only

    def test_delivery_is_postponed_until_after_a_meeting_that_ends_in_time(self):
        w, said, llm = world()
        self.promise(w)
        p = w.cal.promises("marcus")[0]
        w.cal.add_event(w.s.agent("marcus"), None, "in 1 minutes for 30 minutes", "call", source="boss")
        w.clock[0] = int(p["deliver_at"]) + 1
        w.cal.add_event(w.s.agent("marcus"), None, "in 0 minutes for 30 minutes", "call2", source="boss")
        ev = [e for e in w.cal.entries() if e["kind"] == "event"][-1]
        ev["start"], ev["end"] = w.now() - 60, w.now() + 1200
        w.cal.save([e if e["id"] != ev["id"] else ev for e in w.cal.entries()])
        n = len(said)
        self.assertFalse(run(w.cal.step()))
        self.assertEqual(len(said), n)
        self.assertGreaterEqual(w.cal.promises("marcus")[0]["deliver_at"], ev["end"])

    def test_missed_promise_is_admitted_and_creates_a_new_entry_for_the_next_workday(self):
        w, said, llm = world(promise_keep_chance=0.0)
        self.promise(w)
        p = w.cal.promises("marcus")[0]
        w.clock[0] = int(p["deliver_at"]) + 1
        self.assertFalse(run(w.cal.step()))  # not keeping it: silent until the deadline
        w.clock[0] = int(p["deadline"]) + 60
        llm.reply = "Sorry, didn't get to it, I'll have it tomorrow."
        self.assertTrue(run(w.cal.step()))
        self.assertIn("didn't manage it", llm.calls[-1][2])
        self.assertIn("tomorrow", llm.calls[-1][2])
        new = w.cal.promises("marcus")
        self.assertEqual(len(new), 1)
        self.assertEqual(new[0]["carried"], 1)
        d = datetime.fromtimestamp(new[0]["deadline"], w.tz)
        self.assertEqual((d.date() - w.local_now().date()).days, 1)
        self.assertGreaterEqual(d.hour, 9)
        self.assertEqual(new[0]["what"], "the cash forecast")

    def test_after_the_last_carry_they_apologise_and_drop_it(self):
        w, said, llm = world(promise_keep_chance=0.0, max_promise_carry=1)
        self.promise(w)
        for expect_final in (False, True):
            p = w.cal.promises("marcus")[0]
            w.clock[0] = int(p["deadline"]) + 60
            while w.phase() == "night":
                w.clock[0] += 3600
            w.llm.reply = "Sorry."
            self.assertTrue(run(w.cal.step()))
            self.assertEqual("won't happen unless asked again" in llm.calls[-1][2], expect_final)
        self.assertEqual(w.cal.promises(), [])

    def test_a_missed_deadline_while_sick_rolls_over_quietly(self):
        w, said, _ = world()
        self.promise(w)
        p = w.cal.promises("marcus")[0]
        w.state.put("absent:marcus", json.dumps({"until": p["deadline"] + 86400, "reason": "sick", "days": 2}))
        w.clock[0] = int(p["deadline"]) + 60
        n = len(said)
        self.assertFalse(run(w.cal.step()))
        self.assertEqual(len(said), n)
        new = w.cal.promises("marcus")[0]
        self.assertEqual(new["carried"], 1)
        self.assertGreater(new["deadline"], p["deadline"] + 86400 - 1)  # not before they are back

    def test_delivery_that_no_longer_matters_passes(self):
        w, said, llm = world()
        self.promise(w)
        p = w.cal.promises("marcus")[0]
        w.clock[0] = int(p["deliver_at"]) + 1
        llm.reply = "PASS"
        n = len(said)
        self.assertFalse(run(w.cal.step()))
        self.assertEqual(len(said), n)
        self.assertEqual(w.cal.promises("marcus")[0]["tries"], 1)

    def test_it_runs_from_the_normal_scheduler_tick(self):
        w, said, llm = world()
        self.promise(w)
        w.clock[0] = int(w.cal.promises("marcus")[0]["deliver_at"]) + 1
        llm.reply = "Delivered."
        self.assertTrue(run(w.chatter_tick()))
        self.assertEqual(said[-1][2], "Delivered.")

    def test_people_who_left_lose_their_entries(self):
        w, _, _ = world()
        self.promise(w)
        w.s.agents.remove(w.s.agent("marcus"))
        run(w.cal.step())
        self.assertEqual(w.cal.promises(), [])


if __name__ == "__main__":
    unittest.main()
