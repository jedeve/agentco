import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_world import make, run  # noqa: E402

PEOPLE = {"people": [
    {"name": "Lena Brandt", "role": "Test Technician", "personality": "Dry, careful, drinks too much tea.", "voice": "terse"},
    {"name": "Ravi Okafor", "role": "Avionics Engineer", "personality": "Chatty and optimistic.", "voice": "friendly"},
    {"name": "Nova Quinn", "role": "Machinist", "personality": "x", "voice": ""},  # first name clashes with Dr. Nova Reyes
    {"name": "Teo Ruiz", "role": "Intern", "personality": "x", "voice": ""},  # clashes with Teo Lindqvist
    {"name": "Lena Duplicate", "role": "Intern", "personality": "x", "voice": ""},  # clashes with Lena
]}


def llm(huddle=None):
    def reply(model, system, user):
        if "Invent" in user:
            return json.dumps(PEOPLE)
        if "PEOPLE IN THIS EXCHANGE" in user:
            return json.dumps(huddle if huddle is not None else {"lines": [
                {"who": "nova", "text": "Lena, where are we on the test stand?"},
                {"who": "nova-lena", "text": "Valve is sticking again, I've got a fix."},
                {"who": "ghost", "text": "I am not real"},
                {"who": "nova-ravi", "text": "@Boss hi"},
            ]})
        return "Sure thing."
    return reply


