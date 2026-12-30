"""Meetings that are held in a thread, and job interviews."""
import asyncio
import json
import sys
import unittest
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock

import discord

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine.agenda import parse_when  # noqa: E402
from engine.hr import HIRE_SYSTEM  # noqa: E402
from engine.meetings import CARD_SYSTEM, NOTES_SYSTEM, PREP_SYSTEM  # noqa: E402
from engine.vacancies import TEAM_SYSTEM  # noqa: E402
from test_discord_bot import bot, call, forbidden, interaction  # noqa: E402
from test_hr import dec, first_day, go, shortlist  # noqa: E402
from test_vacancies import llm as vacancy_llm  # noqa: E402
from test_world import make, run  # noqa: E402

PREP = {"work_meeting": True, "agenda": ["Engine budget", "Launch date"], "stances": {"nova": "More test time.", "ghost": "x"}}
CARD = {"background": "Worked at Oddly Ltd.", "strength": "Fixes messy data.", "doubt": "SECRETDOUBT was let go last year.", "wants": "Calm.", "question": "Why is the job open?"}
NOTES = {"summary": "They agreed.", "decisions": ["Delay the launch by a week"], "open": [], "actions": [
    {"who": "nova", "what": "send the test plan", "when": "tomorrow 15:00"}, {"who": "ghost", "what": "haunt", "when": ""}]}
VERDICT = {"summary": "Solid but was let go.", "good": ["clear answers"], "doubts": ["short stay"], "advice": "hire", "pay": None}


def world(lines="Fine by me.", prep=PREP, notes=NOTES, thread=555, **kw):
    applicants = vacancy_llm()

    def reply(model, system, user):
        if system in (HIRE_SYSTEM, TEAM_SYSTEM):
            return applicants(model, system, user)
        for s, d in ((PREP_SYSTEM, prep), (CARD_SYSTEM, CARD), (NOTES_SYSTEM, notes)):
            if system == s:
                return d if isinstance(d, str) else json.dumps(d)
        return lines(model, system, user) if callable(lines) else lines
    w, said, llm = make(reply=reply, **{"calendar_enabled": True, "meeting_chance": 0.0, "meeting_recap_chance": 0.0, "daily_message_cap": 9999, **kw})
    w.start_thread = AsyncMock(return_value=thread)

    async def sleep(seconds):  # time passes while people wait
        w.clock[0] += seconds
        await asyncio.sleep(0)
    w.sleep = sleep
    return w, said, llm


def book(w, boss=False, others=("vera",), agenda=(), when="in 10 minutes"):
    return w.cal.add_event(w.s.agent("nova"), None, when, "engine review", source="boss", others=list(others),
                           live={"kind": "meeting", "boss": boss, "agenda": list(agenda)})


def talk(w):
    """What was said in the last meeting, also when it was in the background: (who, text)."""
    return [(r["author_id"], r["text"]) for r in w.state.recent(w.meetings.all()[-1]["thread"], 80) if r["is_agent"]]


def hold(w):
    w.clock[0] += 11 * 60
    go(w, w.cal.step())


def with_shortlist(**kw):
    w, said, llm = world(**{"notes": VERDICT, "payroll_stat": "cash", **kw})
    go(w, w.hr.cmd_hire("a data analyst"))
    shortlist(w)
    said.clear()
    llm.calls.clear()
    return w, said, llm


class EarlyInterviewTests(unittest.TestCase):
    def one_applicant(self):
        w, _, _ = world(notes=VERDICT, payroll_stat="cash")
        go(w, w.hr.cmd_hire("a data analyst"))
        for _ in range(100):
            w.clock[0] += 1800
            go(w, w.hr.vac.step())
            [vac] = w.hr.vac.all()
            if vac["applicants"]:
                return w, vac["applicants"][0]["name"]
        self.fail("nobody applied")

    def test_you_can_meet_an_applicant_before_the_vacancy_closes(self):
        w, name = self.one_applicant()
        self.assertIn(name, w.hr.vac.text())
        self.assertIn("booked", w.meetings.book_interview(name.split()[0], "tomorrow 11:00"))
        [vac] = w.hr.vac.all()
        self.assertEqual((vac["status"], len(vac["proposals"])), ("open", 1))
        self.assertIn(name, [e["title"].removeprefix("interview with ") for e in w.cal.entries()])
        shortlist(w)  # the rest apply: nobody gets a second proposal
        [vac] = w.hr.vac.all()
        self.assertEqual((vac["status"], len(vac["proposals"])), ("review", len(vac["applicants"])))

    def test_turning_them_down_early_keeps_the_vacancy_open(self):
        w, name = self.one_applicant()
        w.meetings.book_interview(name, "tomorrow 11:00")
        [pid] = w.hr.vac.all()[0]["proposals"]
        dec(w, pid, False)
        self.assertEqual(w.hr.vac.all()[0]["status"], "open")
        shortlist(w)
        [vac] = w.hr.vac.all()
        self.assertEqual(len(w.state.pending_proposals()), len(vac["applicants"]) - 1)


