"""Regressions: one test per bug that was found in review."""
import io
import json
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine.agenda import parse_when  # noqa: E402
from engine.llm import ClaudeCLI, THINKING_ROOM, thinking_options  # noqa: E402
from engine.scenario import PLAYER  # noqa: E402
from engine.sheets import build_workbook, sanitize_sheet  # noqa: E402
from engine.world import is_pass  # noqa: E402
from test_hr import dec, first_day, go  # noqa: E402
from test_llm import fake_claude  # noqa: E402
from test_tasks import rounds, steady, world as tasks_world  # noqa: E402
from test_team_agents import grown  # noqa: E402
from test_vacancies import NAMED, world  # noqa: E402
from test_world import make, run  # noqa: E402

LENA = {**NAMED[0], "id": "nova-kai", "name": "Kai Moreau", "salary": 85000}


def fire(w, who):
    go(w, w.hr.cmd_fire(who, "x"))
    pid = w.state.pending_proposals()[-1]["id"]
    return dec(w, pid, True)


class FiredSupervisorTests(unittest.TestCase):
    def open_with_applicant(self, w, manager):
        vac, _ = w.hr.vac.open("team", "welder", w.s.agent(manager), 1)
        vac["applicants"] = [dict(LENA)]
        vac["arrivals"] = []
        w.hr.vac._update(vac)
        w.clock[0] += 3 * 86400
        return vac["id"]

    def test_team_vacancy_goes_on_under_the_successor(self):
        w, _, _ = world()
        vid = self.open_with_applicant(w, "nova")
        fire(w, "nova")
        go(w, w.hr.step())  # used to raise on every tick
        self.assertEqual(w.hr.vac.get(vid)["status"], "review")
        size = w.teams.size(w.s.agent("teo"))
        dec(w, w.state.pending_proposals()[0]["id"], True)
        first_day(w)
        self.assertEqual(w.teams.size(w.s.agent("teo")), size + 1)

    def test_team_vacancy_closes_when_nobody_takes_over(self):
        w, said, _ = world()
        vid = self.open_with_applicant(w, "marcus")
        fire(w, "marcus")
        go(w, w.hr.step())
        self.assertEqual(w.hr.vac.get(vid)["status"], "closed")
        self.assertTrue(any('no longer exists' in u for _, _, u in w.llm.calls))  # said by a person, in their own words

    def test_team_moves_and_keeps_its_pay(self):
        w, _, _ = world()
        nova = w.s.agent("nova")
        before, cash = w.hr.monthly_payroll(), w.state.stats()["cash"]
        go(w, w.hr.cmd_fire("nova", "x"))
        self.assertIn("team of 14 moves to Teo", w.state.pending_proposals()[0]["summary"])
        dec(w, w.state.pending_proposals()[0]["id"], True)
        self.assertAlmostEqual(before - w.hr.monthly_payroll(), nova.salary / 12)
        self.assertEqual(cash - w.state.stats()["cash"], round(nova.salary / 12))
        self.assertEqual([p.name for p in w.teams.staff_of("teo")], ["Lena Brandt"])

    def test_merging_two_teams_keeps_the_total_cost(self):
        w, _, _ = world()
        w.s.agent("priya").reports_to = "nova"
        w.s.agent("priya").salary, before = 125000, w.teams.payroll_yearly()
        w.teams.hand_over(w.s.agent("priya"), w.s.agent("nova"))
        self.assertEqual(w.teams.size(w.s.agent("nova")), 20)
        self.assertAlmostEqual(w.teams.payroll_yearly(), before)

    def test_team_without_successor_gets_severance(self):
        w, _, _ = world()
        marcus, cash = w.s.agent("marcus"), w.state.stats()["cash"]
        fire(w, "marcus")
        self.assertEqual(cash - w.state.stats()["cash"], round((marcus.salary + 3 * 58000) / 12))


class ApprovalTests(unittest.TestCase):
    def hr_says(self, w, llm, text):
        llm.reply = lambda m, s, u: text if "You are Dana" in s and "The boss just spoke" in u else "Noted."
        go(w, w.on_boss_message("dm-dana", "about teo"))

    def test_nothing_is_prepared_and_approved_in_one_reply(self):
        for marker in ("[[HR: approve]]", "[[HR: approve | 1]]"):
            w, said, llm = make()
            self.hr_says(w, llm, "Sure. [[HR: fire | teo | late]] " + marker)
            self.assertIsNotNone(w.s.agent("teo"))
            self.assertTrue(any('only just been prepared' in u for _, _, u in llm.calls))  # said by a person, in their own words
            self.hr_says(w, llm, "Done. [[HR: approve]]")  # the boss has seen it now
            self.assertIsNone(w.s.agent("teo"))


