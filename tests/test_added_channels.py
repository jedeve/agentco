"""Channels added while the company runs, and memories the boss manages."""
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine.scenario import load_scenario  # noqa: E402
from engine.state import State  # noqa: E402
from engine.world import MAX_PINNED, World  # noqa: E402
from test_discord_bot import bot, call, interaction  # noqa: E402
from test_hr import CANDIDATE, go  # noqa: E402
from test_vacancies import NAMED  # noqa: E402
from test_world import make, run  # noqa: E402


def restart(w):
    return World(load_scenario(ROOT / "scenarios/space_company"), w.state, w.llm, None, now=w.now)


def ids(w, cid):
    return {a.id for a in w.s.members(cid)}


class ChannelTests(unittest.TestCase):
    def test_create_opens_talk_and_survives_a_restart(self):
        w, said, _ = make()
        r = go(w, w.chans.make("Book Club!", "Off-topic talk about books", "Juno, teo and @bishop"))
        self.assertIn("Created #book-club (social)", r)
        self.assertEqual(ids(w, "book-club"), {"juno", "teo", "bishop"})
        self.assertGreaterEqual(len([1 for c, a, _ in said if c == "book-club" and a]), 1)
        w2 = restart(w)
        self.assertEqual(ids(w2, "book-club"), {"juno", "teo", "bishop"})
        self.assertTrue(w2.s.channel("book-club").social)

    def test_bad_requests_change_nothing(self):
        w, _, _ = make()
        n = len(w.s.channels)
        for args, want in ((("!!", "x"), "name"), (("books",), "topic"), (("books", "x", "Zed, teo"), "Zed"), (("dm-vera", "x"), "private"), (("backchannel", "x"), "private")):
            self.assertIn(want, go(w, w.chans.make(*args)))
        w.s.channels += [w.s.channels[0]] * 40
        self.assertIn("50", go(w, w.chans.make("books", "x")))
        self.assertEqual(len(w.s.channels), n + 40)
        self.assertIsNone(w.s.channel("books"))

    def test_discord_failure_is_undone(self):
        w, _, _ = make()
        w.roster_changed = AsyncMock(side_effect=RuntimeError("no"))
        with self.assertLogs("agentco.channels", "ERROR"):
            self.assertIn("did not let me", go(w, w.chans.make("books", "Books")))
        self.assertIsNone(w.s.channel("books"))
        self.assertEqual(ids(w, "books"), set())
        restart(w)

    def test_people_join_and_leave_a_yaml_channel(self):
        w, _, _ = make(teams_enabled=True)
        w.state.put("staff:nova", json.dumps(NAMED))
        w.teams.staff_of("nova")
        topic = w.s.channel("finance").topic
        r = go(w, w.chans.make("finance", "Something else", "nova", remove="vera"))
        self.assertIn("added Dr. Nova Reyes; removed Vera", r)
        self.assertEqual(w.s.channel("finance").topic, topic)
        self.assertIn("finance", w.teams.staff_of("nova")[0].channels)  # the team follows
        self.assertEqual(ids(restart(w), "finance"), {"marcus", "nova", "nova-lena"})  # she is a full employee from here on
        go(w, w.chans.make("finance", people="vera", remove="nova"))
        self.assertEqual(ids(restart(w), "finance"), {"marcus", "vera", "nova-lena"})  # and no longer follows her manager

    def test_hired_people_can_join_and_stay(self):
        w, _, _ = make()
        go(w, w.chans.make("books", "Books", "teo"))
        go(w, w.hr._join_hire({**CANDIDATE, "id": "robin", "channels": ["finance", "books"], "salary": 1}))
        go(w, w.chans.make("engineering", people="Robin"))
        w2 = restart(w)
        self.assertEqual(ids(w2, "books"), {"teo", "robin"})
        self.assertIn("robin", ids(w2, "engineering"))
        w2.chans.close("books")
        w3 = restart(w2)  # robin's file still names the closed channel
        self.assertNotIn("books", w3.s.agent("robin").channels)
        w3.story_prompt()

    def test_close(self):
        w, _, _ = make()
        go(w, w.chans.make("books", "Books"))
        self.assertIn("scenario file", w.chans.close("finance"))
        self.assertIn("Closed", w.chans.close("books"))
        self.assertIsNone(restart(w).s.channel("books"))