class MeetingTests(unittest.TestCase):
    def test_what_you_plan_in_your_own_calendar_is_held(self):
        w, said, llm = world()
        now = w.local_now()
        w.cal.plan("Launch plans", now + timedelta(minutes=30), now + timedelta(minutes=90), [w.s.agent("nova"), w.s.agent("teo")])
        w.clock[0] += 1800
        go(w, w.cal.step())
        [m] = w.meetings.all()
        self.assertEqual((m["people"], m["boss"], m["title"]), (["nova", "teo"], True, "Launch plans"))

    def test_without_you_it_is_held_in_the_background_with_notes_decisions_and_promises(self):
        w, said, llm = world(memory_enabled=True)
        e = book(w)
        hold(w)
        self.assertEqual((w.start_thread.await_count, w.s.threads, w.s.attending), (0, {}, {}))  # no channel
        [m] = w.meetings.all()
        parent = m["ch"]
        self.assertFalse(w.s.channel(parent).private or w.s.channel(parent).social)
        self.assertEqual([a for a, _ in talk(w)], ["nova", "vera"] * 4)  # 2 points, 4 messages each
        self.assertEqual([(c, a) for c, a, _ in said], [(parent, "nova")])  # you asked for it and there is no mail: only the notes
        self.assertTrue(any('Engine budget' in u for _, _, u in llm.calls))  # said by a person, in their own words
        self.assertIn("Delay the launch by a week", said[-1][2])
        self.assertNotIn("haunt", said[-1][2])
        self.assertIn("Delay the launch", " ".join(w.memory_lines("marcus") + w.memory_lines("*")))
        self.assertEqual([(p["agent"], p["what"], p["ch"]) for p in w.cal.promises()], [("nova", "send the test plan", parent)])
        self.assertEqual(w.cal.entry(e["id"])["status"], "done")
        self.assertIsNone(w.cal.in_meeting("vera"))
        nova = next(c for c in llm.calls if c[1].startswith("You are Dr. Nova"))
        self.assertIn("More test time.", nova[2])
        self.assertNotIn("typed quickly from your phone", nova[1])
        self.assertNotIn("reply PASS if", nova[2].lower())
        n = len(said)
        go(w, w.cal.step())  # it is not held twice
        self.assertEqual(len(said), n)

    def test_with_mail_nothing_of_it_is_in_the_chat(self):
        w, said, _ = world()
        w.mail.open = True
        book(w)
        hold(w)
        self.assertEqual(said, [])
        self.assertIn("Notes: engine review", [m["subject"] for m in w.mail.view()])

    def test_their_own_business_is_never_posted(self):
        w, said, _ = world()
        w.cal.add_event(w.s.agent("nova"), None, "in 10 minutes", "valve plan", others=["vera"], live={"kind": "meeting", "boss": False, "agenda": []})
        hold(w)
        self.assertEqual((said, len(talk(w))), ([], 8))

    def test_nobody_is_seen_typing_in_the_background(self):
        w, _, _ = world()
        w.show_typing = AsyncMock()
        book(w)
        hold(w)
        w.show_typing.assert_not_awaited()

    def test_your_agenda_is_used(self):
        w, _, llm = world()
        book(w, agenda=["The coffee machine"])
        hold(w)
        self.assertTrue(any('The coffee machine' in u for _, _, u in llm.calls))  # said by a person, in their own words

    def test_the_boss_is_called_and_they_wait_then_start_anyway(self):
        w, said, _ = world(meeting_wait_minutes=5)
        t = {}
        say = w.say

        async def spy(ch, a, text, **kw):
            t.setdefault(len(t), w.clock[0])
            return await say(ch, a, text, **kw)
        w.say = spy
        book(w, boss=True)
        hold(w)
        self.assertTrue(said[0][2].startswith("@Boss"))  # the chair opens by calling you in
        self.assertGreaterEqual(t[1] - t[0], 300)
        self.assertTrue(any("Notes" in x for _, _, x in said))

    def test_boss_joins_is_answered_and_ends_it(self):
        def lines(model, system, user):
            return "Right, done. [[WRAP UP]]" if "The boss just spoke" in user and "boss): ok, that's all" in user else "We need more time."
        w, said, llm = world(lines)
        book(w, boss=True)
        w.clock[0] += 11 * 60

        async def f():
            await w.cal.step()
            while not any(a for _, a, _ in said):
                await asyncio.sleep(0)
            ch = said[-1][0]
            await w.on_boss_message(ch, "vera, what do you think?")
            first = next(i for i, c in enumerate(llm.calls) if "The boss just spoke" in c[2])
            self.assertTrue(llm.calls[first][1].startswith("You are Vera"))
            self.assertEqual(llm.calls[first][0], w.s.settings.main_model)
            await w.on_boss_message(ch, "ok, that's all")
            await w.drain()
        run(f())
        self.assertIn(("vera", "We need more time."), [(a, x) for _, a, x in said])
        self.assertFalse(any("WRAP" in x for _, _, x in said))
        self.assertIn("Notes", said[-1][2])
        self.assertLess(sum(1 for _, a, _ in said if a), 8)

    def test_one_to_one_without_you_does_not_happen(self):
        w, said, _ = world()
        book(w, boss=True, others=())
        hold(w)
        self.assertIn("missed each other", said[-1][2])
        self.assertEqual(w.meetings.all()[-1]["status"], "done")

    def test_a_message_just_as_it_ends_is_still_answered(self):
        w, said, _ = world()
        book(w, boss=True)
        hold(w)
        m = w.meetings.all()[-1]
        self.assertFalse(run(w.meetings.on_boss(m["id"], "one more thing", None)))
        n = len(said)
        go(w, w.on_boss_message(m["thread"], "one more thing"))
        self.assertEqual(said[n][1], "vera")  # it goes on, and what is new is noted
        self.assertEqual(w.meetings.all()[-1]["status"], "done")

    def test_a_pause_interrupts_and_it_goes_on_later(self):
        w, said, _ = world()
        book(w, boss=True)
        w.clock[0] += 11 * 60

        async def f():
            await w.cal.step()
            while sum(1 for _, a, _ in said if a) < 2:
                await asyncio.sleep(0)
            w.set_paused(True)
            await w.drain()
            n = len(said)
            self.assertEqual(w.meetings.all()[-1]["status"], "active")
            w.set_paused(False)
            w.s.threads.clear()  # as after a restart
            w.meetings.resume()
            await w.drain()
            self.assertGreater(len(said), n)
        run(f())
        self.assertEqual(sum(1 for _, a, _ in said if a), 10)  # calling you in, eight turns and the wrap-up
        self.assertIn("Notes", said[-1][2])

    def test_no_thread_possible_is_explained(self):
        w, said, _ = world(thread=None)
        book(w, boss=True)
        hold(w)
        self.assertEqual(len(said), 1)
        self.assertIn("Create Public Threads", said[0][2])
        self.assertIsNotNone(w.cal.in_meeting("nova"))  # still an ordinary entry in the calendar

    def test_no_channel_possible_is_told_by_the_chair(self):
        w, said, llm = world(thread=None)
        w.meeting_rooms = True
        book(w, boss=True)
        hold(w)
        self.assertEqual({a for _, a, _ in said}, {"nova"})
        self.assertTrue(any("couldn't start" in u for _, _, u in llm.calls))

    def test_prepared_beforehand_and_on_time(self):
        w, said, llm = world()
        e = book(w)
        prepared = lambda: sum(1 for c in llm.calls if c[1] == PREP_SYSTEM)

        async def look():
            w.meetings.on_time()
        go(w, look())
        self.assertEqual(prepared(), 0)  # ten minutes to go
        w.clock[0] = e["start"] - 200
        for _ in range(2):
            go(w, look())
        self.assertEqual((prepared(), said), (1, []))
        w.clock[0] = e["start"]
        go(w, look())  # no chatter tick needed
        self.assertEqual(prepared(), 1)
        self.assertEqual(w.cal.entry(e["id"])["status"], "done")
        self.assertIn("Notes", said[-1][2])
        go(w, look())
        self.assertEqual(w.meetings._ready, {})

    def test_cancelled_after_the_preparation(self):
        w, said, _ = world()
        e = book(w)
        w.clock[0] = e["start"] - 100

        async def look():
            w.meetings.on_time()
        go(w, look())
        w.cal._update({**e, "status": "cancelled"})
        w.clock[0] = e["start"]
        go(w, look())
        self.assertEqual((said, w.meetings._ready), ([], {}))

    def test_nothing_starts_while_paused(self):
        w, said, _ = world()
        e = book(w)
        w.set_paused(True)
        w.clock[0] = e["start"]

        async def look():
            w.meetings.on_time()
        go(w, look())
        self.assertEqual((said, w.cal.entry(e["id"])["status"]), ([], "pending"))

    def test_unusable_model_output_still_ends_the_meeting(self):
        w, said, _ = world(prep="no json", notes="no json")
        book(w)
        hold(w)
        self.assertIn("Nobody took notes", said[-1][2])

    def test_missed_while_the_bot_was_off(self):
        w, said, _ = world()
        e = book(w)
        w.clock[0] += 5 * 3600
        go(w, w.cal.step())
        self.assertEqual((said, w.cal.entry(e["id"])["status"]), ([], "cancelled"))

    def test_at_night_only_what_you_booked_for_yourself(self):
        for boss in (True, False):
            w, said, _ = world()
            w.clock[0] += 12 * 3600  # 23:00
            book(w, boss=boss)
            hold(w)
            self.assertEqual(bool(said), boss)

    def test_their_own_meetings(self):
        text = "Sure. [[EVENT: in 10 minutes | design review with @Vera]]"
        for prep, chance, held in ((PREP, 1.0, True), ({"work_meeting": False}, 1.0, False), (PREP, 0.0, False)):
            w, said, _ = world(text, prep=prep, meeting_play_chance=chance)
            go(w, w.speak(w.s.agent("nova"), w.s.channel("engineering"), "chatter"))
            hold(w)
            self.assertEqual([m["status"] for m in w.meetings.all()], (["done"] if held else ["skipped"] if chance else []))
            w.start_thread.assert_not_awaited()
            self.assertIsNone(w.cal.in_meeting("nova")) if held else self.assertIsNotNone(w.cal.in_meeting("nova"))

    def test_now(self):
        now = make()[0].local_now()
        self.assertEqual(parse_when("now", now), (now, None))


