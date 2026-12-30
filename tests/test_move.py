"""Giving somebody another supervisor."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine.scenario import load_scenario  # noqa: E402
from engine.world import World  # noqa: E402
from test_hr import dec, go, hr_world  # noqa: E402
from test_lead import world  # noqa: E402
from test_team_agents import grown  # noqa: E402


def again(w):
    """The same company after a restart."""
    return World(load_scenario(ROOT / "scenarios/space_company"), w.state, w.llm, None, now=w.now)


def move(w, who, to):
    """Propose it and say yes."""
    out = go(w, w.hr.cmd_move(who, to))
    (p,) = w.state.pending_proposals()
    return out, dec(w, p["id"], True)


class MoveTests(unittest.TestCase):
    def test_nothing_happens_before_your_yes(self):
        w, _, _ = hr_world()
        out = go(w, w.hr.cmd_move("teo", "marcus"))
        self.assertIn("instead of Dr. Nova Reyes", out)
        self.assertEqual(w.s.agent("teo").reports_to, "nova")
        self.assertIn("Already waiting", go(w, w.hr.cmd_move("teo", "priya")))
        dec(w, w.state.pending_proposals()[0]["id"], False)
        self.assertEqual(w.s.agent("teo").reports_to, "nova")

    def test_their_own_people_come_along_and_it_survives_a_restart(self):
        w, said, _ = hr_world()
        w.s.settings.memory_enabled = True
        before = w.s.agent("juno").rank
        move(w, "teo", "priya")  # priya reports to vera, so one level deeper than under nova
        for x in (w, again(w)):
            self.assertEqual((x.s.agent("teo").reports_to, x.s.agent("juno").reports_to), ("priya", "teo"))
            self.assertEqual(x.s.agent("juno").rank, before + 1)
        for who in ("teo", "nova", "priya"):
            self.assertTrue(any("Priya" in r["text"] or "works for me now" in r["text"] for r in w.state.memories(who)), who)
        self.assertTrue(any(a == "dana" for _, a, _ in said))
        self.assertIn("You report to Priya", w.system_prompt(w.s.agent("teo")))

    def test_what_can_not_be_done(self):
        w, _, _ = grown()
        for who, to, why in (("vera", "priya", "loop"), ("nova", "juno", "loop"), ("teo", "nova", "already"), ("nova", "me", "already"), ("nova", "nova", "own supervisor"),
                             ("teo", "zork", "don't know"), ("teo", "", "who the new")):
            self.assertIn(why, go(w, w.hr.cmd_move(who, to)))
        w.s.settings.max_team_size = 3
        self.assertIn("limit of 3", go(w, w.hr.cmd_move("nova-lena", "marcus")))
        w.s.settings.max_staff = w.hr.headcount()
        self.assertIn("outside the teams", go(w, w.hr.cmd_move("nova-lena", "me")))
        self.assertEqual(w.state.pending_proposals(), [])

    def test_it_is_checked_again_when_you_say_yes(self):
        w, _, _ = hr_world()
        go(w, w.hr.cmd_move("priya", "bishop"))
        go(w, w.hr.cmd_move("bishop", "priya"))
        first, second = [p["id"] for p in w.state.pending_proposals()]
        dec(w, first, True)
        self.assertIn("loop", dec(w, second, True))
        self.assertEqual((w.s.agent("priya").reports_to, w.s.agent("bishop").reports_to), ("bishop", "vera"))

    def test_somebody_on_a_team_goes_to_the_other_team(self):
        w, _, _ = grown()
        nova, marcus, lena = (w.s.agent(i) for i in ("nova", "marcus", "nova-lena"))
        pay = w.hr.monthly_payroll()
        work = {c for c in marcus.channels if w.teams.allowed_in(w.s.channel(c))}
        left = {c for c in nova.channels if w.teams.allowed_in(w.s.channel(c)) and not w.s.channel(c).social} - work
        self.assertTrue(left & set(lena.channels) and work - set(lena.channels))
        move(w, "Lena", "Marcus")
        self.assertEqual((w.teams.size(nova), w.teams.size(marcus)), (13, 4))
        self.assertAlmostEqual(w.hr.monthly_payroll(), pay)
        for x in (w, again(w)):
            a = x.s.agent("nova-lena")
            self.assertEqual((a.reports_to, a.staff, a.salary), ("marcus", True, 85000))
            self.assertTrue(work <= set(a.channels))
            self.assertFalse(left & set(a.channels))
        self.assertIn("Lena Brandt", w.teams.section(marcus))
        self.assertNotIn("Lena Brandt", w.teams.section(nova))

    def test_channels_you_added_follow_too(self):
        w, _, _ = grown()
        go(w, w.chans.make("valves", "valve work", "nova, nova-lena", social=False))
        go(w, w.chans.make("audit", "the audit", "marcus", social=False))
        move(w, "nova-lena", "marcus")
        for x in (w, again(w)):
            self.assertIn("audit", x.s.agent("nova-lena").channels)
            self.assertNotIn("valves", x.s.agent("nova-lena").channels)

    def test_directly_below_you_they_are_no_longer_on_a_team(self):
        w, _, _ = grown()
        move(w, "nova-lena", "me")
        for x in (w, again(w)):
            a = x.s.agent("nova-lena")
            self.assertEqual((a.reports_to, a.staff, a.rank), ("player", False, 1))
        move(w, "nova-kai" if w.s.agent("nova-kai") else next(a.id for a in w.teams.agents_of(w.s.agent("nova"))), "nova-lena")  # and now they can lead
        self.assertEqual(w.teams.size(w.s.agent("nova-lena")), 1)

    def test_somebody_on_a_team_gets_a_team_and_keeps_their_supervisor(self):
        w, _, _ = grown()
        nova, lena = w.s.agent("nova"), w.s.agent("nova-lena")
        a, b = [x for x in w.teams.agents_of(nova) if x is not lena][:2]
        pay, n = w.hr.monthly_payroll(), w.teams.size(nova)
        out, done = move(w, f"@{a.handle}, {b.id} and {a.id}", "Lena")
        self.assertIn(f"{a.name} ({a.role}) and {b.name} ({b.role}) report to Lena Brandt instead of Dr. Nova Reyes", out)
        self.assertIn("Approved", done)
        self.assertAlmostEqual(w.hr.monthly_payroll(), pay)
        self.assertEqual(w.teams.size(nova), n - 3)
        self.assertEqual(w.teams.pay(lena), w.teams.pay(nova))
        for x in (w, again(w)):
            lead = x.s.agent("nova-lena")
            self.assertEqual((lead.reports_to, lead.staff, x.teams.size(lead)), ("nova", False, 2))
            self.assertEqual({x.s.agent(i.id).reports_to for i in (a, b)}, {"nova-lena"})
        self.assertIn("You report to Dr. Nova Reyes", w.system_prompt(lena))
        w.s.settings.supervisors_decide = w.s.settings.team_agents = True
        self.assertTrue(w.hr.lead.leads(lena))

    def test_a_marker_for_each_is_still_one_decision_and_a_problem_is_said_once(self):
        w, said, llm = grown()
        a, b = [x.id for x in w.teams.agents_of(w.s.agent("nova")) if x.id != "nova-lena"][:2]
        go(w, w.hr.run_actions(w.s.channel("dm-dana"), [f"move | {a} | nova-lena", f"move | {b} | nova-lena"]))
        (p,) = w.state.pending_proposals()
        self.assertIn(" and ", p["summary"])
        self.assertIn("Already waiting", go(w, w.hr.cmd_move(b, "marcus")))
        llm.calls.clear()
        go(w, w.hr.run_actions(w.s.channel("dm-dana"), ["move | nova | juno", "move | vera | priya"]))
        self.assertEqual(sum("loop" in u and "can't be done" in u.split("Recent messages")[-1].split("LENGTH")[0] for _, _, u in llm.calls), 1)

    def test_what_was_settled_a_while_ago_is_found_again(self):
        w, _, llm = hr_world()
        w.s.settings.memory_enabled = True
        w.state.add_memory("*", "Decided in a meeting: Juno and Priya move to Teo", 2, w.now())
        for i in range(30):
            w.state.add_memory("*", f"Something else happened, number {i}, at the pump", 3, w.now())
        go(w, w.on_boss_message("dm-dana", "give Teo the people we discussed"))
        self.assertIn("Juno and Priya move to Teo", next(u for _, _, u in llm.calls if "The boss just spoke" in u))
        w.state.add_message("dm-dana", "player", "Boss", "boss", "ok", False, ts=w.now())

    def test_you_ask_dana_in_the_chat(self):
        w, _, llm = hr_world()
        llm.reply = lambda m, s, u: "I'll prepare that. [[HR: move | teo | player]]" if "The boss just spoke" in u else "Noted."
        go(w, w.on_boss_message("dm-dana", "Let Teo report to me"))
        (p,) = w.state.pending_proposals()
        self.assertIn("reports to you", p["summary"])
        dec(w, p["id"], True)
        self.assertEqual(w.s.agent("teo").reports_to, "player")

    def test_a_supervisor_can_only_suggest_it(self):
        w, _, llm = world([{"do": "move", "who": "nova-lena", "to": "marcus", "why": "she loves numbers"}, {"do": "move", "who": "vera", "to": "marcus", "why": "x"}])
        nova, w.s.settings.memory_enabled = w.s.agent("nova"), True
        self.assertIn("marcus = Marcus", w.hr.lead.look_prompt(nova))
        self.assertEqual(go(w, w.hr.lead.look(nova)), 1)  # vera is not on nova's team
        self.assertEqual(w.s.agent("nova-lena").reports_to, "nova")
        (p,) = w.state.pending_proposals()
        self.assertTrue(any("she loves numbers" in u for _, _, u in llm.calls))
        dec(w, p["id"], False)
        self.assertIn("The boss said no", " ".join(r["text"] for r in w.state.memories("nova")))

    def test_you_tell_the_supervisor(self):
        w, said, _ = world(chat="I'll pass it on to Dana. [[TEAM: move | Lena | Marcus | budget work]]")
        go(w, w.on_boss_message("dm-nova", "Lena should work for Marcus"))
        self.assertEqual(said[0], ("dm-nova", "nova", "I'll pass it on to Dana."))
        self.assertEqual([p["kind"] for p in w.state.pending_proposals()], ["move"])


if __name__ == "__main__":
    unittest.main()
