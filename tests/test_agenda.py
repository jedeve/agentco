import json
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine.agenda import hhmm, parse_when  # noqa: E402
from test_hr import go  # noqa: E402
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


class ClashTests(unittest.TestCase):
    """Two meetings at the same time. TUESDAY_11 is a Tuesday, 11:00."""

    def setUp(self):
        self.w, self.said, self.llm = world()
        self.cal, self.ch = self.w.cal, self.w.s.channel("engineering")
        self.add("nova", "15:00-16:00", "Budget talk", ["vera"])

    def add(self, who, when, title, others=(), **kw):
        return self.cal.add_event(self.w.s.agent(who), self.ch, when, title, others=list(others), **kw)

    def at(self, e):
        return self.cal.when_text(e), e["end"] - e["start"]

    def chat(self, text, agent="teo"):
        self.llm.reply = lambda m, s, u: text if "Let the boss (or the channel) know" not in u else "It moved."
        go(self.w, self.w.speak(self.w.s.agent(agent), self.ch, "chatter"))

    def told(self):
        return [u for _, _, u in self.llm.calls if "Let the boss (or the channel) know" in u]

    def test_a_clash_moves_to_when_everybody_is_free_and_is_told(self):
        self.add("teo", "16:00-16:40", "Test run")
        self.chat("Let's meet. [[EVENT: 15:30-16:30 | engine review with @nova]]")
        e = self.cal.entries()[-1]
        self.assertEqual(self.at(e), ("today 16:45", 3600))
        [u] = self.told()
        self.assertIn("could not be today 15:30, because Dr. Nova Reyes and Teo Lindqvist already had something then. It is now today 16:45", u)
        self.assertNotIn("Budget talk", u.split("know the following")[1])
        self.assertEqual(self.cal.clashes(e), [])

    def test_no_clash_changes_nothing(self):
        self.chat("Ok. [[EVENT: 16:00-17:00 | engine review with @nova]]")  # right after the other one
        self.assertEqual(self.at(self.cal.entries()[-1]), ("today 16:00", 3600))
        self.assertEqual(self.told(), [])

    def test_the_same_meeting_said_by_the_other_person_is_not_a_second_one(self):
        self.chat("See you then! [[EVENT: 15:00 | budget talk with @nova]]", "vera")
        self.assertEqual(len(self.cal.entries()), 1)
        self.assertEqual(self.told(), [])

    def test_a_bigger_meeting_at_the_same_time_is_another_one(self):
        e = self.add("teo", "15:00-16:00", "Engine review", ["nova", "vera"], movable=True)
        self.assertEqual(self.cal.when_text(e), "today 16:00")
        self.assertIsNotNone(self.add("priya", "15:00-16:00", "Launch", ["nova"], source="boss"))
        self.assertIsNone(self.add("nova", "15:00-16:00", "Budget talk", ["vera"], source="boss"))

    def test_a_full_day_goes_to_the_next_work_day(self):
        self.add("nova", "16:00-18:00", "Long review")
        self.assertEqual(self.at(self.add("teo", "15:30-16:30", "Engine review", ["nova"], movable=True)), ("tomorrow 09:00", 3600))
        self.add("nova", "friday 14:00-18:00", "Demo")
        e = self.add("teo", "friday 17:00", "Drawings", ["nova"], movable=True)
        self.assertEqual(datetime.fromtimestamp(e["start"], self.w.tz).strftime("%a %H:%M"), "Mon 09:00")

    def test_your_time_stays_and_you_hear_who_is_busy(self):
        live = {"kind": "meeting", "boss": True, "agenda": []}
        e = self.add("teo", "15:30-16:30", "Engine review", ["nova"], source="boss", live=live)
        self.assertEqual(self.at(e), ("today 15:30", 3600))
        self.assertIn("Dr. Nova Reyes already has something then", self.cal.clash_text(e))
        later = self.add("marcus", "15:30-16:30", "Invoices", live=live, movable=True)  # you are busy yourself now
        self.assertIn("because the boss already had something then", later["moved"])
        self.assertEqual(self.cal.when_text(later), "today 16:30")

    def test_colleagues_see_when_somebody_is_busy_but_not_with_what(self):
        self.add("marcus", "friday 10:00-11:00", "Secret plan")
        s = self.cal.prompt_section(self.w.s.agent("teo"))
        self.assertIn("- Dr. Nova Reyes: today 15:00-16:00", s)
        self.assertIn("- Marcus Hale: Friday 10:00-11:00", s)
        self.assertNotIn("Budget", s)
        self.assertNotIn("Secret", s)
        self.assertIn("Budget talk", self.cal.prompt_section(self.w.s.agent("nova")))
        self.w.clock[0] += 6 * 3600
        self.assertNotIn("Nova", self.cal.prompt_section(self.w.s.agent("teo")))  # over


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