class GoalTests(unittest.TestCase):
    """You wanted to pick somebody and plan a talk with them; it ended up being about an audit."""
    PREP = {"work_meeting": True, "agenda": ["Who becomes supervisor", "Workload", "Site visit"], "stances": {}}

    def hold(self, lines, *messages, notes=NOTES, **kw):
        """You are there from the start, and say these things one after the other."""
        w, said, llm = world(lines, prep=self.PREP, notes=notes, **kw)
        w.cal.add_event(w.s.agent("dana"), w.s.channel("boardroom"), "now", "new supervisor", source="boss", others=["nova"],
                        live={"kind": "meeting", "boss": True, "agenda": [], "goal": "choose who, then plan a talk"})

        async def f():
            await w.cal.step()
            while not any(a for _, a, _ in said):
                await asyncio.sleep(0)
            for x in messages:
                await w.on_boss_message(said[0][0], x)
            await w.drain()
        run(f())
        return w, said, llm

    def live(self, w):
        return [e for e in w.cal.entries() if e.get("live") and e["status"] == "pending"]

    def test_the_goal_comes_along_and_other_work_stays_out(self):
        w, _, llm = world()
        w.projects.lines = lambda: ["Project 'O-Ring Audit'"]
        go(w, w.meetings.run_request(w.s.agent("dana"), w.s.channel("dm-dana"), "now | new supervisor | @Dana @Nova | with boss | choose who, then plan a talk"))
        prep = next(u for _, s, u in llm.calls if s == PREP_SYSTEM)
        self.assertIn("What has to be settled: choose who, then plan a talk", prep)
        self.assertNotIn("O-Ring Audit", prep)
        turns = [u for _, _, u in llm.calls if "Agenda point" in u]
        self.assertTrue(turns and all("has to settle: choose who, then plan a talk" in u for u in turns))

    def test_your_correction_replaces_the_agenda(self):
        def lines(model, system, user):
            return "Fair. [[FOCUS: who gets promoted]]" if "The boss just spoke" in user and "boss): off topic" in user else "Hm, not sure."
        w, said, llm = self.hold(lines, "off topic, this is about the promotion")
        i = max(i for i, c in enumerate(llm.calls) if "The boss just spoke" in c[2])
        after = [u for _, _, u in llm.calls[i + 1:] if "Agenda point" in u]
        self.assertEqual(len(after), 4)
        self.assertTrue(all("Agenda point: who gets promoted" in u and "has to settle: who gets promoted" in u for u in after))
        self.assertFalse(any("FOCUS" in x for _, _, x in said))

    def test_an_ordinary_answer_keeps_the_agenda(self):
        w, _, llm = self.hold("Hm, not sure.", "dana, what do you think?")
        self.assertTrue(any("Agenda point: Site visit" in u for _, _, u in llm.calls))

    def test_talks_you_ask_for_are_planned_from_the_meeting(self):
        def lines(model, system, user):
            return ("Will do. [[MEETING: tomorrow 10:00 | the lead role | @Dana @Teo | with boss | does Teo want it]] [[MEETING: tomorrow 11:00 | the lead role | @Dana @Juno | with boss]]"
                    if "The boss just spoke" in user else "Hm, not sure.")
        notes = {**NOTES, "meetings": [{"who": ["teo"], "topic": "lead role with Teo", "when": ""}]}
        w, said, llm = self.hold(lines, "dana, plan a talk with each of them", notes=notes)
        self.assertIn("MEETING: only if the boss", next(u for _, _, u in llm.calls if "The boss just spoke" in u))
        self.assertEqual([(e["agent"], e["with"], e["ch"], e["live"].get("goal")) for e in self.live(w)],
                         [("dana", ["teo"], "boardroom", "does Teo want it"), ("dana", ["juno"], "boardroom", None)])  # and not a second one for Teo
        self.assertIn("**On the calendar**", said[-1][2])

    def test_a_talk_nobody_planned_is_planned_at_the_end(self):
        notes = {**NOTES, "meetings": [{"who": ["teo", "dana", "ghost"], "topic": "the lead role", "goal": "does he want it", "when": "tomorrow 15:00"}, {"who": "juno", "topic": "lead role too"}]}
        w, _, _ = self.hold("Fine.", "plan it, dana", notes=notes)
        first, second = self.live(w)
        self.assertEqual((first["agent"], first["with"], first["live"]["goal"], w.cal.when_text(first)), ("dana", ["teo"], "does he want it", "tomorrow 15:00"))
        self.assertEqual(second["agent"], "juno")

    def test_without_you_nothing_is_planned_for_you(self):
        w, _, _ = world(notes={**NOTES, "meetings": [{"who": ["teo"], "topic": "the lead role"}]})
        book(w)
        hold(w)
        self.assertEqual(self.live(w), [])

    def test_a_promotion_is_only_noted_as_agreed(self):
        w, said, llm = self.hold("Fine.", "teo it is", notes={**NOTES, "not_done": ["Teo becomes lead"]}, memory_enabled=True)
        self.assertIn("**Agreed, but not carried out yet**\n- Teo becomes lead", said[-1][2])
        self.assertIn("not carried out yet: Teo becomes lead", " ".join(w.memory_lines("*")))
        self.assertEqual(w.state.pending_proposals(), [])
        dana = next(u for _, s, u in llm.calls if "The boss just spoke" in u and s.startswith("You are Dana"))
        self.assertIn("first asked whether they want it", dana)

    def test_hr_prepares_it_when_you_plainly_ask(self):
        w, _, _ = self.hold(lambda m, s, u: "I'll prepare it. [[HR: promote | teo | Lead Engineer | 0]]" if "The boss just spoke" in u else "Fine.", "dana, do it now")
        [p] = w.state.pending_proposals()
        self.assertEqual((p["kind"], p["agent_id"], w.s.agent("teo").role), ("promote", "teo", "Propulsion Engineer"))

    def test_a_task_is_never_dropped_because_they_are_busy(self):
        w, said, _ = world()
        for i, x in enumerate(("count the bolts", "paint the door", "call the bank")):
            w.cal.add_promise(w.s.agent("nova"), w.s.channel("engineering"), "tomorrow 12:00", x)
        book(w)
        hold(w)
        self.assertIn("send the test plan", [p["what"] for p in w.cal.promises("nova")])

    def test_whoever_is_asked_answers_and_quickly(self):
        w, said, _ = world(lambda m, s, u: "@Teo what do you think?" if s.startswith("You are Dr. Nova") else "Not yet.")
        times, say = [], w.say

        async def spy(ch, a, text, **kw):
            times.append(w.clock[0])
            self.assertEqual(w.wait_plan(text, kw["waited"]), (0, 0)) if "Notes" not in text else None
            return await say(ch, a, text, **kw)
        w.say = spy
        book(w, others=("vera", "teo"))
        hold(w)
        who = [a for _, a, _ in said if a][:-1]
        self.assertTrue(all(who[i + 1] == "teo" for i, a in enumerate(who[:-1]) if a == "nova"))
        self.assertLess(max(b - a for a, b in zip(times, times[1:])), 10)

    def test_they_are_seen_typing_until_the_line_is_there(self):
        w, _, _ = world()
        log, say = [], w.say

        async def show(ch, a, on):
            log.append((a.id, on))
            raise RuntimeError("chat server down")  # never stops a meeting

        async def spy(ch, a, text, **kw):
            log.append((a.id, "said"))
            return await say(ch, a, text, **kw)
        w.show_typing, w.say = show, spy
        book(w, boss=True)
        hold(w)
        turns = log[:-1]  # the wrap-up
        self.assertEqual(len(turns), 9 * 3)
        for i in range(0, len(turns), 3):
            self.assertEqual([x for _, x in turns[i:i + 3]], [True, "said", False])
            self.assertEqual(len({a for a, _ in turns[i:i + 3]}), 1)

    def test_they_think_before_they_type_an_answer_to_you(self):
        for human, least, most in ((True, 1.5, 4.0), (False, 0, 0)):
            w, _, _ = world(human_latency=human)
            waits, sleep = [], w.sleep
            book(w, boss=True)
            m = {"id": "m", "thread": "engineering", "title": "x", "people": ["nova"], "guest": None, "boss": True, "boss_ts": 1, "turn": 0, "stances": {}}

            async def spy(seconds):
                waits.append(seconds)
                await sleep(seconds)

            async def show(ch, a, on):
                waits.append("typing" if on else "done")
            w.sleep, w.show_typing = spy, show
            run(w.meetings._speak(m, w.s.agent("nova"), "meeting_boss", "Answer."))
            self.assertEqual(waits[-2:], ["typing", "done"])
            self.assertTrue(least <= sum(waits[:-2]) <= most, waits)

    def test_a_question_for_you_gets_time(self):
        for line, least, most in (("Shall we do it?", 30, 31), ("We do it.", 4, 16)):
            w, _, _ = world(line)
            times, say = [], w.say

            async def spy(ch, a, text, **kw):
                times.append(w.clock[0])
                return await say(ch, a, text, **kw)
            w.say = spy
            book(w, boss=True)
            w.clock[0] += 11 * 60

            async def f():
                await w.cal.step()
                while not times:
                    await asyncio.sleep(0)
                await w.on_boss_message(w.meetings.all()[-1]["thread"], "hello")
                await w.drain()
            run(f())
            gaps = [b - a for a, b in zip(times[1:], times[2:-1])]  # the last is the wrap-up
            self.assertTrue(gaps and all(least <= g <= most for g in gaps), gaps)

    def test_an_applicant_hears_nothing_about_the_calendar(self):
        w, _, llm = with_shortlist()

        async def f():
            w.meetings.book_interview("Robin", "now")
            while not w.meetings.live_at("dm-dana~555"):
                await asyncio.sleep(0)
            await w.on_boss_message("dm-dana~555", "dana, what do you think?")
            await w.drain()
        run(f())
        asked = [u for _, s, u in llm.calls if "The boss just spoke" in u]
        self.assertTrue(asked)
        self.assertFalse(any("PLANNED MEETINGS" in u or "[[HR:" in u or "FOCUS" in u for u in asked))


