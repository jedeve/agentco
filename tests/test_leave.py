"""Vacation days: asked for, approved by the supervisor and HR, and on the calendar. Sick days are on it too."""
import json
import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine.leave import CATCH_SYSTEM, JUDGE_SYSTEM, WISH_SYSTEM  # noqa: E402
from engine.scenario import PLAYER  # noqa: E402
from test_hr import dec, go  # noqa: E402
from test_world import at, make  # noqa: E402

MON, FRI = date(2027, 1, 11), date(2027, 1, 15)  # the tests start on Tuesday 29 December 2026


def world(yes=True, chat="Fine.", wish=None, scenario="space_company", **kw):
    def reply(model, system, user):
        if system == JUDGE_SYSTEM:
            return json.dumps({"approve": yes, "why": "the test is that week"})
        if system == WISH_SYSTEM:
            return json.dumps(wish or {"first": "2027-01-11", "last": "2027-01-24", "why": "skiing"})
        return chat
    return make(scenario, reply=reply, pto_enabled=True, pto_chance=0.0, calendar_enabled=True, memory_enabled=True, **kw)


def steps(w, n=4, hours=2.0):
    for _ in range(n):
        w.clock[0] += hours * 3600
        if w.phase() != "work":
            w.clock[0] = w.cal.next_workday_start(w.now()).timestamp() + 60
        w.leave.turn()
        go(w, w.leave.step())


