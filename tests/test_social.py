import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_world import make, run  # noqa: E402


def chat(w, n=10, channel="engineering"):
    for i in range(n):
        who = "nova" if i % 2 else "marcus"
        a = w.s.agent(who)
        w.state.add_message(channel, a.id, a.name, a.role, f"message {i}", True, ts=w.now())


class RelationshipTests(unittest.TestCase):
    def test_digest_moves_scores_validates_and_adds_gag(self):
        reply = json.dumps({"relations": [
            {"a": "nova", "b": "marcus", "delta": 9, "note": "she keeps overruling his budget"},  # clamped to +2
            {"a": "nova", "b": "ghost", "delta": 1, "note": "x"},  # unknown person: ignored
        ], "gag": "the coffee machine is haunted"})
        w, said, llm = make(reply=reply, social_enabled=True)
        chat(w)
        run(w.social.digest())
        self.assertEqual(w.social.score("nova", "marcus"), 2)
        self.assertEqual(len(w.social.relations()), 1)
        self.assertEqual([g["text"] for g in w.social.gags()], ["the coffee machine is haunted"])
        self.assertEqual(said, [])  # nothing is said out loud
        run(w.social.digest())  # too soon, and no new messages
        self.assertEqual(len(llm.calls), 1)

    def test_digest_needs_enough_new_public_messages_and_ignores_dms(self):
        w, _, llm = make(social_enabled=True)
        chat(w, 3)
        chat(w, 20, channel="dm-nova")
        run(w.social.digest())
        self.assertEqual(llm.calls, [])

    def test_feelings_reach_the_prompt_only_when_strong(self):
        w, _, _ = make(social_enabled=True)
        w.social.adjust("nova", "marcus", 2, "budget fights")
        self.assertNotIn("HOW YOU FEEL", w.system_prompt(w.s.agent("nova")))
        w.social.adjust("nova", "marcus", 2)
        p = w.system_prompt(w.s.agent("nova"))
        self.assertIn("friendly", p)
        self.assertIn("budget fights", p)
        self.assertNotIn("HOW YOU FEEL", w.system_prompt(w.s.agent("vera")))
        for _ in range(8):
            w.social.adjust("nova", "marcus", -2)
        self.assertEqual(w.social.score("nova", "marcus"), -10)  # capped
        self.assertIn("open feud", w.system_prompt(w.s.agent("marcus")))


class GagTests(unittest.TestCase):
    def test_add_dedupes_and_caps_and_remove(self):
        w, _, _ = make(social_enabled=True, max_gags=2)
        self.assertTrue(w.social.add_gag("the coffee machine is haunted"))
        self.assertFalse(w.social.add_gag("The coffee machine is haunted"))
        w.social.add_gag("Marcus and his rocket puns")
        w.social.add_gag("the lost stapler")
        self.assertEqual(len(w.social.gags()), 2)
        self.assertEqual(w.social.remove_gag(1) is not None, True)
        self.assertIsNone(w.social.remove_gag(9))

    def test_gag_is_rare_has_cooldown_and_skips_tiny_and_private(self):
        w, _, _ = make(social_enabled=True, gag_chance=1.0, gag_cooldown=2)
        w.social.add_gag("the coffee machine is haunted")
        ch, dm = w.s.channel("engineering"), w.s.channel("dm-nova")
        picks = [w.social.pick_gag("chatter", "SHORT: x", ch) for _ in range(6)]
        self.assertEqual([p is not None for p in picks], [True, False, False, True, False, False])
        w.social._gag_gap = 99
        self.assertIsNone(w.social.pick_gag("chatter", "TINY: x", ch))
        self.assertIsNone(w.social.pick_gag("chatter", "SHORT: x", dm))
        self.assertIsNone(w.social.pick_gag("whisper", "SHORT: x", ch))