class TalkTests(unittest.TestCase):
    """A talk with Juno about a promotion, with you there. Nobody argues, and it is not over before you are."""
    PREP = {"work_meeting": True, "talk_with": "juno", "goal": "whether Juno wants to lead", "agenda": ["Does Juno want to lead"], "stances": {"juno": "Unsure."}}

    def talk(self, *messages, lines="All right.", wait=0, **kw):
        w, said, llm = world(lines, prep=self.PREP, memory_enabled=True, busy_chance=1.0, **{"notes": {**NOTES, "actions": []}, **kw})
        w.state.add_memory("*", "Decided in the meeting 'teams': Juno leads five people if Juno wants to", 2, w.now())
        w.state.add_memory("*", "The coffee machine is broken again", 2, w.now())
        w.cal.add_event(w.s.agent("dana"), w.s.channel("boardroom"), "now", "Juno's promotion", source="boss", others=["juno"], live={"kind": "meeting", "boss": True, "agenda": []})

        async def f():
            await w.cal.step()
            while not any(a for _, a, _ in said):
                await asyncio.sleep(0)
            for x in messages:
                await w.on_boss_message(said[0][0], x)
            await w.drain()
        run(f())
        return w, said, llm

    def test_what_led_to_it_is_known_and_nobody_debates(self):
        w, _, llm = self.talk("hi")
        prep = next(u for _, s, u in llm.calls if s == PREP_SYSTEM)
        self.assertIn("Juno leads five people", prep)
        self.assertNotIn("coffee machine", prep)
        turns = [(s, u) for _, s, u in llm.calls if "NOW: " in u]
        self.assertEqual([s.split(",")[0].removeprefix("You are ") for s, _ in turns], ["Dana Whitfield", "Juno Park"] * 2 + ["Dana Whitfield"] * 2)
        for _, u in turns:
            self.assertIn("Juno leads five people", u)
            self.assertIn("has to settle: whether Juno wants to lead", u)
            self.assertNotIn("push back", u)
            self.assertIn("not a negotiation", u)

    def test_before_the_end_you_are_asked(self):
        w, _, llm = self.talk("hi")
        self.assertIn("Everything planned has been said", [u for _, _, u in llm.calls if "NOW: " in u][-1])
        times = w.meetings.all()[-1]
        self.assertGreaterEqual(times["ended"] - w.state.recent(times["thread"], 3)[0]["ts"], 180)

    def test_a_question_to_you_waits_even_if_a_colleague_is_named_too(self):
        w, _, _ = self.talk()
        m = w.meetings.all()[-1]
        for text, wait in (("@Juno fine. Boss, can you confirm that?", 90), ("@Juno fine, can you?", 0), ("Boss said yes. @Juno, can you?", 0), ("Shall we?", 30), ("We do it.", 0)):
            w.state.add_message(m["thread"], "dana", "Dana", "HR", text, True, ts=w.now())
            self.assertEqual(w.meetings._for_boss(m), wait, text)

    def test_your_name_stays_in_the_line(self):
        _, said, _ = self.talk("hi", lines="@Boss can you confirm?")
        self.assertIn("Boss can you confirm?", [x for _, _, x in said])

    def test_stop_means_silence(self):
        def lines(model, system, user):
            return "Ok. [[HOLD]]" if "The boss just spoke" in user else "All right."
        w, said, llm = self.talk("stop", lines=lines)
        m = w.meetings.all()[-1]
        rows = [r for r in w.state.recent(m["thread"], 50) if r["is_agent"]]
        i = next(i for i, r in enumerate(rows) if r["text"] == "Ok.")
        self.assertGreaterEqual(rows[i + 1]["ts"] - rows[i]["ts"], 590)
        self.assertFalse(any("HOLD" in x for _, _, x in said))

    def test_writing_just_after_the_end_goes_on_and_nobody_is_busy(self):
        def lines(model, system, user):
            return "Back to it. [[FOCUS: does Juno want it]]" if "The boss just spoke" in user and "boss): we are here" in user else "All right."
        w, said, llm = self.talk("hi", lines=lines)
        n, calls, m = len(said), len(llm.calls), w.meetings.all()[-1]
        self.assertEqual(m["status"], "done")
        w.clock[0] += 60
        go(w, w.on_boss_message(m["thread"], "we are here to talk about Juno"))
        new = [u for _, _, u in llm.calls[calls:]]
        self.assertEqual(said[n][2], "Back to it.")
        self.assertTrue(any("This talk is about: does Juno want it" in u for u in new))
        self.assertTrue(any("already sent" in u for u in new))
        self.assertFalse(any("tied up" in u for u in new))
        self.assertEqual(w.meetings.all()[-1]["status"], "done")

    def test_thanks_after_the_end_is_just_answered(self):
        def lines(model, system, user):
            return "Bye! [[WRAP UP]]" if "boss): thanks" in user and "The boss just spoke" in user else "All right."
        w, said, llm = self.talk("hi", lines=lines)
        n = len(said)
        notes = lambda: sum(s == NOTES_SYSTEM for _, s, _ in llm.calls)  # noqa: E731
        before = notes()
        go(w, w.on_boss_message(w.meetings.all()[-1]["thread"], "thanks"))
        self.assertEqual(([x for _, _, x in said[n:]], notes()), (["Bye!"], before))

    def test_long_after_the_end_it_is_an_ordinary_chat(self):
        w, _, _ = self.talk("hi")
        w.clock[0] += 3600
        w.meetings.reopen(w.meetings.all()[-1]["thread"])
        self.assertEqual(w.meetings.all()[-1]["status"], "done")

    def test_a_meeting_planned_in_a_meeting_belongs_to_its_channel(self):
        w, _, _ = self.talk("hi")
        thread = w.meetings.all()[-1]["thread"]
        go(w, w.meetings.run_request(w.s.agent("dana"), w.s.channel(thread), "tomorrow 11:00 | the next talk | @Dana @Teo | with boss"))
        self.assertEqual(w.cal.entries()[-1]["ch"], "boardroom")