class AskedFor(unittest.TestCase):
    """It is Tuesday 29 December, 11:00."""

    def setUp(self):
        self.w, self.said, self.llm = world()
        self.cal, self.ch = self.w.cal, self.w.s.channel("boardroom")

    def answer(self, text, fill="[]"):
        def reply(model, system, user):
            return fill if "keep the calendars" in system else "Told you." if "Let the boss (or the channel) know" in user else text
        self.llm.reply = reply
        go(self.w, self.w.speak(self.w.s.agent("vera"), self.ch, "reply"))

    def told(self):
        return [u for _, _, u in self.llm.calls if "Let the boss (or the channel) know" in u]

    def events(self):
        return {e["title"]: e for e in self.cal.entries() if e["kind"] == "event"}


class AskedForTests(AskedFor):
    """You ask people to put things on the calendar."""

    def test_several_entries_dates_and_somebody_else(self):
        self.answer("Added. [[EVENT: tomorrow morning | site visit]] [[DATE: 19 january | tentative slot]] [[DATE: tomorrow 13:00 | sign-off due | for @Nova]]")
        e = self.events()
        self.assertEqual(self.cal.when_text(e["site visit"]), "tomorrow 10:00")
        self.assertEqual(self.cal.when_text(e["tentative slot"]), "Tuesday 19 January")
        self.assertEqual((e["sign-off due"]["agent"], e["sign-off due"]["with"]), ("nova", []))
        self.assertEqual(self.said[0][2], "Added.")
        self.assertEqual(self.told(), [])
        self.assertIn("Tuesday 19 January (all day)  tentative slot", self.cal.calendar_text())

    def test_nobody_is_away_for_a_date(self):
        self.answer("Added. [[DATE: today | tentative slot]] [[DATE: in 5 minutes | sign-off due]]")
        self.assertEqual(len(self.events()), 2)
        self.w.clock[0] += 600
        run(self.cal.step())
        self.assertIsNone(self.cal.in_meeting("vera"))
        self.assertEqual(self.cal._busy_lines(self.w.s.agent("nova")), [])
        e = self.cal.add_event(self.w.s.agent("vera"), self.ch, "12:00", "a call", movable=True)
        self.assertNotIn("moved", e)

    def test_what_cannot_be_added_is_told(self):
        self.answer("Added. [[EVENT: some day soon | supplier call]]")
        self.assertEqual(self.events(), {})
        self.assertIn("did NOT get on the calendar", self.told()[0])

    def test_everybody_fills_in_their_calendar(self):
        self.answer("I'll get everyone to do it. [[CALENDARS: everyone]]", json.dumps([
            {"who": ["nova", "teo"], "kind": "event", "when": "tomorrow 10:00-11:00", "what": "Engine review"},
            {"who": ["priya"], "kind": "date", "when": "friday", "what": "Memo due"},
            {"who": ["nobody"], "kind": "event", "when": "15:00", "what": "Ghost meeting"},
            {"who": ["juno"], "kind": "event", "when": "whenever", "what": "Unclear"}, "junk", {"who": 3}]))
        e = self.events()
        self.assertEqual(set(e), {"Engine review", "Memo due"})
        self.assertEqual(self.cal.attending(e["Engine review"]), {"nova", "teo"})
        self.assertIn("2 new entries", self.told()[0])
        self.assertNotIn("[[", self.said[0][2])

    def test_a_shared_appointment_is_one_entry(self):
        self.answer("Added. [[EVENT: tomorrow 09:00 | Insurer site visit at the pad and test stand]]")
        self.answer("On it. [[CALENDARS: everyone]]", json.dumps([
            {"who": ["priya", "teo"], "kind": "event", "when": "tomorrow 10:00", "what": "Insurer walkthrough of pad and stand"}]))
        (e,) = self.events().values()
        self.assertEqual(self.cal.attending(e), {"vera", "priya", "teo"})
        self.assertEqual(self.cal.when_text(e), "tomorrow 09:00")
        self.assertIn("added to a colleague's appointment", self.told()[-1])

    def test_joining_at_another_time_is_told(self):
        self.cal.add_event(self.w.s.agent("priya"), None, "tomorrow 10:00", "Insurer site visit")
        self.answer("Added. [[EVENT: tomorrow 09:00 | insurer site visit]]")
        (e,) = self.events().values()
        self.assertEqual(self.cal.attending(e), {"priya", "vera"})
        self.assertIn("already on the calendar for tomorrow 10:00", self.told()[0])

    def test_what_only_looks_alike_stays_apart(self):
        add = lambda who, when, what, **kw: self.cal.add_event(self.w.s.agent(who), None, when, what, **kw)  # noqa: E731
        add("nova", "tomorrow 10:00", "Focus time")
        add("nova", "tomorrow 11:00", "Supplier call about valves")
        add("nova", "tomorrow 14:00", "Budget plan talk", source="boss")
        add("nova", "friday 10:00", "Insurer site visit")
        teo = [self.w.s.agent("teo")]
        for when, what in (("tomorrow 10:00", "Focus time"), ("tomorrow 11:00", "Supplier call about paint"), ("tomorrow 14:00", "Budget plan talk"),
                           ("tomorrow 10:00", "Insurer site visit"), ("friday 15:00", "Insurer site visit"), ("whenever", "Insurer site visit")):
            self.assertIsNone(self.cal.join(teo, when, what), (when, what))
        self.assertIsNone(self.cal.join([self.w.s.agent("nova")], "friday 10:00", "Insurer site visit"))  # it is theirs already

    def test_failure_is_reported_as_failure(self):
        self.answer("On it. [[CALENDARS: everyone]]", "sorry, no")
        self.assertIn("nothing was added", self.told()[0])

    def test_dates(self):
        now = ParseTests.NOW
        for text in ("19 january 10:00", "january 19 at 10:00", "Jan 19th, 2027 10:00", "2027-01-19 10:00", "tuesday 19 january, 10:00"):
            self.assertEqual(parse_when(text, now)[0].isoformat(), "2027-01-19T10:00:00+00:00", text)
        for text in ("31 february 10:00", "19 january", "45 january 10:00"):
            self.assertIsNone(parse_when(text, now), text)