class TalkingTests(unittest.TestCase):
    def test_pass_is_only_pass(self):
        for t in ("PASS", "PASS.", "pass", "**PASS**", "PASS - nothing to add", "PASS\n\n(not my area)"):
            self.assertTrue(is_pass(t), t)
        for t in ("Passing this to Nova.", "Pass it to Marcus.", "PASSED all tests!", "pass me the wrench", "I'll pass"):
            self.assertFalse(is_pass(t), t)
        w, _, _ = make(reply="Passing this to Nova.")
        self.assertEqual(run(w.speak(w.s.agent("vera"), w.s.channel("boardroom"), "reply")), "Passing this to Nova.")

    def test_a_late_answer_or_callback_still_opens_the_floor(self):
        def reply(m, s, u):
            return "Good! [[OTHERS]]" if "The boss just spoke. Write" in u or "Now give them the real answer" in u else "Same here."
        for late in (True, False):
            w, said, _ = make(reply=reply, followup_chance=0.0, busy_chance=0.0 if late else 1.0)
            if late:
                w.attention_delay = lambda *a: 100.0
            go(w, w.on_boss_message("boardroom", "how was everyone's weekend?"))
            self.assertGreater(len({a for _, a, _ in said}), 1, late)
            self.assertFalse(any("[[" in t for _, _, t in said))


class BudgetTests(unittest.TestCase):
    def test_pause_stops_every_call(self):
        w, said, llm = make(memory_enabled=True, social_enabled=True)
        w.set_paused(True)
        dana, ch = w.s.agent("dana"), w.s.channel("boardroom")
        self.assertIsNone(go(w, w.social.start_arc()))
        self.assertIn("paused", go(w, w.hr.cmd_review("teo")))
        go(w, w._share_sheet(dana, ch, "budget"))
        go(w, w.speak(dana, ch, "reply"))
        go(w, w.reflect(ch))
        self.assertEqual((llm.calls, said), ([], []))

    def test_silent_calls_count_toward_the_cap(self):
        w, _, llm = make(reply="PASS", daily_message_cap=5)
        for _ in range(100):
            w._quiet.clear()
            run(w.chatter_tick())
        self.assertLessEqual(len(llm.calls), 20)
        self.assertTrue(w.cap_reached())
        w.clock[0] += 86400
        self.assertFalse(w.cap_reached())

    def test_the_cap_follows_the_local_day(self):
        w, _, _ = make(daily_message_cap=1, timezone="Europe/Amsterdam")
        w.clock[0] = int(datetime(2026, 12, 29, 22, 30, tzinfo=timezone.utc).timestamp())  # 23:30 local
        w.state.add_message("boardroom", "vera", "Vera", "COO", "hi", True, ts=w.now())
        self.assertFalse(World_at(w, 3600).cap_reached())  # 00:30 local, still the same UTC day

    def test_boss_is_told_once_why_nobody_answers(self):
        w, said, llm = make(daily_message_cap=0, memory_enabled=True)
        for _ in range(3):
            go(w, w.on_boss_message("boardroom", "vera, status?"))
        self.assertEqual(len(said), 1)
        self.assertIn("limit", said[0][2])
        self.assertEqual(llm.calls, [])


def World_at(w, later):
    from zoneinfo import ZoneInfo

    w.tz = ZoneInfo("Europe/Amsterdam")
    w.clock[0] += later
    return w