class NaturalTests(unittest.TestCase):
    """No commands: meetings come out of what people say."""

    def ask(self, w, reply, ch="engineering", text="nova, let's sit down"):
        old, w.llm.reply = w.llm.reply, lambda m, s, u: reply if "LENGTH for this message" in u and "in a meeting, talking" not in u else old(m, s, u)
        go(w, w.on_boss_message(ch, text))
        w.llm.reply = old

    def live(self, w):
        return [e for e in w.cal.entries() if e.get("live") and e["status"] == "pending"]

    def test_you_ask_for_a_meeting(self):
        w, said, llm = world()
        self.ask(w, "Sure, at 3. [[MEETING: 15:00 | engine budget | @Nova @Vera | with boss]] [[EVENT: 15:00 | engine budget with @Vera]]")
        self.assertIn("MEETING: only if the boss", llm.calls[0][2])
        self.assertEqual([x for _, _, x in said], ["Sure, at 3."])
        (e,) = w.cal.entries()
        self.assertEqual((e["agent"], e["with"], e["title"], e["live"]["boss"]), ("nova", ["vera"], "engine budget", True))

    def test_right_now_and_only_the_others(self):
        w, said, _ = world()
        self.ask(w, "On it. [[MEETING: now | the leak | @Teo @Vera | without boss]]")  # nova arranges it but isn't in it
        self.assertEqual({a for a, _ in talk(w)}, {"teo", "vera"})
        self.assertIn("Notes", said[-1][2])

    def test_one_to_one_in_private_stays_private(self):
        w, said, _ = world()
        self.ask(w, "Sure. [[MEETING: now | my pay | @Nova | with boss]]", ch="dm-nova")
        self.assertEqual(w.start_thread.await_args.args[0], "dm-nova")

    def test_unclear_time_is_said(self):
        w, _, llm = world()
        self.ask(w, "Sure. [[MEETING: whenever | x y z | @Nova | with boss]]")
        self.assertEqual(self.live(w), [])
        self.assertTrue(any('not planned' in u for _, _, u in llm.calls))  # said by a person, in their own words

    def test_change_it_by_talking(self):
        w, _, llm = world()
        self.ask(w, "Ok. [[MEETING: 15:00 | engine budget | @Nova @Vera | with boss]]")
        n = self.live(w)[0]["id"][-4:]
        self.ask(w, f"No problem. [[MEETING: without boss | {n}]]", text="nova, I can't make it")
        self.assertIn(f"number {n}: engine budget, today 15:00", llm.calls[-1][2])
        self.assertFalse(self.live(w)[0]["live"]["boss"])
        self.ask(w, f"Ok. [[MEETING: move | {n} | 16:00]]")
        self.assertIn("16:00", w.cal.when_text(self.live(w)[0]))
        self.ask(w, f"Ok. [[MEETING: cancel | {n}]]")
        self.assertEqual(self.live(w), [])

    def test_they_call_one_themselves(self):
        idea = "Can we sit down about the valve? [[MEETING: in 20 minutes | the valve | @Nova @Vera | without boss]]"
        for text, booked in ((idea, 1), ("PASS", 0), ("Let's meet at some point!", 0), (idea.replace("in 20 minutes", "soon"), 0)):
            w, said, _ = world(text, meeting_chance=1.0, meeting_invite_chance=0.0, max_own_meetings=1)
            go(w, w.meetings.step())
            self.assertEqual((len(self.live(w)), len(said)), (booked, booked), text)
            w.clock[0] += 3 * 3600
            self.assertFalse(run(w.meetings.step()) and booked)  # the daily maximum

    def test_a_marker_in_ordinary_chatter_does_nothing_and_never_shows(self):
        w, said, _ = world("Hey. [[MEETING: now | x y z | @Nova @Vera | with boss]]")
        go(w, w.speak(w.s.agent("nova"), w.s.channel("engineering"), "chatter"))
        self.assertEqual((said[0][2], w.cal.entries()), ("Hey.", []))

    def test_hr_arranges_interviews_when_you_dont_decide(self):
        w, said, llm = with_shortlist()
        self.assertFalse(run(w.meetings.step()))  # first you get the time to answer
        w.clock[0] += 2 * 3600 + 60
        self.assertTrue(go(w, w.meetings.step()))
        (e,) = self.live(w)
        self.assertEqual((e["live"]["kind"], e["live"]["boss"], said[-1][:2]), ("interview", True, ("dm-dana", "dana")))
        self.assertIn("Ask if they want to be there", llm.calls[-1][2])
        go(w, w.meetings.step())
        self.assertEqual(len(self.live(w)), 1)  # one after the other
        w.cal.finish(e["id"])
        go(w, w.meetings.step())
        w.cal.finish(self.live(w)[0]["id"])
        go(w, w.meetings.step())
        self.assertEqual(self.live(w), [])  # two is enough

    def test_interviews_are_not_mentioned_to_others(self):
        w, _, _ = with_shortlist()
        w.meetings.book_interview("Robin", "tomorrow 10:00")
        self.assertIn("Robin", w.meetings.rule(w.s.agent("dana")))
        self.assertNotIn("Robin", w.meetings.rule(w.s.agent("juno")))


