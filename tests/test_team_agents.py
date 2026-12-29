"""team_agents: everyone on a team is a full employee."""
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine.scenario import PLAYER, load_scenario  # noqa: E402
from engine.world import World  # noqa: E402
from test_hr import dec, first_day, go, shortlist  # noqa: E402
from test_vacancies import NAMED, TEAM  # noqa: E402
from test_world import make  # noqa: E402

FIRST = ["Abel", "Bram", "Cleo", "Dora", "Emil", "Fay", "Gus", "Hugo", "Iris", "Jens", "Kato", "Liv", "Milo", "Nils", "Otis", "Pia", "Quint", "Rhea",
         "Sven", "Tess", "Ugo", "Vito", "Wout", "Xena", "Yara", "Zeno"]


def world(**kw):
    names = iter(FIRST)

    def reply(model, system, user):
        if (m := re.search(r"Invent (\d+) more", user)):
            return json.dumps({"people": [{"name": f"{next(names)} Test{i}", "role": "Technician", "personality": "Calm.", "voice": "short"} for i in range(int(m[1]))]})
        if "Invent ONE" in user:
            return json.dumps({"people": [TEAM[0]]})
        return "Fine."
    w, said, llm = make(reply=reply, teams_enabled=True, payroll_stat="cash", **kw)
    w.s.settings.team_agents = True
    w.state.put("staff:nova", json.dumps(NAMED))
    w.teams.forget_cache()
    return w, said, llm


def grown(**kw):
    w, said, llm = world(**kw)
    w.teams.adopt()
    for _ in range(12):
        go(w, w.teams.step())
    return w, said, llm


