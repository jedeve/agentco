"""The office keeps talking in work hours when the boss is away."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_world import at, make, run  # noqa: E402


class SilenceTests(unittest.TestCase):
    def day(self, start, hours, **kw):
        """Tick every 90 s; returns the minutes at which something was said."""
        w, said, llm = make(max_agent_streak=0, quiet_gap_minutes=(15, 120), daily_message_cap=10**6, **kw)
        w.clock[0] = start
        w.state.put(f"greeting:{w.local_now().date().isoformat()}", "1")
        w.state.put(f"signoff:{w.local_now().date().isoformat()}", "1")
        times, n = [], 0
        for i in range(int(hours * 40)):
            run(w.chatter_tick())
            if len(said) > n:
                times.append(i * 1.5)
                n = len(said)
            w.clock[0] += 90
        return times, w, said, llm

    def test_a_work_day_without_the_boss(self):
        times, _, said, llm = self.day(at(2026, 12, 29, 9), 9)
        gaps = [b - a for a, b in zip([0, *times], times)]
        self.assertGreaterEqual(len(times), 4)
        self.assertTrue(all(15 <= g <= 122 for g in gaps), gaps)
        self.assertGreater(max(gaps) - min(gaps), 10)  # not like clockwork
        self.assertGreater(len({c for c, _, _ in said}), 1)
        self.assertFalse(any(c.startswith("dm-") or c == "backchannel" for c, _, _ in said))
        self.assertIn("do not reply PASS", llm.calls[0][2])

    def test_not_outside_work_hours(self):
        for start in (at(2026, 12, 29, 19), at(2026, 12, 29, 0), at(2027, 1, 2, 9)):
            self.assertEqual(self.day(start, 5)[0], [])

    def test_a_failure_is_not_retried_at_every_tick(self):
        times, _, _, llm = self.day(at(2026, 12, 29, 9), 9, reply="PASS")
        self.assertEqual(times, [])
        self.assertLess(len(llm.calls), 40)

    def test_paused_or_off(self):
        w, said, _ = make(max_agent_streak=0, quiet_gap_minutes=(15, 120))
        w.set_paused(True)
        for _ in range(200):
            run(w.chatter_tick())
            w.clock[0] += 90
        self.assertEqual(said, [])


if __name__ == "__main__":
    unittest.main()