class InterviewTests(unittest.TestCase):
    def interview(self, w, *a, **kw):
        out = w.meetings.book_interview(*a, **kw)
        hold(w)
        return out

    def test_without_you_private_and_with_a_verdict(self):
        w, said, llm = with_shortlist()
        c = w.meetings.candidates()[0]
        self.assertIn("booked", self.interview(w, c["name"], "in 10 minutes", join=False))
        self.assertEqual({ch for ch, _, _ in said}, {"dm-dana"})
        self.assertEqual({a for a, _ in talk(w)}, {"dana", "marcus", c["id"]})  # HR, the future manager and the applicant
        self.assertIn("Advice: **hire**", said[-1][2])
        self.assertIn("Shall we hire", said[-1][2])
        self.assertIn("Solid but was let go", w.transcript(w.s.channel("dm-dana")))
        self.assertEqual(w.state.proposal(c["proposal"])["status"], "pending")  # only you decide

    def test_the_applicant_knows_nothing_from_inside_and_staff_not_the_secret(self):
        w, _, llm = with_shortlist(memory_enabled=True)
        w.state.add_memory("*", "INSIDEFACT", 3)
        c = w.meetings.candidates()[0]
        self.interview(w, str(c["proposal"]), "in 10 minutes", join=False)
        guest = [x for x in llm.calls if x[1].startswith(f"You are {c['name']}")]
        staff = [x for x in llm.calls if x[1].startswith(("You are Dana", "You are Marcus"))]
        self.assertEqual(len(guest), 5)
        for _, system, user in guest:
            self.assertIn("SECRETDOUBT", system)
            for inside in ("INSIDEFACT", "COMPANY STATE", "5,000,000", "Quinn"):
                self.assertNotIn(inside, system + user)
        self.assertTrue(staff)
        self.assertFalse(any("SECRETDOUBT" in s + u for _, s, u in staff))

    def test_you_ask_the_applicant_answers_and_agreed_pay_counts(self):
        w, said, _ = with_shortlist(notes={**VERDICT, "pay": 85000}, memory_enabled=True)
        c = w.meetings.candidates()[0]

        async def f():
            w.meetings.book_interview(c["name"].split()[0], "now")  # starts at once, without waiting for the scheduler
            while not any(a for _, a, _ in said):
                await asyncio.sleep(0)
            n = len(said)
            await w.on_boss_message("dm-dana~555", "why did you leave your last job?")
            self.assertEqual(said[n][1], c["id"])
            await w.drain()
        run(f())
        self.assertIn("Agreed pay: 85,000", said[-1][2])
        row = w.state.proposal(c["proposal"])
        self.assertIn("85,000/year", row["summary"])
        dec(w, c["proposal"], True)
        first_day(w)
        self.assertEqual(w.s.agent(c["id"]).salary, 85000)
        self.assertIn("Solid but was let go", " ".join(w.memory_lines(c["id"])))

    def test_pay_is_ignored_when_absurd_or_agreed_without_you(self):
        w, said, _ = with_shortlist(notes={**VERDICT, "pay": 85000})
        c = w.meetings.candidates()[0]
        self.interview(w, c["name"], "in 10 minutes", join=False)
        self.assertNotIn("Agreed pay", said[-1][2])
        self.assertEqual(json.loads(w.state.proposal(c["proposal"])["payload"])["salary"], c["salary"])

    def test_booking_checks(self):
        w, _, _ = world()
        self.assertIn("nobody on a shortlist", w.meetings.book_interview("Robin"))
        w, _, _ = with_shortlist()
        self.assertIn("Who do you mean", w.meetings.book_interview("ghost"))
        self.assertIn("couldn't read", w.meetings.book_interview("Robin", "whenever"))
        self.assertIn("booked", w.meetings.book_interview("Robin", "tomorrow 10:00"))
        self.assertIn("already an interview", w.meetings.book_interview("Robin", "tomorrow 14:00"))
        w.s.settings.meetings_enabled = False
        self.assertIn("meetings_enabled", w.meetings.book_interview("Quinn", "tomorrow 15:00"))

    def test_turned_down_before_it_started(self):
        w, said, llm = with_shortlist()
        c = w.meetings.candidates()[0]
        w.meetings.book_interview(c["name"], "in 10 minutes")
        dec(w, c["proposal"], False)
        said.clear()
        hold(w)
        self.assertEqual(len(said), 1)
        self.assertTrue(any("didn't happen" in u for _, _, u in llm.calls))  # said by a person, in their own words

    def test_team_applicant_meets_the_supervisor(self):
        w, said, _ = world(notes=VERDICT, teams_enabled=True)
        w.state.put("staff:nova", "[]")
        go(w, w.hr.cmd_teamhire("nova", 1, "technician"))
        shortlist(w)
        said.clear()
        c = w.meetings.candidates()[0]
        self.interview(w, c["name"], "in 10 minutes", join=False)
        self.assertEqual({a for a, _ in talk(w)}, {"dana", "nova", c["id"]})

    def test_by_asking_hr(self):
        w, _, _ = with_shortlist()
        go(w, w.hr.run_actions(w.s.channel("dm-dana"), ["interview | Robin | tomorrow 10:00 | without me"]))
        e = next(e for e in w.cal.entries() if e.get("live"))
        self.assertEqual((e["title"], e["live"]["boss"]), ("interview with Robin Vale", False))