class ArcTests(unittest.TestCase):
    ARC = json.dumps({"title": "Learning the cello", "beats": [
        {"text": "bought a second-hand cello", "delay_minutes": [120, 300]},
        {"text": "first lesson went badly", "delay_minutes": [5, 9999]},  # clamped
        {"text": "neighbours complained", "delay_minutes": [120, 300]},
    ]})

    def test_arc_runs_beats_over_time_and_enters_the_prompt(self):
        w, said, _ = make(reply=lambda m, s, u: self.ARC if "personal thread" in u else "Ha, so I bought a cello.", social_enabled=True)
        arc = run(w.social.start_arc(w.s.agent("nova")))
        self.assertEqual(arc["title"], "Learning the cello")
        self.assertEqual(len(said) >= 1, True)
        self.assertEqual(said[0][1], "nova")
        self.assertIn("bought a second-hand cello", w.system_prompt(w.s.agent("nova")))
        self.assertNotIn("cello", w.system_prompt(w.s.agent("vera")))
        stored = w.social.arcs()[0]
        self.assertEqual(stored["beat"], 1)
        self.assertEqual(stored["beats"][1]["delay_minutes"], [60.0, 2880.0])  # clamped
        self.assertEqual(run(w.social.arc_step()), False)  # next beat is not due yet
        w.clock[0] += 3 * 3600 * 24
        run(w.social.arc_step())
        self.assertEqual(w.social.arcs()[0]["beat"], 2)
        w.clock[0] += 3 * 3600 * 24
        run(w.social.arc_step())
        self.assertEqual(w.social.arcs()[0]["status"], "done")
        self.assertIsNone(w.social.active_arc("nova"))

    def test_bad_arc_is_rejected(self):
        w, said, _ = make(reply="not json", social_enabled=True)
        self.assertIsNone(run(w.social.start_arc(w.s.agent("nova"))))
        self.assertEqual(said, [])

    def test_sick_person_does_not_get_a_beat(self):
        w, said, _ = make(reply=lambda m, s, u: self.ARC if "personal thread" in u else "ok", social_enabled=True)
        run(w.social.start_arc(w.s.agent("nova")))
        n = len(said)
        w.state.put("absent:nova", json.dumps({"until": w.now() + 10**6, "reason": "sick", "days": 2}))
        w.clock[0] += 3 * 3600 * 24
        if w.absence("nova"):
            run(w.social.arc_step())
            self.assertEqual(len(said), n)


class PollTests(unittest.TestCase):
    def test_parse_options(self):
        w, _, _ = make()
        self.assertEqual(w.social.parse_options("Pizza; sushi ;pizza; Tacos"), ["Pizza", "sushi", "Tacos"])
        self.assertEqual(w.social.parse_options("a, b"), ["a", "b"])

    def test_poll_is_counted_by_code_and_ignores_bogus_votes(self):
        votes = {"votes": [
            {"who": "vera", "choice": 1, "why": "cheap"}, {"who": "nova", "choice": 2, "why": "tastier"},
            {"who": "marcus", "choice": 1, "why": "budget"}, {"who": "marcus", "choice": 2, "why": "double vote"},
            {"who": "ghost", "choice": 1, "why": "x"},
        ]}
        w, said, _ = make(reply=json.dumps(votes), social_enabled=True)
        note = run(w.social.poll("watercooler", "Lunch?", ["Pizza", "Sushi"]))
        self.assertEqual(note, "Poll done.")
        texts = [t for _, _, t in said]
        self.assertIn("Lunch?", texts[0])
        self.assertTrue(any(t.startswith("A: cheap") for t in texts))
        self.assertFalse(any("double vote" in t for t in texts))
        self.assertIn("**Pizza** wins", texts[-1])
        self.assertIn("A 2, B 1", texts[-1])

    def test_poll_rejects_bad_input(self):
        w, said, llm = make(social_enabled=True)
        self.assertIn("2 to", run(w.social.poll("watercooler", "q", ["only"])))
        self.assertIn("public", run(w.social.poll("dm-nova", "q", ["a", "b"])))
        self.assertEqual((said, llm.calls), ([], []))


class PassByDefaultTests(unittest.TestCase):
    def test_bystanders_are_told_to_pass_unless_they_have_a_reason(self):
        w, _, _ = make()
        a = w.s.agent("vera")
        self.assertIn("default is to say nothing", w.task_text(a, "react", None, None))
        self.assertIn("reply exactly PASS", w.task_text(a, "group", None, None))

    def test_a_pass_from_a_colleague_posts_nothing(self):
        w, said, _ = make(reply=lambda m, s, u: "PASS" if "default is to say nothing" in u else "On it.")
        run(w.speak(w.s.agent("vera"), w.s.channel("watercooler"), "react"))
        self.assertEqual(said, [])


if __name__ == "__main__":
    unittest.main()
