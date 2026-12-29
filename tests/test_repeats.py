"""The same subjects over and over, and everybody waiting for somebody else."""
import json
import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_world import make, run  # noqa: E402

AUDIT = "Hot-fire rerun is blocked until the seal batch audit verifies"
OTHER = "The regional airspace authority confirmed the hazard notice by fax"


def world(talk=12, ch="engineering", **kw):
    w, said, llm = make(**{"memory_enabled": True, "worn_topic_messages": 12, **kw})
    w.state.add_memory("*", AUDIT, 3, w.now())
    w.state.add_memory("*", OTHER, 2, w.now())
    for i in range(talk):
        w.state.add_message(ch, "teo", "Teo", "x", f"number {i}: the seal audit still holds up the rerun", True, ts=w.now())
    return w, said, llm


class RepeatTests(unittest.TestCase):
    def prompt(self, w, mode="chatter"):
        return w.system_prompt(w.s.agent("nova"), w.s.channel("engineering"), mode)

    def test_a_worn_subject_is_left_out_when_they_choose_the_subject(self):
        w, _, _ = world()
        self.assertNotIn(AUDIT, self.prompt(w))
        self.assertIn(OTHER, self.prompt(w))
        self.assertIn("TALKED ABOUT ENOUGH", self.prompt(w))
        self.assertIn(AUDIT, self.prompt(w, "reply"))  # you ask: they know all of it

    def test_not_worn(self):
        for w in (world(talk=5)[0], world(ch="dm-nova")[0], world(worn_topic_messages=0)[0]):
            self.assertIn(AUDIT, self.prompt(w))
            self.assertNotIn("TALKED ABOUT ENOUGH", self.prompt(w))

    def test_after_a_day_it_may_come_up_again(self):
        w, _, _ = world()
        w.clock[0] += 86400 + 60
        self.assertIn(AUDIT, self.prompt(w))

    def test_the_same_note_is_not_kept_twice(self):
        w, _, llm = world(talk=0)
        w.state.add_message("engineering", "nova", "Nova", "CTO", "hello", True, ts=w.now())
        n = len(w.state.memories("*", 99))
        for note, more in (("Hot-fire rerun blocked until seal batch audit verifies", 0), ("Hot-fire rerun blocked until seal batch audit verifies, 9 January", 1)):
            llm.reply = json.dumps([{"who": "all", "note": note, "importance": 3}])
            run(w.reflect(w.s.channel("engineering")))
            self.assertEqual(len(w.state.memories("*", 99)), n + more)
        self.assertIn("Already noted", llm.calls[-1][2])

    def test_events_leave_what_is_going_on_alone_or_finish_something(self):
        w, _, _ = world(talk=0)
        w.rng = random.Random(1)
        prompts = [w.event_prompt() for _ in range(200)]
        solved = [p for p in prompts if "is now DONE" in p]
        self.assertTrue(20 < len(solved) < 100)
        self.assertTrue(all(AUDIT in p for p in solved))
        self.assertTrue(all("nothing to do with the ongoing" in p for p in prompts if p not in solved))


if __name__ == "__main__":
    unittest.main()
