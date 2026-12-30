"""Work talk stays out of the social channel, and nothing comes between the boss and an answer."""
import asyncio
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine.scenario import PLAYER, looks_social  # noqa: E402
from engine.teams import SOCIAL_SCENES  # noqa: E402
from test_hr import go  # noqa: E402
from test_vacancies import NAMED  # noqa: E402
from test_world import make, run  # noqa: E402

SECRET = "The hot-fire slipped because of a cracked O-ring"
LINES = json.dumps({"lines": [{"who": "nova-lena", "text": "one"}, {"who": "nova", "text": "two"}, {"who": "nova-lena", "text": "three"}]})


def world(**kw):
    w, said, llm = make(teams_enabled=True, memory_enabled=True, payroll_stat="cash", calendar_enabled=True, **kw)
    w.state.put("staff:nova", json.dumps(NAMED))
    w.state.add_memory("*", SECRET, 3)
    w.state.add_memory("nova", SECRET + "!", 3)
    w.state.add_memory("*", "Juno Park mentioned: a thirty-year-old sourdough starter", 1)
    return w, said, llm


class SocialChannelTests(unittest.TestCase):
    def test_which_channels_are_social(self):
        w, _, _ = make()
        self.assertEqual([c.id for c in w.s.channels if c.social], ["watercooler"])
        self.assertTrue(looks_social("kitchen", "Off-topic talk"))
        self.assertFalse(looks_social("comms", "Social media and press"))

    def test_unprompted_talk_gets_no_work_facts(self):
        w, _, llm = world()
        wc, nova = w.s.channel("watercooler"), w.s.agent("nova")
        for mode in ("chatter", "react", "group"):
            llm.calls.clear()
            run(w.speak(nova, wc, mode))
            prompt = llm.calls[0][1] + llm.calls[0][2]
            self.assertNotIn("O-ring", prompt, mode)
            self.assertNotIn("COMPANY STATE", prompt, mode)
            self.assertNotIn("BUDGET", prompt, mode)
            self.assertIn("NO WORK TALK", prompt, mode)
            self.assertIn("sourdough", prompt, mode)
        self.assertIn("O-ring", w.system_prompt(nova, w.s.channel("engineering"), "chatter"))

    def test_replies_to_the_boss_stay_on_what_was_said(self):
        w, _, llm = world()
        run(w.speak(w.s.agent("nova"), w.s.channel("watercooler"), "reply"))
        self.assertIn("SOCIAL CHANNEL", llm.calls[0][2])
        self.assertIn("O-ring", llm.calls[0][1])  # the boss may ask about anything

    def test_team_scenes_there_are_only_banter(self):
        w, _, llm = world(reply=LINES)
        for _ in range(8):
            llm.calls.clear()
            go(w, w.teams.huddle(w.s.agent("nova"), w.s.channel("watercooler")))
            p = llm.calls[0][2]
            self.assertTrue(any(s in p for s in SOCIAL_SCENES))
            self.assertNotIn("O-ring", p)
            self.assertNotIn("Company state", p)
            self.assertIn("NO WORK TALK", p)

    def test_pings_and_storylines_use_work_channels_and_arcs_the_social_one(self):
        w, said, _ = make(ping_chance=1.0, ping_gap_minutes=0)
        for _ in range(25):
            w.state.put("ping_open", "0")
            run(w._reach_out("work"))
        self.assertEqual(len(said), 25)
        self.assertNotIn("watercooler", {c for c, _, _ in said})
        stage = {"text": "x", "reporter": "vera"}
        self.assertEqual(w.sanitize_story({"title": "t", "channel": "watercooler", "stages": [stage, stage]})["channel"], "boardroom")
        self.assertEqual({w.social._arc_channel(w.s.agent("teo")).id for _ in range(20)}, {"watercooler"})
        self.assertNotIn("watercooler", {w.cal._channel_for(w.s.agent("teo"), "watercooler").id for _ in range(20)})

    def test_the_person_you_reacted_to_answers(self):
        w, said, _ = make()
        w.state.add_message("watercooler", "juno", "Juno Park", "Junior Engineer", "it's alive and bubbly", True, ts=w.now())
        run(w.on_boss_message("watercooler", "Wow, that's old"))
        self.assertEqual(said[0][1], "juno")


class BossFirstTests(unittest.TestCase):
    def boss(self, w, ch):
        w.state.add_message(ch, PLAYER, "Boss", "boss", "Wow that's old", False, ts=w.now())

    def test_background_talk_waits_until_the_boss_is_answered(self):
        w, said, llm = world(reply=LINES)
        wc = w.s.channel("watercooler")
        self.boss(w, "watercooler")
        self.assertFalse(go(w, w.teams.huddle(w.s.agent("nova"), wc)))
        self.assertNotIn("watercooler", {c.id for _, c in w.teams._huddle_options()})
        for _ in range(20):
            run(w.chatter_tick())
        self.assertNotIn("watercooler", {c for c, _, _ in said})
        w.clock[0] += 901  # nobody had anything to say: life goes on
        self.assertFalse(w.boss_waiting(wc))

    def test_a_line_being_typed_is_dropped_when_the_boss_speaks(self):
        w, said, llm = world(reply=lambda m, s, u: LINES if "exchange" in u else "Sorry.")
        w.s.settings.memory_enabled = False
        inner, typing = w.say, asyncio.Event()

        async def slow(ch, agent, text, waited=0.0, quote=None):
            if text == "two":
                typing.set()
                await asyncio.sleep(5)
            await inner(ch, agent, text, waited)
        w.say = slow

        async def f():
            scene = asyncio.create_task(w.teams.huddle(w.s.agent("nova"), w.s.channel("engineering")))
            await typing.wait()
            await asyncio.wait_for(w.on_boss_message("engineering", "wrong channel!"), 2)
            await scene
            await w.drain()
        run(f())
        texts = [t for _, _, t in said]
        self.assertEqual(texts[:2], ["one", "Sorry."])
        self.assertNotIn("two", [r["text"] for r in w.state.recent("engineering", 20)])


if __name__ == "__main__":
    unittest.main()