class TeamAgentTests(unittest.TestCase):
    def test_everybody_becomes_an_employee_and_costs_the_same(self):
        w, said, _ = world()
        pay, nova = w.hr.monthly_payroll(), w.s.agent("nova")
        w.teams.adopt()
        lena = w.s.agent("nova-lena")  # the id, and so the face, stays
        self.assertEqual((lena.reports_to, lena.salary, lena.staff), ("nova", 85000, True))
        self.assertIsNone(w.s.channel("dm-nova-lena"))
        self.assertNotIn("boardroom", lena.channels)
        self.assertEqual(w.teams.size(nova), 14)
        for _ in range(12):
            go(w, w.teams.step())
        self.assertEqual(sum(a.staff for a in w.s.agents), 26)
        self.assertEqual([w.teams.size(w.s.agent(i)) for i in ("nova", "marcus", "priya", "bishop")], [14, 3, 6, 3])
        self.assertEqual([w.teams.rest(m) for m in w.teams.managers()], [0, 0, 0, 0])
        self.assertAlmostEqual(w.hr.monthly_payroll(), pay)
        self.assertEqual(said, [])  # no welcomes: they were here all along

        w2 = World(load_scenario(ROOT / "scenarios/space_company"), w.state, w.llm, None, now=w.now)
        self.assertEqual(sum(a.staff for a in w2.s.agents), 26)
        self.assertAlmostEqual(w2.hr.monthly_payroll(), pay)

    def test_you_can_talk_to_them_in_private(self):
        w, said, llm = grown()
        go(w, w.chans.open_dm(w.s.agent("nova-lena")))
        go(w, w.on_boss_message("dm-nova-lena", "How is the test stand?"))
        self.assertEqual(said, [("dm-nova-lena", "nova-lena", "Fine.")])
        system = llm.calls[-1][1]
        self.assertIn("You are Lena Brandt", system)
        self.assertIn("YOUR PLACE", system)
        self.assertNotIn("BUDGET:", system)

    def test_a_private_chat_only_when_you_open_it(self):
        w, said, _ = grown()
        dms = lambda w: {c.agent for c in w.s.channels if c.agent}  # noqa: E731
        again = lambda: World(load_scenario(ROOT / "scenarios/space_company"), w.state, w.llm, None, now=w.now)  # noqa: E731
        cast = {a.id for a in w.s.agents if not a.staff}
        self.assertEqual(dms(w), cast)
        self.assertIn("is open", go(w, w.chans.open_dm(w.s.agent("nova-lena"))))
        self.assertIn("already", go(w, w.chans.open_dm(w.s.agent("nova-lena"))))
        self.assertEqual(dms(again()), cast | {"nova-lena"})
        self.assertIn("Closed the private chat", w.chans.close("Lena"))
        self.assertIn("not a channel you added", w.chans.close("dm-nova"))
        self.assertEqual((dms(w), dms(again())), (cast, cast))
        self.assertNotIn("dm-nova-lena", w.s.agent("nova-lena").channels)

        async def broken():
            raise RuntimeError("offline")
        w.roster_changed = broken
        self.assertIn("did not let me", go(w, w.chans.open_dm(w.s.agent("nova-lena"))))
        self.assertEqual((dms(w), dms(again())), (cast, cast))

    def test_chats_from_before_are_kept_if_they_were_used(self):
        w, _, _ = grown()
        w.state.db.execute("DELETE FROM kv WHERE key='dms'")
        w.state.add_message("dm-nova-lena", "nova-lena", "Lena", "x", "hi", True, ts=w.now())
        w2 = World(load_scenario(ROOT / "scenarios/space_company"), w.state, w.llm, None, now=w.now)
        self.assertEqual([a.id for a in w2.s.agents if a.staff and w2.s.channel(f"dm-{a.id}")], ["nova-lena"])

    def test_room_for_hires_reviews_and_everyone_in_the_boardroom(self):
        w, _, _ = grown()
        self.assertEqual(w.hr.headcount(), 8)
        self.assertIn("HR is opening", go(w, w.hr.cmd_hire("a cook")))
        w.clock[0] += 15 * 86400
        seen = []

        async def review(a, auto=False):
            seen.append(a)
            return True
        w.hr.run_review = review
        go(w, w.hr._due_review())
        self.assertFalse(seen[0].staff)
        go(w, w.chans.make("boardroom", people="everyone"))
        self.assertFalse(any(a.staff for a in w.s.members("boardroom")))

    def test_hire_cut_and_fire(self):
        w, said, _ = grown()
        nova = w.s.agent("nova")
        go(w, w.hr.cmd_teamhire("nova", 1, "technician"))
        shortlist(w)
        dec(w, w.state.pending_proposals()[0]["id"], True)
        first_day(w)
        self.assertIn("nova-kai", [a.id for a in w.s.agents])
        self.assertTrue(any(who == "nova-kai" for _, who, _ in said))
        self.assertEqual(w.teams.size(nova), 15)

        go(w, w.hr.cmd_teamcut("nova", "2", "budget"))
        dec(w, w.state.pending_proposals()[-1]["id"], True)
        self.assertEqual(w.teams.size(nova), 13)
        self.assertIsNone(w.s.agent("nova-kai"))  # the last one in
        go(w, w.hr.cmd_teamcut("nova", "Lena", "budget"))
        dec(w, w.state.pending_proposals()[-1]["id"], True)
        self.assertIsNone(w.s.agent("nova-lena"))
        self.assertIsNone(w.s.channel("dm-nova-lena"))
        self.assertEqual(w.teams.size(nova), 12)

    def test_the_team_survives_its_supervisor(self):
        w, _, _ = grown()
        go(w, w.hr.cmd_fire("nova", "x"))
        self.assertIn("team of 14 moves to Teo", w.state.pending_proposals()[-1]["summary"])
        dec(w, w.state.pending_proposals()[-1]["id"], True)
        self.assertEqual(w.teams.size(w.s.agent("teo")), 14)
        self.assertEqual(w.teams.lead("nova").id, "teo")
        dec_ids = [a.id for a in w.teams.agents_of(w.s.agent("marcus"))]
        go(w, w.hr.cmd_fire("marcus", "x"))
        dec(w, w.state.pending_proposals()[-1]["id"], True)
        self.assertEqual({w.s.agent(i).reports_to for i in dec_ids}, {PLAYER})

    def test_they_speak_up_less_by_themselves(self):
        w, _, _ = grown()
        n = sum(w.pick(w.s.agents).staff for _ in range(4000)) / 4000
        self.assertAlmostEqual(n, 26 * .3 / (26 * .3 + 8), delta=0.04)

    def test_huddles_still_work(self):
        w, _, _ = grown()
        w.llm.reply = json.dumps({"lines": [{"who": a.id, "text": f"Hi from {a.id}"} for a in w.s.agents if a.staff]})
        self.assertTrue(go(w, w.teams.huddle(w.s.agent("nova"), w.s.channel("engineering"))))


if __name__ == "__main__":
    unittest.main()