class SmallerTests(unittest.TestCase):
    def test_closing_a_vacancy_while_an_applicant_is_invented(self):
        w, _, llm = world()
        w.hr.vac.open("agent", "a data analyst")
        inner = llm.reply

        def reply(m, s, u):
            w.hr.vac.close(1)
            return inner(m, s, u)
        llm.reply = reply
        w.clock[0] += 3 * 86400
        go(w, w.hr.vac.step())
        self.assertEqual(w.hr.vac.get(1)["status"], "closed")
        self.assertEqual(w.state.pending_proposals(), [])

    def test_old_important_memories_are_still_considered(self):
        w, _, _ = make()
        w.state.add_memory("vera", "IMPORTANT", 3)
        for i in range(60):
            w.state.add_memory("vera", f"small thing {i}", 1)
        self.assertIn("IMPORTANT", w.memory_lines("vera"))

    def test_natural_times(self):
        now = datetime(2026, 12, 29, 11, tzinfo=timezone.utc)
        for text, day, hour in (("tomorrow at 15:00", 30, 15), ("at 3pm", 29, 15), ("noon", 29, 12), ("by 16:00", 29, 16),
                                ("friday at noon", 1, 12), ("by eod", 29, 18), ("tomorrow 15:00", 30, 15)):
            got = parse_when(text, now)
            self.assertIsNotNone(got, text)
            self.assertEqual((got[0].day, got[0].hour), (day, hour), text)
        self.assertIsNone(parse_when("at some point", now))

    def test_back_from_leave_is_not_sick(self):
        w, _, _ = make()
        for reason, mine, others in (("leave", "had time off", "Just back from time off: Dr. Nova"), ("sick", "were out sick", "Just back from being sick: Dr. Nova")):
            w.state.put("absent:nova", json.dumps({"reason": reason, "until": w.now() - 10, "days": 1}))
            self.assertIn(mine, w.system_prompt(w.s.agent("nova")))
            self.assertIn(others, w.system_prompt(w.s.agent("vera")))

    def test_model_text_never_becomes_a_formula(self):
        import openpyxl

        d = sanitize_sheet({"title": "t", "tables": [{"name": "n", "columns": ["=1+1", "b"], "rows": [["x", '=HYPERLINK("http://e")']]}]}, set())
        blob = build_workbook(d, company="c", author="a", role="r", when="w", stats={}, ongoing=["=2+2"], ledger=[])
        for ws in openpyxl.load_workbook(io.BytesIO(blob)):
            self.assertFalse([c.coordinate for row in ws.iter_rows() for c in row if c.data_type == "f"])

    def test_thinking_never_eats_a_short_reply(self):
        self.assertEqual(thinking_options("claude-sonnet-5-5", 250), {"max_tokens": 250, "thinking": {"type": "between_tools"}})
        self.assertEqual(thinking_options("claude-haiku-5-5", 250), {"max_tokens": 250, "thinking": {"type": "disabled"}})
        self.assertEqual(thinking_options("claude-opus-5-5", 250), {"max_tokens": 250 + THINKING_ROOM})