class ChangeTests(AskedFor):
    """You ask to remove or change what is on it."""

    def setUp(self):
        super().setUp()
        vera, teo = self.w.s.agent("vera"), self.w.s.agent("nova")
        self.old = self.cal.add_event(vera, self.ch, "tomorrow 10:00", "Insurer site visit, time tentative", others=[teo.id])
        self.real = self.cal.add_event(vera, self.ch, "tomorrow 08:30-09:30", "Insurer site walk-through")

    def number(self, e):
        return e["id"][-4:]

    def status(self, e):
        return self.cal.entry(e["id"])["status"]

    def test_a_promise_to_delete_an_entry_really_deletes_it(self):
        self.llm.reply = f"The 10:00 is gone. [[CHANGE: remove | {self.number(self.old)}]]"
        go(self.w, self.w.speak(self.w.s.agent("vera"), self.ch, "deliver", subject="delete the stale insurer entry"))
        self.assertIn(f"number {self.number(self.old)}: Insurer site visit", self.llm.calls[0][1] + self.llm.calls[0][2])
        self.assertEqual((self.status(self.old), self.status(self.real)), ("cancelled", "pending"))
        self.assertEqual(self.said[0][2], "The 10:00 is gone.")
        self.assertNotIn("time tentative", self.cal.calendar_text())

    def test_an_unknown_number_changes_nothing_and_you_hear_it(self):
        self.answer("Gone. [[CHANGE: remove | 12]]")
        self.assertEqual((self.status(self.old), self.status(self.real)), ("pending", "pending"))
        self.assertIn("nothing was changed", self.told()[0])

    def test_move_and_take_somebody_off(self):
        self.answer(f"Done. [[CHANGE: move | {self.number(self.old)} | tomorrow 15:00]] [[CHANGE: without | {self.number(self.old)} | @Nova]]")
        e = self.cal.entry(self.old["id"])
        self.assertEqual((self.cal.when_text(e), e["with"], e["end"] - e["start"]), ("tomorrow 15:00", [], 3600))
        self.answer(f"Done. [[CHANGE: move | {self.number(self.old)} | whenever]]")
        self.assertEqual(self.cal.when_text(self.cal.entry(self.old["id"])), "tomorrow 15:00")
        self.assertIn("stays tomorrow 15:00", self.told()[0])

    def test_a_colleagues_entry_only_when_the_talk_is_about_it(self):
        nova = self.w.s.agent("nova")
        e = self.cal.add_event(self.w.s.agent("vera"), self.ch, "friday 10:00", "Budget spreadsheet cleanup")
        self.assertNotIn(e["id"], [x["id"] for x in self.cal.changeable(nova, self.ch)])
        self.w.state.add_message(self.ch.id, "player", "Jasper", "boss", "Remove that spreadsheet cleanup", False, ts=self.w.now())
        self.assertIn(e["id"], [x["id"] for x in self.cal.changeable(nova, self.ch)])

    def test_in_ordinary_chatter_nothing_is_removed(self):
        self.llm.reply = f"Gone. [[CHANGE: remove | {self.number(self.old)}]]"
        run(self.w.speak(self.w.s.agent("vera"), self.ch, "chatter"))
        self.assertEqual(self.status(self.old), "pending")
        self.assertEqual(self.said[-1][2], "Gone.")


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