class DiscordTests(unittest.TestCase):
    def test_thread_and_missing_permission(self):
        o = bot().offices[0]
        dch = NS(create_thread=AsyncMock(return_value=NS(id=9)))
        o.channels_by_id["boardroom"] = dch
        self.assertEqual(run(o.world.start_thread("boardroom", "x" * 200)), 9)
        self.assertEqual(len(dch.create_thread.await_args.kwargs["name"]), 100)
        self.assertIs(dch.create_thread.await_args.kwargs["type"], discord.ChannelType.public_thread)
        dch.create_thread.side_effect = forbidden()
        self.assertIsNone(run(o.world.start_thread("boardroom", "x")))

    def test_commands(self):
        b = bot()
        cal = b.offices[0].world.cal
        i = interaction()
        call(b, "meeting", i, person="nova", when="in 2 hours", title="budget", with_person="vera", and_person="marcus", agenda="a point; another")
        self.assertIn("Scheduled", i.response.send_message.await_args.args[0])
        e = cal.entries()[0]
        self.assertEqual((e["with"], e["live"]), (["vera", "marcus"], {"kind": "meeting", "boss": True, "agenda": ["a point", "another"]}))
        call(b, "meeting", interaction(), person="teo", when="in 2 hours", title="dentist", join=False)
        self.assertNotIn("live", cal.entries()[1])  # alone and without you: just away

    def test_reply_to_the_applicant(self):
        o = bot().offices[0]
        o.world.meetings._save([{"id": "m1", "status": "active", "event": "1", "thread": "dm-dana~1", "guest": {"id": "robin", "name": "Robin Vale"}}])
        m = MagicMock(spec=discord.Message)
        m.webhook_id, m.author = 1, NS(name="Robin Vale · Applicant")
        self.assertEqual(o._speaker(m), "robin")


if __name__ == "__main__":
    unittest.main()
