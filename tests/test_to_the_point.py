"""People don't say back what was just said."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine.world import is_echo  # noqa: E402
from test_world import make, run  # noqa: E402

BEFORE = "@Juno yes flag any cracked ones right away, and be gentle with the old rings, they've had a hard life."
ECHO = "@Teo will do, I'll be gentle and flag any cracks right away."


class ToThePointTests(unittest.TestCase):
    def test_what_counts_as_an_echo(self):
        self.assertTrue(is_echo(ECHO, BEFORE))
        for text in ("will do", "Should I flag the cracked rings right away?", "Don't flag the cracked rings right away, be gentle.",
                     "I'll flag the cracked rings right away, before 15:00.", "The lot numbers from March are missing in the storage list."):
            self.assertFalse(is_echo(text, BEFORE), text)
        self.assertFalse(is_echo("Yes, ordered the valve seals yesterday morning", "Were the valve seals ordered yesterday morning?"))

    def speak(self, mode, by_agent):
        w, said, _ = make(reply=ECHO)
        ch = next(c for c in w.s.channels if len(w.s.members(c.id)) > 1 and not c.private and not c.social)
        a, b = w.s.members(ch.id)[:2]
        w.state.add_message(ch.id, b.id if by_agent else "player", b.name, b.role, BEFORE, by_agent, ts=w.now())
        run(w.speak(a, ch, mode, depth=99))
        return said

    def test_only_a_colleague_chiming_in_is_held_back(self):
        self.assertEqual(self.speak("react", True), [])
        self.assertTrue(self.speak("reply", True))
        self.assertTrue(self.speak("react", False))


if __name__ == "__main__":
    unittest.main()