class AskTests(unittest.TestCase):
    def ask(self, marker, mode="reply"):
        w, said, _ = make(reply=lambda m, s, u: "Setting it up. " + marker if "The boss just spoke" in u else "Nice.")
        go(w, w.on_boss_message("boardroom", "vera, make a book channel for juno and teo"))
        return w, said

    def test_a_character_makes_it(self):
        w, said = self.ask("[[CHANNEL: books | Talking about books | social | juno, teo]]")
        self.assertEqual(ids(w, "books"), {"juno", "teo"})
        self.assertIn(("boardroom", "vera", "Setting it up."), said)
        self.assertTrue(any("Created #books" in u for _, _, u in w.llm.calls))  # vera tells you, in her own words
        self.assertFalse(any(a is None for _, a, _ in said))
        self.assertFalse(any("[[" in t for _, _, t in said))

    def test_a_character_cannot_rewrite_a_topic(self):
        w, _ = self.ask("[[CHANNEL: engineering | Memes | social | vera]]")
        self.assertIn("Rocket", w.s.channel("engineering").topic)
        self.assertFalse(w.s.channel("engineering").social)
        self.assertIn("vera", ids(w, "engineering"))

    def test_a_character_adds_people_to_a_channel_that_exists(self):
        for marker in ("finance | add | teo, juno", "finance | teo, juno", "#finance | Teo Lindqvist and @juno", "finance | Money | work | teo, juno"):
            w, _ = self.ask(f"[[CHANNEL: {marker}]]")
            self.assertLessEqual({"teo", "juno", "marcus"}, ids(w, "finance"), marker)
            self.assertTrue(any("added Teo" in u for _, _, u in w.llm.calls), marker)
        w, _ = self.ask("[[CHANNEL: finance | add | marcus]]")
        self.assertTrue(any("already in #finance" in u for _, _, u in w.llm.calls))
        w, _ = self.ask("[[CHANNEL: finance | add | Zed]]")
        self.assertTrue(any("don't know who Zed" in u for _, _, u in w.llm.calls))
        before = ids(make()[0], "finance")
        w, _ = self.ask("[[CHANNEL: finance | Everything the CTO wants to know about money]]")
        self.assertEqual(ids(w, "finance"), before)

    def test_new_people_are_let_in_at_once(self):
        w, _, _ = make()
        w.roster_changed = AsyncMock()
        go(w, w.chans.make("finance", people="teo"))
        w.roster_changed.assert_awaited_once()

    def test_a_new_channel_is_quiet_at_first(self):
        w, said, _ = make(human_latency=True)
        go(w, w.chans.make("books", "Books"))
        self.assertGreaterEqual(w.sleeps[0], 45)
        self.assertTrue(said)

    def test_only_when_answering_the_boss(self):
        w, said, llm = make(reply="Hm. [[CHANNEL: books | Books | social | all]]")
        go(w, w.speak(w.s.agent("vera"), w.s.channel("boardroom"), "chatter"))
        self.assertIsNone(w.s.channel("books"))
        self.assertEqual(said[0][2], "Hm.")
        self.assertNotIn("CHANNELS:", llm.calls[0][2])


class MemoryTests(unittest.TestCase):
    def test_pinned_memories_are_always_there(self):
        w, _, _ = make()
        self.assertIn("Vera", w.remember("The boss hates surprises", "vera"))
        w.remember("We never work on Sundays")
        for i in range(150):
            w.state.add_memory("vera", f"thing {i}", 3)
        self.assertIn("The boss hates surprises", w.memory_lines("vera"))
        self.assertIn("We never work on Sundays", w.system_prompt(w.s.agent("teo")))
        self.assertEqual(len(w.state.memories("vera", 1000)), 81)
        self.assertIn("already", w.remember("the boss hates surprises", "vera"))

    def test_pin_unpin_forget_by_number(self):
        w, _, _ = make()
        w.state.add_memory("vera", "Likes tea", 1)
        mid = w.state.memories("vera")[0]["id"]
        self.assertIn(f"#{mid}", w.memory_text("vera"))
        self.assertIn("Pinned", w.toggle_pin(mid))
        self.assertIn("📌", w.memory_text("vera"))
        self.assertIn("Unpinned", w.toggle_pin(mid))
        self.assertIn("Likes tea", w.forget(mid))
        self.assertIn("no memory", w.forget(mid))
        self.assertIn("no memory", w.toggle_pin(mid))

    def test_limits(self):
        w, _, _ = make()
        for i in range(MAX_PINNED):
            w.remember(f"fact {i}")
        self.assertIn("already", w.remember("one more"))
        self.assertEqual(len(w.state.memories("*", 1000)), MAX_PINNED)
        self.assertIn("don't know", w.remember("hello there", "zed"))

    def test_everything_shows_what_is_not_in_mind(self):
        w, _, _ = make()
        for i in range(30):
            w.state.add_memory("vera", f"thing {i:02d}", 2)
        self.assertNotIn("thing 03", w.memory_text("vera"))
        self.assertIn("thing 03", w.memory_text("vera", True))

    def test_an_old_database_is_upgraded(self):
        with tempfile.TemporaryDirectory() as t:
            path = str(Path(t) / "a.db")
            db = sqlite3.connect(path)
            db.execute("CREATE TABLE memories (id INTEGER PRIMARY KEY AUTOINCREMENT, agent_id TEXT NOT NULL, ts REAL NOT NULL, text TEXT NOT NULL, importance INTEGER NOT NULL)")
            db.execute("INSERT INTO memories(agent_id,ts,text,importance) VALUES('*',1,'old',2)")
            db.commit()
            db.close()
            for _ in range(2):
                s = State(path)
                self.assertEqual([(r["text"], r["pinned"]) for r in s.memories("*")], [("old", 0)])
                s.db.close()


class CommandTests(unittest.TestCase):
    def test_commands(self):
        b, i = bot(), interaction()
        i.response.defer = AsyncMock()
        b.offices[0].world.roster_changed = AsyncMock()

        def channel(user, **kw):
            it = interaction(user)
            it.response.defer = AsyncMock()

            async def f():
                await b.tree.get_command("channel").callback(it, **kw)
                for t in list(b.offices[0].world._tasks):
                    t.cancel()
            run(f())
            return it
        channel(99, name="books", topic="Books")
        self.assertIsNone(b.offices[0].scenario.channel("books"))
        self.assertIn("Created", channel(42, name="books", topic="Books").followup.send.await_args.args[0])
        call(b, "remember", i, text="No meetings on Friday")
        self.assertIn("Everyone", i.response.send_message.await_args.args[0])
        call(b, "closechannel", i, name="books")
        self.assertIsNone(b.offices[0].scenario.channel("books"))


if __name__ == "__main__":
    unittest.main()
