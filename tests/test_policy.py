"""Company policies agreed in the chat."""
import sys
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine.policy import span  # noqa: E402
from test_world import FakeLLM, run  # noqa: E402
from engine.scenario import load_scenario  # noqa: E402
from engine.state import State  # noqa: E402
from engine.world import World  # noqa: E402

HOURS = "[[POLICY: hours | 10:00-15:00 | 6:00-19:00]]"


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.llm, self.said, self.state = FakeLLM(), [], State()
        self.w = self.world()
        self.hr = self.w.hr.agent
        self.dm = self.w.hr.dm()

    def world(self):
        async def say(cid, agent, text, waited=0.0):
            self.said.append((cid, agent, text))
        w = World(load_scenario(ROOT / "scenarios" / "space_company"), self.state, self.llm, say)
        w.holidays = None

        async def no_wait(seconds):
            pass
        w.sleep = no_wait
        return w

    def at(self, hour, minute=0, day=29):
        stamp = datetime(2026, 12, day, hour, minute, tzinfo=self.w.tz).timestamp()
        self.w.now = lambda: stamp

    def boss_hears(self, marker, agent=None, mode="reply"):
        self.llm.reply = f"Sure. {marker}"

        async def go():
            await self.w.speak(agent or self.hr, self.dm, mode)
            await self.w.drain()
        run(go())

    agree = boss_hears

    def test_a_clear_decision_applies_at_once_without_any_forms(self):
        self.boss_hears(HOURS)
        self.assertEqual(self.w.s.settings.work_hours, (10, 15))
        self.assertNotIn("[[", self.said[0][2])
        self.assertFalse(any("Proposal" in (t or "") or "yes or no" in (t or "") for _, _, t in self.said))
        self.assertEqual(self.state.pending_proposals(), [])

    def test_others_cannot_change_policy(self):
        other = next(a for a in self.w.s.agents if not a.hr)
        self.boss_hears("[[POLICY: chat | quieter]]", agent=other)
        self.assertEqual(self.w.policy.lines(), [])

    def test_everyone_has_their_own_hours_within_the_limits(self):
        self.agree(HOURS)
        self.at(12)
        own = [self.w.policy.hours_of(a.id) for a in self.w.s.agents]
        for start, end in own:
            self.assertTrue(6 <= start <= 10 and 15 <= end <= 19, (start, end))
        self.assertGreater(len(set(own)), 3)
        self.assertEqual(own, [self.w.policy.hours_of(a.id) for a in self.w.s.agents])

    def test_status_follows_their_own_day(self):
        self.agree(HOURS)
        aid = self.w.s.agents[0].id
        self.at(5, 30)
        self.assertEqual(self.w.status_of(aid), ("offline", "", ""))
        self.at(12)
        self.assertEqual(self.w.status_of(aid)[0], "online")
        self.at(19, 30)
        self.assertEqual(self.w.status_of(aid), ("offline", "", ""))
        self.at(12, day=26)  # a Saturday
        self.assertEqual(self.w.status_of(aid)[2], "Weekend")

    def test_rules_reach_everyone_survive_a_restart_and_can_be_dropped(self):
        self.agree("[[POLICY: rule | No work talk during lunch.]]")
        self.agree(HOURS)
        self.w = self.world()
        other = next(a for a in self.w.s.agents if not a.hr)
        self.assertIn("No work talk during lunch.", self.w.system_prompt(other))
        self.assertEqual(self.w.s.settings.work_hours, (10, 15))
        self.hr, self.dm = self.w.hr.agent, self.w.hr.dm()
        self.agree("[[POLICY: drop | hours]]")
        self.agree("[[POLICY: drop | 1]]")
        self.assertEqual(self.w.policy.lines(), [])
        self.assertEqual(self.w.s.settings.work_hours, (9.0, 18.0))

    def test_reading_hours(self):
        self.assertEqual(span("10 to 15:30"), (10, 15.5))
        self.assertIsNone(span("whenever"))
        self.assertIsNone(span("15-10"))


if __name__ == "__main__":
    unittest.main()
