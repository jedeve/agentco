"""Supervisors decide about their own team."""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine.lead import CHOOSE_SYSTEM, SYSTEM  # noqa: E402
from test_hr import first_day, go, shortlist  # noqa: E402
from test_team_agents import grown  # noqa: E402


def world(actions=(), hire=("nova-kai",), chat="Fine.", **kw):
    w, said, llm = grown(**kw)
    w.s.settings.supervisors_decide = True
    base = llm.reply

    def reply(model, system, user):
        if system == SYSTEM:
            return json.dumps({"actions": list(actions)})
        if system == CHOOSE_SYSTEM:
            return json.dumps({"hire": list(hire), "why": {"nova-kai": "Careful hands."}})
        text = base(model, system, user)
        return chat if text == "Fine." and "The boss just spoke" in user else text
    llm.reply = reply
    return w, said, llm


class LeadTests(unittest.TestCase):
    def test_fire_is_replaced_without_asking_you(self):
        w, said, llm = world([{"do": "fire", "who": "nova-lena", "reason": "misses every deadline"}, {"do": "fire", "who": "vera", "reason": "x"}])
        nova, cash = w.s.agent("nova"), w.state.stats()["cash"]
        self.assertEqual(go(w, w.hr.lead.look(nova)), 1)  # vera is not hers to fire
        self.assertIsNone(w.s.agent("nova-lena"))
        self.assertIsNotNone(w.s.agent("vera"))
        self.assertLess(w.state.stats()["cash"], cash)  # severance
        self.assertTrue(any("You let Lena Brandt" in u for _, _, u in llm.calls))  # you hear about it in her DM
        (v,) = w.hr.vac.open_ones()
        self.assertEqual((v["role"], v["manager"], v["count"]), ("Test Technician", "nova", 1))
        said.clear()
        shortlist(w)
        self.assertEqual(w.state.pending_proposals(), [])  # nothing for you to decide
        self.assertEqual(w.hr.vac.open_ones(), [])
        first_day(w)
        self.assertIsNotNone(w.s.agent("nova-kai"))
        self.assertEqual(w.teams.size(nova), 14)
        self.assertFalse(any(ch.startswith("dm-") for ch, _, _ in said))
        section = w.system_prompt(nova)
        self.assertIn("let Lena Brandt", section)
        self.assertIn("Careful hands", section)
        self.assertIn("Careful hands", w.system_prompt(w.s.agent("dana")))
        self.assertNotIn("Careful hands", w.system_prompt(w.s.agent("teo")))

    def test_the_search_goes_on_until_somebody_fits(self):
        w, _, _ = world(hire=())
        self.assertEqual(w.hr.lead.hire(w.s.agent("nova"), 1, "welder"), "")
        for _ in range(3):
            shortlist(w)
            (v,) = w.hr.vac.open_ones()
            self.assertEqual((v["status"], v["filled"], v["applicants"]), ("open", 0, []))

    def test_a_failing_model_still_fills_the_position(self):
        w, _, llm = world()
        base = llm.reply
        llm.reply = lambda m, s, u: 1 / 0 if s == CHOOSE_SYSTEM else base(m, s, u)
        w.hr.lead.hire(w.s.agent("nova"), 1, "welder")
        shortlist(w)
        self.assertEqual(len(w.hr.offers.all()), 1)

    def test_you_tell_a_supervisor(self):
        w, said, llm = world(chat="Will do. [[TEAM: hire | 2 | valve technicians]] [[TEAM: raise | Lena | 5]] [[TEAM: fire | Teo | x]]")
        go(w, w.on_boss_message("dm-nova", "Get two valve technicians and give Lena a raise"))
        self.assertEqual(said[0], ("dm-nova", "nova", "Will do."))
        self.assertEqual(w.hr.vac.open_ones()[0]["count"], 2)
        self.assertEqual(w.s.agent("nova-lena").salary, 89250)
        self.assertIsNotNone(w.s.agent("teo"))
        self.assertTrue(any("did not go through" in u for _, _, u in llm.calls))

    def test_only_supervisors_can(self):
        w, _, llm = world(chat="Sure. [[TEAM: fire | Lena | x]]")
        go(w, w.chans.open_dm(w.s.agent("nova-lena")))
        for who in ("nova-lena", "teo", "dana"):
            go(w, w.on_boss_message(f"dm-{who}", "hi"))
        self.assertIsNotNone(w.s.agent("nova-lena"))

    def test_everyone_has_their_own_moment_once_a_day(self):
        w, _, llm = world()
        looks = lambda: [u.split("SUPERVISOR\n")[1][:6] for _, s, u in llm.calls if s == SYSTEM]  # noqa: E731
        for _ in range(48):
            go(w, w.hr.lead.step())
            w.clock[0] += 1800
        self.assertEqual(len(set(looks())), 4)
        self.assertLessEqual(len(looks()), 8)

    def test_overview_fits_and_adds_up(self):
        w, _, _ = world()
        w.hr.lead.give_raise(w.s.agent("nova"), "Lena", 5)
        text = w.hr.dashboard_text()
        self.assertIn("gave Lena Brandt a raise", text)
        self.assertIn("Waiting for you", text)
        self.assertIn("Teams below them: 26 people", text)


if __name__ == "__main__":
    unittest.main()
