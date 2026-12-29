"""A yes to an applicant sends an offer; they join on the first day they named themselves."""
import sys
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine.scenario import PLAYER, load_scenario  # noqa: E402
from engine.world import World  # noqa: E402
from test_hr import dec, first_day, go, shortlist  # noqa: E402
from test_vacancies import world  # noqa: E402


def offered(**kw):
    """Robin has just been approved."""
    w, said, llm = world(**kw)
    go(w, w.hr.cmd_hire("a data analyst"))
    shortlist(w)
    w.said_before = len(said)
    dec(w, w.state.pending_proposals()[0]["id"], True)
    return w, said, llm


def step_at(w, ts):
    w.clock[0] = ts
    return go(w, w.hr.offers.step())


class OfferTests(unittest.TestCase):
    def test_a_yes_changes_nothing_in_the_company_yet(self):
        w, said, _ = offered(memory_enabled=True)
        self.assertFalse(go(w, w.hr.offers.step()))  # no answer yet
        self.assertIsNone(w.s.agent("robin"))
        self.assertIsNone(w.s.channel("dm-robin"))
        self.assertIsNone(w.state.person("robin"))
        self.assertEqual(said[w.said_before:], [])  # nobody is welcomed
        self.assertFalse(any("Robin" in m for m in w.memory_lines("teo")))
        self.assertIn("no answer yet", w.hr.prompt_section(w.hr.agent))
        self.assertNotIn("no answer yet", w.hr.prompt_section(w.s.agent("teo")))
        self.assertIn("Offers out", w.hr.dashboard_text())

    def test_they_accept_with_a_date_and_join_that_morning(self):
        w, said, llm = offered()
        (o,) = w.hr.offers.all()
        self.assertTrue(step_at(w, o["answer"]))
        (o,) = w.hr.offers.all()
        day = datetime.fromtimestamp(o["start"], w.tz)
        self.assertGreater(day.date(), w.local_now().date())
        self.assertLess(day.weekday(), 5)
        self.assertEqual(day.hour, int(w.s.settings.work_hours[0]))
        self.assertTrue(any("accepted the offer" in u and f"{day:%A %d %B}" in u for _, _, u in llm.calls))  # HR passes it on
        self.assertEqual({c for c, _, _ in said[w.said_before:]}, {"dm-dana"})
        self.assertFalse(step_at(w, o["start"] - 60))
        self.assertIsNone(w.s.agent("robin"))
        self.assertTrue(step_at(w, o["start"]))
        self.assertIsNotNone(w.s.agent("robin"))
        self.assertEqual(w.state.person("robin")["hired_ts"], o["start"])
        self.assertTrue(any(a == "robin" for _, a, _ in said))
        self.assertEqual(w.hr.offers.all(), [])
        self.assertFalse(go(w, w.hr.offers.step()))

    def test_the_answer_waits_while_hr_is_out(self):
        w, _, _ = offered()
        (o,) = w.hr.offers.all()
        w.state.put("absent:dana", '{"reason": "sick", "since": 0, "until": %f}' % (o["answer"] + 86400))
        self.assertFalse(step_at(w, o["answer"]))
        self.assertTrue(step_at(w, o["answer"] + 86401))

    def test_an_offer_survives_a_restart(self):
        w, _, _ = offered()
        w2 = World(load_scenario(ROOT / "scenarios/space_company"), w.state, w.llm, None, now=lambda: w.clock[0])
        self.assertIsNone(w2.s.agent("robin"))
        self.assertEqual(w2.hr.offers.names(), {"robin"})

    def test_offers_count_as_staff_and_keep_their_name(self):
        w, _, _ = offered()
        w.s.settings.max_staff = len(w.s.agents) + 1
        self.assertIn("limit", go(w, w.hr.cmd_hire("a cook")))
        spec = w.hr.offers.person(w.hr.offers.all()[0])
        self.assertIsNone(w.hr.sanitize_candidate({**spec, "id": "robin2", "name": "Robin Other"}, "x"))

    def test_the_manager_left_before_the_first_day(self):
        w, _, _ = offered()
        w.hr._do_fire({"agent_id": "marcus"}).close()
        first_day(w)
        self.assertEqual(w.s.agent("robin").reports_to, PLAYER)


if __name__ == "__main__":
    unittest.main()