class TeamTests(unittest.TestCase):
    def test_yaml_gives_managers_a_team(self):
        w, _, _ = make(teams_enabled=True)
        self.assertEqual(w.s.agent("nova").team_size, 14)
        self.assertEqual(w.s.agent("juno").team_size, 0)

    def test_team_is_invented_once_and_names_are_checked(self):
        w, _, l = make(reply=llm(), teams_enabled=True)
        run(w.teams.ensure_team(w.s.agent("nova")))
        names = [p.name for p in w.teams.staff_of("nova")]
        self.assertEqual(names, ["Lena Brandt", "Ravi Okafor"])  # clashing first names were dropped
        calls = len(l.calls)
        run(w.teams.ensure_team(w.s.agent("nova")))
        self.assertEqual(len(l.calls), calls)  # already exists
        self.assertEqual(w.teams.unnamed(w.s.agent("nova")), 12)
        self.assertNotIn(w.teams.staff_of("nova")[0], w.s.agents)  # staff stay out of HR and the rest of the engine

    def test_team_members_stay_out_of_the_boardroom(self):
        w, said, _ = make(reply=llm(), teams_enabled=True)
        run(w.teams.ensure_team(w.s.agent("nova")))
        self.assertTrue(w.s.channel("boardroom").managers_only)
        self.assertEqual(w.teams.in_channel(w.s.channel("boardroom")), [])
        self.assertTrue(w.teams.in_channel(w.s.channel("engineering")))
        self.assertNotIn("boardroom", w.teams.staff_of("nova")[0].channels)
        self.assertNotIn("boardroom", [ch.id for _, ch in w.teams._huddle_options()])

    def test_team_persists_across_restarts(self):
        w, _, _ = make(reply=llm(), teams_enabled=True)
        run(w.teams.ensure_team(w.s.agent("nova")))
        w2, _, _ = make(teams_enabled=True)
        w2.state = w.state
        w2.teams.state = w.state
        self.assertEqual(len(w2.teams.staff_of("nova")), 2)

    def test_huddle_posts_only_valid_lines_and_cleans_them(self):
        w, said, _ = make(reply=llm(), teams_enabled=True)
        run(w.teams.ensure_team(w.s.agent("nova")))
        ch = w.s.channel("engineering")
        self.assertTrue(run(w.teams.huddle(w.s.agent("nova"), ch)))
        who = [s[1] for s in said]
        self.assertTrue(set(who) <= {"nova", "nova-lena", "nova-ravi"})
        self.assertIn("nova-lena", who)
        self.assertNotIn("ghost", who)
        self.assertTrue(all("@Boss" not in s[2] for s in said))  # staff never ping the boss
        self.assertEqual(w.state.recent("engineering", 10)[0]["author_id"], "nova")  # also in the chat history

    def test_huddle_needs_a_team_member_and_respects_the_cap(self):
        w, said, _ = make(reply=llm({"lines": [{"who": "nova", "text": "talking to myself"}]}), teams_enabled=True)
        run(w.teams.ensure_team(w.s.agent("nova")))
        self.assertFalse(run(w.teams.huddle(w.s.agent("nova"), w.s.channel("engineering"))))
        self.assertEqual(said, [])
        w, said, _ = make(reply=llm(), teams_enabled=True, team_max_lines=2)
        run(w.teams.ensure_team(w.s.agent("nova")))
        run(w.teams.huddle(w.s.agent("nova"), w.s.channel("engineering")))
        self.assertLessEqual(len(said), 2)

    def test_huddle_stops_when_the_boss_speaks(self):
        w, said, _ = make(reply=llm(), teams_enabled=True)
        run(w.teams.ensure_team(w.s.agent("nova")))
        orig = w.say

        async def say_then_boss(ch, agent, text, waited=0.0):
            await orig(ch, agent, text, waited)
            w.clock[0] += 5
            w.state.add_message(ch, "player", "Boss", "boss", "hello?", False, ts=w.now())

        w.say = say_then_boss
        run(w.teams.huddle(w.s.agent("nova"), w.s.channel("engineering")))
        self.assertEqual(len(said), 1)

    def test_step_builds_missing_team_first_then_huddles_with_a_gap(self):
        w, said, _ = make(reply=llm(), teams_enabled=True, team_chance=1.0)
        for _ in range(4):  # one team per tick; the other managers get nothing usable from this fake model
            run(w.teams.step())
        self.assertEqual(said, [])  # still setting teams up
        w.state.put("staffwait:priya", "0")
        self.assertTrue(w.teams.staff_of("nova"))
        w.state.put("staff:priya", "[]")
        w.state.put("staff:marcus", "[]")
        w.state.put("staff:bishop", "[]")
        self.assertTrue(run(w.teams.step()))
        self.assertTrue(said)
        n = len(said)
        run(w.teams.step())  # inside the gap
        self.assertEqual(len(said), n)

    def test_boss_can_talk_to_a_team_member_and_manager_may_step_in(self):
        w, said, _ = make(reply=llm(), teams_enabled=True, staff_manager_chance=1.0)
        run(w.teams.ensure_team(w.s.agent("nova")))
        run(w.on_boss_message("engineering", "hey Lena, how's the valve?"))
        self.assertEqual(said[0][1], "nova-lena")
        self.assertEqual(said[1][1], "nova")
        said.clear()
        run(w.on_boss_message("engineering", "@nova status?"))  # a supervisor named: normal flow
        self.assertEqual([s[1] for s in said][:1], ["nova"])

    def test_staff_cannot_be_reached_in_private_channels_or_outside_their_managers_channels(self):
        w, _, _ = make(reply=llm(), teams_enabled=True)
        run(w.teams.ensure_team(w.s.agent("nova")))
        self.assertEqual(w.teams.mentioned(w.s.channel("dm-nova"), "lena?"), [])
        self.assertEqual(w.teams.mentioned(w.s.channel("finance"), "lena?"), [])
        self.assertEqual(len(w.teams.mentioned(w.s.channel("engineering"), "lena?")), 1)

    def test_manager_naming_staff_triggers_a_chime_and_prompt_lists_the_team(self):
        w, _, _ = make(reply=llm(), teams_enabled=True, staff_chime_chance=1.0)
        run(w.teams.ensure_team(w.s.agent("nova")))
        p = w.system_prompt(w.s.agent("nova"))
        self.assertIn("YOUR TEAM (you manage 14 people", p)
        self.assertIn("Lena Brandt", p)
        self.assertNotIn("YOUR TEAM", w.system_prompt(w.s.agent("juno")))

        async def go():
            w.teams.after_manager_spoke(w.s.agent("nova"), w.s.channel("engineering"), "I'll ask Lena to look")
            await w.drain()

        said = []

        async def cap(ch, a, t, waited=0.0, quote=None):
            said.append(a.id)

        w.say = cap
        run(go())
        self.assertEqual(said, ["nova-lena"])

    def test_off_switch(self):
        w, said, _ = make(reply=llm(), teams_enabled=False, team_chance=1.0)
        self.assertFalse(run(w.teams.step()))
        self.assertEqual(w.teams.section(w.s.agent("nova")), "")
        self.assertEqual(said, [])

    def test_overview(self):
        w, _, _ = make(reply=llm(), teams_enabled=True)
        run(w.teams.ensure_team(w.s.agent("nova")))
        t = w.teams.overview()
        self.assertIn("team of 14", t)
        self.assertIn("Lena Brandt, Test Technician", t)
        self.assertIn("12 others", t)


if __name__ == "__main__":
    unittest.main()