class ResultTests(unittest.TestCase):
    def ended(self, answer, title="Insurer site visit", who="vera", **kw):
        w, said, llm = make(calendar_enabled=True, memory_enabled=True, appointment_results=True, meeting_recap_chance=0.0, **kw)
        w.cal.add_event(w.s.agent(who), None, "14:00-15:00", title)
        e = w.cal.entries()[0]
        w.clock[0] = e["start"] + 60
        run(w.cal.step())
        llm.reply = json.dumps({"result": answer})
        w.clock[0] = e["end"] + 60
        return w, said, llm

    def results(self, llm):
        return [c for c in llm.calls if "how an appointment" in c[1]]

    def test_those_who_were_there_know_how_it_went(self):
        w, said, llm = self.ended("The insurer was satisfied.")
        w.state.add_memory("*", "The renewal is signed.", 2, w.now())
        run(w.cal.step())
        self.assertEqual(len(self.results(llm)), 1)
        self.assertIn("The renewal is signed.", llm.calls[-1][2])
        self.assertIn("How it went: The insurer was satisfied.", w.cal.prompt_section(w.s.agent("vera")))
        self.assertIn("The insurer was satisfied.", w.state.memories("vera")[0]["text"])
        self.assertNotIn("satisfied", w.cal.prompt_section(w.s.agent("teo")))
        self.assertEqual(w.state.memories("teo"), [])
        run(w.cal.step())
        self.assertEqual(len(self.results(llm)), 1)  # decided once

    def test_nothing_to_tell_or_numbers_out_of_nowhere(self):
        for answer in (None, "", "The renewal costs 48000 now.", 5):
            w, _, llm = self.ended(answer)
            run(w.cal.step())
            run(w.cal.step())
            self.assertEqual(len(self.results(llm)), 1)
            self.assertNotIn("How it went", w.cal.prompt_section(w.s.agent("vera")))
            self.assertEqual(w.state.memories("vera"), [])

    def test_the_story_is_known(self):
        w, _, llm = self.ended("Fine.")
        w._save_story({"id": "s1", "title": "The Renewal", "status": "active", "stage": 1, "stages": [{}, {}], "last": "They come tomorrow."})
        w.state.put("story_index", json.dumps(["s1"]))
        run(w.cal.step())
        self.assertIn("The Renewal (still going on", self.results(llm)[0][2])

    def test_also_afterwards_but_not_for_everything(self):
        w, _, llm = self.ended("Fine.")
        w.set_paused(True)
        run(w.cal.step())
        self.assertEqual(self.results(llm), [])
        w.set_paused(False)
        w.clock[0] += 3600
        run(w.cal.step())
        self.assertEqual(len(self.results(llm)), 1)
        for change in ({"live": {"kind": "meeting"}}, {"free": True}, {"agent": "player"}, {"end": w.clock[0] - 2 * 86400}):
            e = {k: v for k, v in w.cal.entries()[0].items() if k != "result"}
            self.assertTrue(w.cal._wants_result(e))
            self.assertFalse(w.cal._wants_result({**e, **change}), change)


class PastTests(unittest.TestCase):
    def test_people_know_what_they_have_just_been_to(self):
        w, _, _ = make(calendar_enabled=True)
        vera, teo = w.s.agent("vera"), w.s.agent("teo")
        self.assertIsNotNone(w.cal.add_event(vera, None, "14:00-15:00", "Insurer site visit"))
        self.assertNotIn("Already over", w.cal.prompt_section(vera))
        e = next(e for e in w.cal.entries() if e["kind"] == "event")
        w.clock[0] = e["start"] + 60
        self.assertIn("Going on now, today", w.cal.prompt_section(vera))
        w.clock[0] = e["end"] + 3600
        text = w.cal.prompt_section(vera)
        self.assertIn("Already over, today", text)
        self.assertIn("Insurer site visit (you were there)", text)
        self.assertNotIn("Insurer", w.cal.prompt_section(teo))
        w.clock[0] += 86400
        self.assertIn("Already over, yesterday", w.cal.prompt_section(vera))
        w.clock[0] += 3 * 86400
        self.assertNotIn("Insurer", w.cal.prompt_section(vera))
        w.clock[0] = e["end"] + 3600
        w.cal._update({**e, "status": "cancelled"})
        self.assertNotIn("Insurer", w.cal.prompt_section(vera))


if __name__ == "__main__":
    unittest.main()
