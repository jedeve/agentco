"""Who answers the boss: the person it is meant for, before anybody else speaks for them."""
import asyncio
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_world import make, run  # noqa: E402


class WhoAnswersTests(unittest.TestCase):
    def ask(self, answer, text="What decision do you actually need?", **kw):
        def reply(model, system, user):
            if "one id and nothing else" in system:
                if isinstance(answer, Exception):
                    raise answer
                return answer
            return "PASS" if "default is to say nothing" in user else "Sure thing."
        w, said, llm = make(reply=reply, pick_who_answers=True, **kw)
        run(w.on_boss_message("engineering", text))
        return said, llm

    def test_the_person_it_is_for_answers_first(self):
        said, llm = self.ask("priya")
        self.assertEqual([s[1] for s in said], ["priya"])
        self.assertIn("What decision do you actually need?", llm.calls[0][2])

    def test_anyone_nonsense_or_a_failure_falls_back_to_the_senior_person(self):
        for answer in ("ANYONE", "I think it is priya or teo", "", RuntimeError("no answer")):
            with self.subTest(answer=answer):
                self.assertEqual(self.ask(answer)[0][0][1], "nova")

    def test_a_team_member_who_was_just_talking_can_be_the_one(self):
        from test_teams import llm as team_llm
        w, said, _ = make(reply=team_llm(), teams_enabled=True, staff_manager_chance=0.0)
        run(w.teams.ensure_team(w.s.agent("nova")))
        w.state.add_message("engineering", "nova-lena", "Lena", "engineer", "The sheet is ready.", True, ts=w.now())
        w.s.settings.pick_who_answers = True
        w.llm.reply = lambda m, s, u: "nova-lena" if "one id and nothing else" in s else "Here it is."
        run(w.on_boss_message("engineering", "Can you send it to me?"))
        self.assertEqual([s[1] for s in said], ["nova-lena"])

    def test_no_extra_call_when_somebody_is_named(self):
        said, llm = self.ask("priya", "@teo how is the engine?")
        self.assertEqual((said[0][1], len(llm.calls)), ("teo", 1))

    def test_named_people_answer_in_the_order_you_name_them(self):
        w, _, _ = make()
        ch = w.s.channel("engineering")
        for text, first in (("Priya, did Nova agree?", "priya"), ("Nova, did Priya agree?", "nova"), ("What Nova said, @priya?", "priya")):
            self.assertEqual(w.pick_responders(ch, text)[0].id, first, text)

    def test_the_others_wait_for_a_first_person_who_is_late(self):
        w, said, _ = make()
        w.attention_delay = lambda *a: 28.0

        async def go():
            await w.on_boss_message("engineering", "Priya and Nova, are we ready?")
            self.assertEqual(said, [])
            while len(said) < 2:
                await asyncio.sleep(0)
        run(asyncio.wait_for(go(), 5))
        self.assertEqual([s[1] for s in said[:2]], ["priya", "nova"])


if __name__ == "__main__":
    unittest.main()