class LeaveTests(unittest.TestCase):
    def test_supervisor_then_hr_then_they_are_away(self):
        w, _, llm = world()
        teo = w.s.agent("teo")
        boss = w.s.agent(teo.reports_to)
        e, err = w.leave.ask(teo, MON, date(2027, 1, 17), "skiing")
        self.assertEqual((err, e["days"], e["last"]), ("", 5, "2027-01-15"))  # the weekend is no vacation
        (row,) = w.leave.view()
        self.assertTrue(row["open"])
        self.assertIn(boss.name, row["state"])
        steps(w)
        self.assertIn(boss.name, next(u for _, s, u in llm.calls if s == JUDGE_SYSTEM))
        (row,) = w.leave.view()
        self.assertFalse(row["open"])
        self.assertEqual(row["state"], f"Approved by {boss.name} and HR")
        self.assertEqual(w.state.pending_proposals(), [])  # nothing for you to decide
        self.assertEqual(w.leave.left("teo", 2027), 20)
        self.assertEqual(w.leave.left("teo", 2026), 25)
        self.assertIsNone(w.absence("teo"))
        self.assertIn("skiing", w.system_prompt(teo))
        w.clock[0] = at(2027, 1, 13, 11)
        w.leave.turn()
        self.assertEqual(w.status_of("teo")[2], "On vacation")
        self.assertIn("YOU ARE ON VACATION until Monday", w.system_prompt(teo))
        self.assertIn("On vacation right now: Teo", w.system_prompt(boss))
        w.clock[0] = at(2027, 1, 18, 10)
        w.leave.turn()
        self.assertIsNone(w.absence("teo"))
        self.assertIn("back at work from your vacation", w.system_prompt(teo))
        self.assertEqual(len(w.leave.view()), 1)  # it stays on the calendar

    def test_supervisor_says_no(self):
        w, _, _ = world(yes=False)
        w.leave.ask(w.s.agent("teo"), MON, FRI, "skiing")
        steps(w)
        self.assertEqual(w.leave.view(), [])
        self.assertEqual(w.leave.left("teo", 2027), 25)
        self.assertTrue(any("did not get it" in x for x in w.memory_lines("teo")))

    def test_who_reports_to_you_needs_your_yes(self):
        for approve in (True, False):
            w, _, llm = world()
            vera = next(a for a in w.s.agents if a.reports_to == PLAYER and not a.hr)
            w.leave.ask(vera, MON, FRI, "")
            steps(w)
            self.assertFalse(any(s == JUDGE_SYSTEM for _, s, _ in llm.calls))
            (p,) = w.state.pending_proposals()
            self.assertEqual((p["kind"], p["agent_id"]), ("vacation", vera.id))
            self.assertIn("answer", w.leave.view()[0]["state"])
            dec(w, p["id"], approve)
            self.assertEqual([x["state"] for x in w.leave.view()], ["Approved by you and HR"] if approve else [])

    def test_undecided_requests_lapse(self):
        w, _, _ = world()
        vera = next(a for a in w.s.agents if a.reports_to == PLAYER and not a.hr)
        w.leave.ask(vera, MON, FRI, "")
        steps(w)
        w.clock[0] = at(2027, 1, 11, 9)
        w.leave.turn()
        self.assertEqual((w.leave.view(), w.state.pending_proposals()), ([], []))
        self.assertIsNone(w.absence(vera.id))

    def test_hr_counts(self):
        w, _, _ = world(pto_days=5)
        teo = w.s.agent("teo")
        self.assertIn("5 days left", w.leave.ask(teo, MON, date(2027, 1, 20), "")[1])
        self.assertIsNotNone(w.leave.ask(teo, MON, FRI, "")[0])
        self.assertIn("already", w.leave.ask(teo, FRI, FRI, "")[1])
        self.assertIn("0 days left", w.leave.ask(teo, date(2027, 2, 1), date(2027, 2, 1), "")[1])
        self.assertIsNotNone(w.leave.ask(teo, date(2028, 1, 1), FRI, "")[1])
        self.assertIn("tomorrow", w.leave.ask(teo, date(2026, 12, 29), FRI, "")[1])

    def test_not_half_the_team_at_once(self):
        w, _, _ = world()
        team = [a for a in w.s.agents if a.reports_to == PLAYER]
        lead, *rest = team
        for m in rest[:2]:  # make a team of two below the first
            m.reports_to = lead.id
        a, b = rest[:2]
        w.s.agents[:] = [x for x in w.s.agents if x.reports_to != lead.id or x in (a, b)]
        w.leave.approve(w.leave.ask(a, MON, FRI, "")[0], lead.id)
        e, _ = w.leave.ask(b, FRI, FRI, "")
        self.assertIn(a.name, w.leave.problem(b, e))

    def test_people_ask_by_themselves(self):
        w, _, llm = world()
        w.s.settings.pto_chance = 1.0
        steps(w, 6, 1.0)
        asked = w.leave.all()
        self.assertTrue(1 <= len(asked) <= 6)
        self.assertEqual(len({e["agent"] for e in asked}), len(asked))
        self.assertTrue(all(1 <= e["days"] <= 10 for e in asked))  # never longer than they felt like
        w2, _, llm2 = world(wish={"first": "soon", "last": None})
        self.assertIsNone(go(w2, w2.leave.wish(w2.s.agent("teo"))))

    def test_you_tell_somebody(self):
        w, _, _ = world(chat="Thanks! [[PTO: 2027-01-11 | 2027-01-15 | sleeping]]")
        go(w, w.on_boss_message("dm-teo", "Take that week off"))
        (row,) = w.leave.view()
        self.assertEqual((row["who"], row["open"], row["state"]), ("teo", False, "Approved by you and HR"))
        self.assertEqual(w.leave.run_requests(w.s.agent("teo"), None, ["cancel | 2027-01-11"]), [])
        self.assertEqual(w.leave.view(), [])
        self.assertTrue(w.leave.run_requests(w.s.agent("teo"), None, ["cancel | "]))
        self.assertTrue(w.leave.run_requests(w.s.agent("teo"), None, ["someday | later"]))

    def test_your_yes_replaces_what_they_asked(self):
        w, _, _ = world()
        vera = next(a for a in w.s.agents if a.reports_to == PLAYER and not a.hr)
        w.leave.ask(vera, MON, FRI, "skiing")
        steps(w)
        w.leave.run_requests(vera, None, ["2027-01-11 | 2027-01-15"])
        (row,) = w.leave.view()
        self.assertEqual((row["open"], row["why"]), (False, "skiing"))
        self.assertEqual(w.state.pending_proposals(), [])

    def test_no_meetings_in_it(self):
        w, _, _ = world()
        teo = w.s.agent("teo")
        w.leave.approve(w.leave.ask(teo, date(2026, 12, 31), date(2026, 12, 31), "")[0], "nova")
        e = w.cal.add_event(teo, None, "thursday 10:00-11:00", "Valve review", movable=True)
        self.assertEqual(date.fromtimestamp(e["start"]).isoformat(), "2027-01-01")
        self.assertIn("moved", e)

    def test_sick_days_are_on_the_calendar_and_stay(self):
        w, _, _ = world(sick_chance=1.0)
        w.clock[0] = at(2026, 12, 29, 9, 15)
        go(w, w._roll_absences())
        (row,) = w.leave.view()
        (sick,) = w.absent_ids()
        self.assertEqual((row["who"], row["kind"], row["first"], row["open"]), (sick, "sick", "2026-12-29", False))
        w.leave.turn()
        w.clock[0] = at(2027, 1, 6, 11)
        w.leave.turn()
        self.assertEqual(len(w.leave.view()), 1)
        self.assertEqual(w.leave.left(sick, 2026), 25)  # being sick costs no vacation

    def test_vacation_does_not_stop_others_from_falling_ill(self):
        w, _, _ = world(sick_chance=1.0, max_absent=1)
        w.leave.approve(w.leave.ask(w.s.agent("teo"), date(2026, 12, 30), date(2026, 12, 30), "")[0], "nova")
        w.clock[0] = at(2026, 12, 30, 9, 15)
        w.leave.turn()
        go(w, w._roll_absences())
        self.assertEqual(len(w.absent_ids()), 2)

    def test_without_hr_somebody_else_looks_after_it(self):
        w, _, _ = world(chat="Fine by the captain! [[PTO: yes | Vex]]", scenario="pirate_radio", dm_channels=True)
        self.assertIsNone(w.hr.agent)
        pip, vex, mags = (w.s.agent(i) for i in ("pip", "dj-vex", "mags"))
        self.assertIs(w.leave.keeper, pip)
        w.leave.ask(vex, MON, MON, "a gig ashore")
        steps(w)
        (p,) = w.state.pending_proposals()
        (mail,) = w.state.mails(5)
        self.assertEqual(mail["person"], "pip")  # Pip asks you
        self.assertIn("Pip", w.leave.view()[0]["state"])
        self.assertIn("DJ Vex, Monday 11 January", w.leave.rule(pip))
        self.assertNotIn("WAITING FOR THE BOSS", w.leave.rule(mags))
        self.assertTrue(w.leave.run_requests(mags, None, ["yes | Vex"]))  # not for Mags to pass on
        go(w, self._reply(w, mail["id"]))
        self.assertEqual(w.leave.view()[0]["state"], "Approved by you and Pip Alvarez")
        self.assertEqual(w.state.pending_proposals(), [])
        # Pip's own days: Vex decides, and there is nobody else to ask
        w.leave.ask(pip, FRI, FRI, "")
        steps(w)
        self.assertEqual(w.leave.view()[1]["state"], "Approved by DJ Vex")

    @staticmethod
    async def _reply(w, mid):
        w.mail.write("Yes, let them go.", reply_to=mid)

    def test_who_looks_after_it(self):
        w, _, _ = world()
        self.assertTrue(w.leave.keeper.hr)
        w.s.agent("teo").days_off = True  # you chose somebody
        self.assertEqual(w.leave.keeper.id, "teo")
        w, _, _ = world(scenario="pirate_radio")
        w.s.agent("pip").days_off = False
        self.assertEqual(w.leave.keeper.id, "dj-vex")  # the most senior, with people below them
        w.s.agent("mags").role = "Office Manager"
        self.assertEqual(w.leave.keeper.id, "mags")

    def test_your_own_day_off(self):
        w, _, llm = world(chat="Noted, enjoy! [[PTO: boss | thursday | thursday | ]]")
        go(w, w.on_boss_message("dm-dana", "I want Thursday off"))
        (row,) = w.leave.view()
        self.assertEqual((row["name"], row["first"], row["open"], row["yours"]), ("You", "2026-12-31", False, True))
        self.assertFalse(any(s == CATCH_SYSTEM for _, s, _ in llm.calls))
        self.assertIn("Boss, the boss, is off: Thursday 31 December", w.system_prompt(w.s.agent("teo")))
        w.leave.turn()
        self.assertEqual(len(w.leave.view()), 1)  # you are not an employee who left
        self.assertIn(PLAYER, w.leave.blocks()[0]["agent"])  # no meeting with you is planned then
        dana = w.s.agent("dana")
        self.assertEqual(w.leave.run_requests(dana, None, ["boss | friday | friday | "]), [])
        w.leave.run_requests(dana, None, ["boss | thursday | friday | sleeping"])
        self.assertIn(("2026-12-31", "2027-01-01"), [(x["first"], x["last"]) for x in w.leave.view()])
        self.assertEqual(len(w.leave.view()), 1)
        w.leave.run_requests(dana, None, ["boss | cancel | thursday"])
        self.assertEqual(w.leave.view(), [])

    def test_noted_without_a_marker_is_still_booked(self):
        for by_mail in (False, True):
            w, _, llm = world(chat="Noted.")
            base = llm.reply
            found = {"do": "take", "first": "2026-12-31", "last": "2026-12-31", "why": ""}
            llm.reply = lambda m, s, u: json.dumps(found) if s == CATCH_SYSTEM else base(m, s, u)

            async def write():
                w.mail.write("I want Thursday off", "Thursday", "dana")
            say = (lambda text: write()) if by_mail else (lambda text: w.on_boss_message("dm-dana", text))
            go(w, say("I want Thursday off"))
            self.assertEqual([x["first"] for x in w.leave.view()], ["2026-12-31"], by_mail)
            self.assertTrue(w.leave.remove(w.leave.all()[0]["id"]))
            self.assertEqual(w.leave.view(), [])
            n = len(llm.calls)
            if not by_mail:
                go(w, w.on_boss_message("dm-dana", "How is the budget?"))
                self.assertFalse(any(s == CATCH_SYSTEM for _, s, _ in llm.calls[n:]))  # only when it may be about days off

    def test_your_meetings_that_day_are_mentioned(self):
        w, _, llm = world(chat="Sure. [[PTO: boss | thursday | thursday]]")
        now = w.local_now()
        w.cal.plan("Budget talk", now.replace(day=31, hour=14), now.replace(day=31, hour=15), [w.s.agent("marcus")])
        go(w, w.on_boss_message("dm-dana", "I take Thursday off"))
        self.assertTrue(any("Budget talk" in u and "Ask what should happen" in u for _, _, u in llm.calls))

    def test_only_your_own_can_be_removed(self):
        w, _, _ = world()
        e, _ = w.leave.ask(w.s.agent("teo"), MON, FRI, "")
        self.assertFalse(w.leave.remove(e["id"]))

    def test_off_switch(self):
        w, _, llm = world()
        w.s.settings.pto_enabled = False
        w.s.settings.pto_chance = 1.0
        steps(w)
        self.assertEqual((w.leave.all(), w.leave.section(w.s.agent("teo")), w.leave.file(w.s.agent("teo"))), ([], "", None))


if __name__ == "__main__":
    unittest.main()