class SecondReviewTests(unittest.TestCase):
    def test_work_done_alone_is_reported(self):
        w, said, llm = tasks_world(plans={"nova": [("nobody", "x", 0)]}, work=steady())
        w.tasks.order(w.s.agent("nova"), "Write the plan", None, PLAYER)
        rounds(w, 6)
        self.assertEqual([(t["status"], t.get("told")) for t in w.tasks.all()], [("done", True)])
        self.assertEqual([c for c, _, _ in said], ["dm-nova"])  # once
        self.assertTrue(any("you did this yourself" in u for _, _, u in llm.calls))

    def test_an_order_moves_on_when_there_is_nobody_left_to_divide_it_among(self):
        w, said, _ = tasks_world(work=steady())
        w.tasks.order(w.s.agent("nova"), "Write the plan", None, PLAYER)
        for a in w.s.reports_of("nova"):
            a.reports_to = "marcus"
        w.teams.forget_cache()
        rounds(w, 6)
        self.assertEqual([t["status"] for t in w.tasks.all()], ["done"])
        self.assertEqual(len(said), 1)

    def test_a_deputy_who_did_it_alone_finishes_the_whole(self):
        w, said, _ = tasks_world(plans={"nova": [("teo", "Fix the engine", 0)], "teo": [("nobody", "x", 0)]}, work=steady())
        w.tasks.order(w.s.agent("nova"), "Write the plan", None, PLAYER)
        rounds(w, 8)
        self.assertEqual({t["status"] for t in w.tasks.all()}, {"done"})
        self.assertEqual(len(said), 1)

    def test_a_meeting_keeps_its_goal_when_you_move_it(self):
        w, _, _ = make(calendar_enabled=True, meetings_enabled=True)
        w.start_thread = lambda *_: None
        nova, marcus = w.s.agent("nova"), w.s.agent("marcus")
        live = {"kind": "meeting", "boss": True, "agenda": ["price"], "goal": "Pick a supplier", "from": "m1"}
        e = w.cal.add_event(nova, None, "tomorrow 11:00-11:30", "Suppliers", source="boss", others=["marcus"], live=live)
        start = w.local_now().replace(hour=14, minute=0, second=0, microsecond=0) + timedelta(days=1)
        self.assertEqual(w.cal.plan("Suppliers", start, start + timedelta(hours=1), [nova, marcus], eid=e["id"])["live"], live)
        fresh = w.cal.plan("Lunch", start + timedelta(hours=2), start + timedelta(hours=3), [nova])
        self.assertEqual(fresh["live"], {"kind": "meeting", "boss": True, "agenda": []})

    def test_notes_for_a_character_are_never_posted_as_they_are(self):
        w, said, llm = make(reply="We let Lena go today.")
        ch, nova, answer = w.s.channel("dm-nova"), w.s.agent("nova"), llm.reply

        def down(*_):
            raise RuntimeError("no answer")
        llm.reply = down
        facts = "You let Lena go. You don't need anything from the boss."

        async def tell():
            w.tell(ch, nova, facts)
        go(w, tell())
        self.assertEqual(said, [])
        w.clock[0] += 301
        self.assertFalse(run(w._untold_step()))  # still down: they keep it, and wait longer
        llm.reply = answer
        w.clock[0] += 301
        self.assertFalse(run(w._untold_step()))
        w.clock[0] += 301
        self.assertTrue(run(w._untold_step()))
        self.assertEqual(said, [("dm-nova", "nova", "We let Lena go today.")])
        self.assertIn(facts, llm.calls[-1][2])
        w.clock[0] += 86400
        self.assertFalse(run(w._untold_step()))  # and not again

    def test_what_could_not_be_told_waits_for_the_end_of_a_pause(self):
        w, said, _ = make(reply="Done.")
        w.set_paused(True)

        async def tell():
            w.tell(w.s.channel("dm-nova"), w.s.agent("nova"), "It is on the calendar.")
        go(w, tell())
        w.clock[0] += 600
        self.assertFalse(run(w.chatter_tick()))
        self.assertEqual(said, [])
        w.set_paused(False)
        self.assertTrue(run(w.chatter_tick()))
        self.assertEqual(said, [("dm-nova", "nova", "Done.")])

    def test_a_team_nobody_takes_over_really_works_for_you(self):
        w, _, _ = grown()
        for a in w.s.agents:
            if a.id == "teo" or a.reports_to == "teo":
                a.reports_to = "marcus"
        w.teams.forget_cache()
        team = [a.id for a in w.teams.agents_of(w.s.agent("nova"))]
        count = w.hr.headcount()
        fire(w, "nova")
        self.assertEqual({(w.s.agent(i).reports_to, w.s.agent(i).staff) for i in team}, {(PLAYER, False)})
        self.assertEqual(w.hr.headcount(), count - 1 + len(team))
        self.assertFalse(json.loads(w.state.person(team[0])["spec"])["staff"])  # also after a restart

    def test_severance_is_their_own_pay(self):
        w, _, _ = grown()
        nova, lena = w.s.agent("nova"), w.s.agent("nova-lena")
        lena.salary = 240000
        last = w.teams.agents_of(nova)[-2:]
        self.assertEqual(w.teams.pay_of(nova, 2), sum(a.salary for a in last))
        cash = w.state.stats()["cash"]
        go(w, w.hr.cmd_teamcut("nova", "Lena", "budget"))
        self.assertIn("20,000", w.state.pending_proposals()[-1]["summary"])
        dec(w, w.state.pending_proposals()[-1]["id"], True)
        self.assertAlmostEqual(w.state.stats()["cash"], cash - 20000)

    def test_an_agreed_action_can_be_further_away_than_a_promise(self):
        w, _, _ = make(calendar_enabled=True)
        nova, ch = w.s.agent("nova"), w.s.channel("engineering")
        day = w.local_now() + timedelta(days=6)
        when = f"{day:%A} 12:00".lower()
        self.assertIsNone(w.cal.add_promise(nova, ch, when, "Send the test plan"))
        p = w.cal.add_promise(nova, ch, when, "Send the test plan", always=True)
        self.assertEqual(datetime.fromtimestamp(p["deadline"], w.tz).date(), day.date())

    def test_the_subscription_backend_never_sees_the_api_key(self):
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "secret", "CLAUDE_CODE_OAUTH_TOKEN": "token"}):
            out = run(ClaudeCLI(binary=fake_claude('echo "[$ANTHROPIC_API_KEY][$CLAUDE_CODE_OAUTH_TOKEN]"')).complete("m", "s", "u", 10))
        self.assertEqual(out.strip(), "[][token]")


if __name__ == "__main__":
    unittest.main()
