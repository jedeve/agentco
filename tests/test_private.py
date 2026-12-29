"""Colleagues message each other out of your sight: for you, and by themselves."""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine.private import TALK_SYSTEM  # noqa: E402
from test_hr import go  # noqa: E402
from test_world import make  # noqa: E402

ASK = "I'll check with @Vera. [[ASK: @Vera | Is there budget for an assistant at 95,000?]]"


def world(first=ASK, answer="Cash can take it, but we have a spending freeze.", **kw):
    def reply(model, system, user):
        if system == TALK_SYSTEM:
            return json.dumps({"lines": [{"who": "nova", "text": "Got a minute?"}, {"who": "teo", "text": "Sure."}, {"who": "juno", "text": "Hi!"}],
                               "remember": {"nova": "Teo is worried about the valves.", "teo": "Nova will back me on the valves."}})
        if "sends you a private message" in user:
            return answer
        if "WHAT CAME OF IT" in user:
            return "Vera says @Vera can take it, but there's a freeze."
        return first
    return make(reply=reply, **kw)


def chat(w, text="Can you ask Vera about the budget?", ch="dm-dana"):
    go(w, w.on_boss_message(ch, text))


class ErrandTests(unittest.TestCase):
    def test_the_colleague_is_really_asked_and_the_answer_comes_back(self):
        w, said, llm = world(memory_enabled=True)
        chat(w)
        self.assertEqual(said, [("dm-dana", "dana", "I'll check with Vera."), ("dm-dana", "dana", "Vera says Vera can take it, but there's a freeze.")])
        (asked,) = [(s, u) for _, s, u in llm.calls if "sends you a private message" in u]
        self.assertIn("You are Vera", asked[0])
        self.assertIn("95,000", asked[1])
        (report,) = [u for _, _, u in llm.calls if "WHAT CAME OF IT" in u]
        self.assertIn("spending freeze", report)
        self.assertEqual(w.private.errands(), [])
        self.assertTrue(any("messaged me in private" in m for m in w.memory_lines("vera")))
        self.assertEqual(len(w.private.log(w.s.agent("vera"), w.s.agent("dana"))), 2)

    def test_a_dm_says_who_cannot_read_it(self):
        w, _, llm = world(first="Fine.")
        chat(w, "hi")
        self.assertIn("NOT in it", llm.calls[0][2])
        self.assertIn("[[ASK:", llm.calls[0][2])

    def test_a_message_to_someone_who_is_not_there_is_sent_to_them(self):
        w, said, llm = world(first="@Vera, Boss needs the number now. Can you send it?")
        chat(w)
        self.assertEqual(said[0][2], "I'll message Vera in private.")
        self.assertTrue(any("Boss needs the number now" in u and "sends you a private message" in u for _, _, u in llm.calls))
        self.assertEqual(len(said), 2)

    def test_in_a_shared_channel_people_are_still_tagged(self):
        w, said, _ = world(first="@Vera, can you check?", followup_chance=0.0)
        chat(w, "@dana ask vera", "boardroom")
        self.assertEqual(said[0][2], "@Vera, can you check?")
        self.assertEqual(w.private.errands(), [])

    def test_someone_who_is_out_or_in_a_meeting(self):
        w, _, llm = world()
        w.state.put("absent:vera", json.dumps({"reason": "sick", "since": 0, "until": w.clock[0] + 86400}))
        chat(w)
        self.assertTrue(any("could not ask Vera" in u for _, _, u in llm.calls))

        w, _, llm = world(calendar_enabled=True)
        meeting = {"end": w.clock[0] + 1800, "title": "Budget"}
        real = w.cal.in_meeting
        w.cal.in_meeting = lambda i: meeting if i == "vera" else real(i)
        chat(w)
        self.assertTrue(any("in a meeting until" in u and "Let the boss" in u for _, _, u in llm.calls))
        self.assertEqual(len(w.private.errands()), 1)
        w.cal.in_meeting = real
        w.clock[0] += 1900

        async def tick():
            w.private.check()
        go(w, tick())
        self.assertEqual(w.private.errands(), [])

    def test_no_second_promise_and_an_old_one_is_settled(self):
        w, _, _ = world(first="On it. [[ASK: @Vera | Budget?]] [[PROMISE: 15:00 | the budget number | @Vera]]", calendar_enabled=True)
        w.cal.add_promise(w.s.agent("dana"), w.s.channel("dm-dana"), "16:00", "headroom for Carmen", w.s.agent("vera"))
        chat(w)
        self.assertEqual(w.cal.promises(), [])

    def test_no_answer_is_tried_again_and_then_admitted(self):
        w, _, llm = world(answer="")
        chat(w)
        for _ in range(2):
            self.assertEqual(len(w.private.errands()), 1)
            w.clock[0] += 700
            go(w, w.private.run(w.private.errands()[0]["id"]))
        self.assertTrue(any("got no answer" in u for _, _, u in llm.calls))
        self.assertEqual(w.private.errands(), [])


class TalkTests(unittest.TestCase):
    def test_two_people_talk_and_only_they_remember(self):
        w, said, _ = world(memory_enabled=True)
        self.assertTrue(go(w, w.private.talk(w.s.agent("nova"), w.s.agent("teo"))))
        self.assertEqual(said, [])
        self.assertEqual(len(w.private.log(w.s.agent("nova"), w.s.agent("teo"))), 2)  # juno isn't part of it
        self.assertTrue(any("worried about the valves" in m for m in w.memory_lines("nova")))
        self.assertFalse(any("valves" in m for m in w.memory_lines("*") + w.memory_lines("juno")))

    def test_gap_and_daily_limit(self):
        w, _, llm = world(memory_enabled=True, private_talks_enabled=True, private_talk_chance=1.0, max_private_talks_per_day=2)
        talks = lambda: sum(s == TALK_SYSTEM for _, s, _ in llm.calls)  # noqa: E731
        for expected, wait in ((1, 0), (1, 60), (2, 1300), (2, 1300)):
            w.clock[0] += wait
            go(w, w.private.step())
            self.assertEqual(talks(), expected)


if __name__ == "__main__":
    unittest.main()
