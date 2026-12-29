"""Regular things in a channel, and emoji reactions."""
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock

import discord

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine.reactions import emoji_in  # noqa: E402
from engine.rituals import parse_when  # noqa: E402
from test_added_channels import restart  # noqa: E402
from test_discord_bot import bot, call, forbidden, interaction  # noqa: E402
from test_feeds import PLAN, world  # noqa: E402
from test_hr import go  # noqa: E402
from test_world import at, make, run  # noqa: E402

RITUAL = {"title": "Weekend plans", "when": "weekly friday 16:00", "what": "Ask what everyone is playing", "kind": "talk"}
FRIDAY_17, MONDAY_13 = at(2027, 1, 1, 17), at(2027, 1, 4, 13)


class RitualTests(unittest.TestCase):
    def test_when(self):
        self.assertEqual(parse_when("weekly friday 16:30"), ("week", 4, 16.5))
        self.assertEqual(parse_when("every Mon"), ("week", 0, 15.0))
        self.assertEqual(parse_when("monthly mondays 9.00"), ("month", 0, 9.0))
        for bad in ("", "sometimes", "daily 10:00", "a sunny month"):
            self.assertIsNone(parse_when(bad))

    def test_a_new_channel_gets_one_and_it_runs_once_that_day(self):
        w, said, _ = world({**PLAN, "ritual": RITUAL})
        r = go(w, w.chans.make("gaming", "Games"))
        self.assertIn("Regular: every Friday at 16:00: Weekend plans.", r)
        said.clear()
        self.assertFalse(run(w.rituals.step("work")))  # Tuesday
        w.clock[0] = FRIDAY_17 - 7200
        self.assertFalse(run(w.rituals.step("work")))  # too early
        w.clock[0] = FRIDAY_17
        self.assertTrue(run(w.rituals.step("work")))
        self.assertGreaterEqual(len(said), 3)
        self.assertEqual({c for c, _, _ in said}, {"gaming"})
        self.assertEqual(len({a for _, a, _ in said}), len(said))
        self.assertFalse(run(w.rituals.step("evening")))
        w.clock[0] += 7 * 86400
        self.assertTrue(run(w.rituals.step("evening")))
        self.assertEqual(len(restart(w).rituals.of("gaming")), 1)
        w.chans.close("gaming")
        self.assertEqual(w.rituals.all(), [])

    def test_vote_of_the_month(self):
        def reply(m, s, u):
            if "prepare a vote" in s:
                return json.dumps({"question": "Which book?", "options": ["Dune", "Emma", "dune"]})
            if '"votes"' in u:
                return json.dumps({"votes": [{"who": a.id, "choice": 1, "why": "sand"} for a in w.s.agents]})
            return "Time to pick!"
        w, said, llm = make(reply=reply)
        w.rituals.add("watercooler", "monthly monday 12:00", "Book of the month", "Pick a book", True)
        w.clock[0] = MONDAY_13 + 7 * 86400
        self.assertFalse(run(w.rituals.step("work")))  # not the first Monday
        w.clock[0] = MONDAY_13
        self.assertTrue(run(w.rituals.step("work")))
        self.assertIn("**Dune** wins", said[-1][2])
        self.assertEqual(w.rituals.all()[0]["past"], ["Dune"])
        self.assertNotIn("The boss called", w.state.recent("watercooler", 50)[1]["text"])
        llm.calls.clear()
        run(w.speak(w.s.agent("teo"), w.s.channel("watercooler"), "chatter"))
        self.assertIn("Book of the month: Dune", llm.calls[0][2])
        w.clock[0] = at(2027, 2, 1, 13)
        self.assertFalse(run(w.rituals.step("work")))  # Dune was chosen before, so one option is left: no vote

    def test_a_tie_is_settled(self):
        def reply(m, s, u):
            if "prepare a vote" in s:
                return json.dumps({"question": "Which book?", "options": ["Dune", "Emma"]})
            if '"votes"' in u:
                return json.dumps({"votes": [{"who": a.id, "choice": 1 + i % 2, "why": ""} for i, a in enumerate(w.s.agents)]})
            return "Time to pick!"
        w, said, _ = make(reply=reply)
        w.rituals.add("watercooler", "monthly monday 12:00", "Book", "Pick a book", True)
        self.assertEqual(run(w.rituals.run_now(1)), "Done.")
        pick = w.rituals.all()[0]["past"][0]
        self.assertIn(pick, ("Dune", "Emma"))
        self.assertIn(f"drew lots: **{pick}**", said[-1][2])

    def test_asked_in_chat(self):
        w, said, llm = make(reply="Sure. [[RITUAL: finance | weekly monday 10:00 | Cash | Marcus gives the cash position | talk]]")
        go(w, w.on_boss_message("boardroom", "vera, let finance share the cash position every monday"))
        self.assertTrue(any('#finance, every Monday at 10:00: Cash.' in u for _, _, u in llm.calls))  # said by a person, in their own words
        self.assertFalse(any("[[" in t for _, _, t in said))

    def test_asked_together_with_a_new_channel(self):
        w, _, _ = world({**PLAN, "ritual": RITUAL}, answer="Sure. [[CHANNEL: books | Books | social | all | none]] [[RITUAL: books | monthly monday 12:00 | Pick | Pick a book | vote]]")
        go(w, w.on_boss_message("boardroom", "vera, a book channel with a monthly vote"))
        self.assertEqual([(r["title"], r["vote"]) for r in w.rituals.of("books")], [("Pick", True)])  # not also the model's own idea

    def test_refusals_and_limits(self):
        w, _, _ = make()
        add = w.rituals.add
        self.assertIn("public channels", add("backchannel", "friday", "x", "y", False))
        self.assertIn("day", add("finance", "sometimes", "x", "y", False))
        self.assertIn("weekday", add("finance", "sunday", "x", "y", False))
        self.assertIn("Say what", add("finance", "friday", "x", "", False))
        self.assertIn("at 17:00", add("finance", "friday 23:00", "late", "y", False))  # while people are around
        for t in "ab":
            add("finance", "friday", t, "y", False)
        self.assertIn("already has 3", add("finance", "friday", "c", "y", False))
        self.assertIn("Monday", add("finance", "monday", "A", "y", False))  # same name: changed
        self.assertEqual(len(w.rituals.all()), 3)
        self.assertIn("Stopped", w.rituals.remove(1))
        self.assertIn("no ritual", w.rituals.remove(1))
        self.assertIn("no ritual", run(w.rituals.run_now(1)))
        w.s.settings.rituals_enabled = False
        self.assertIn("switched off", add("finance", "friday", "z", "y", False))

    def test_added_after_the_hour_starts_next_time(self):
        w, _, _ = make()
        w.rituals.add("watercooler", "weekly tuesday 10:00", "x", "y", False)  # it is Tuesday 11:00
        self.assertFalse(run(w.rituals.step("work")))
        w.rituals.add("watercooler", "weekly tuesday 12:00", "x2", "y", False)
        w.clock[0] += 3600
        self.assertTrue(run(w.rituals.step("work")))

    def test_command(self):
        b, i = bot(), interaction()
        b.offices[0].chan_key_by_discord_id[7] = "watercooler"
        call(b, "rituals", i, what="ask for weekend plans", when="weekly friday 16:00")
        self.assertIn("every Friday at 16:00", i.response.send_message.await_args.args[0])
        call(b, "rituals", i)
        self.assertIn("ask for weekend plans", i.response.send_message.await_args.args[0])


class ReactionTests(unittest.TestCase):
    def world(self, reply, **kw):
        w, said, llm = make(reply=reply, **kw)
        inner, ids = w.say, iter(range(100, 200))

        async def say(*a, **k):
            await inner(*a, **k)
            return next(ids)
        w.say = say
        w.put_reaction = AsyncMock(return_value=True)
        return w, said, llm

    def last(self, w, ch="engineering"):
        return w.state.recent(ch, 1)[0]["text"]

    def test_only_one_real_emoji(self):
        for ok in ("👍", " 😂 ", "❤️", "👨‍🚀", "🇳🇱"):
            self.assertTrue(emoji_in(ok), ok)
        for bad in ("", "ok", ":fire:", "👍 nice", "1️⃣", "—", "👍" * 9):
            self.assertEqual(emoji_in(bad), "", bad)

    def test_a_colleague_reacts_instead_of_writing(self):
        w, said, llm = self.world("[[REACT: 🔥]]")
        ch = w.s.channel("engineering")
        w.reactions.posted(ch, 5, w.state.add_message(ch.id, "teo", "Teo Lindqvist", "Engineer", "It lit!", True, ts=w.now()), "teo")
        for who in ("nova", "juno", "nova", "teo"):  # the second time and your own message don't count
            self.assertIsNone(run(w.speak(w.s.agent(who), ch, "react")))
        self.assertEqual(said, [])
        self.assertEqual(self.last(w), "It lit! [reacted: Dr. Nova Reyes 🔥, Juno Park 🔥]")
        w.put_reaction.assert_awaited_once_with("engineering", 5, "🔥")  # the bot can add each emoji once
        self.assertIn("EMOJI REACTION", llm.calls[0][2])
        self.assertNotIn("EMOJI REACTION", llm.calls[-1][2])

    def test_a_thank_you_may_get_just_an_emoji(self):
        w, said, _ = self.world("[[REACT: ❤️]]")
        go(w, w.on_boss_message("engineering", "thanks teo", ref=7))
        self.assertEqual(said, [])
        self.assertIn("[reacted: Teo Lindqvist ❤️]", self.last(w))
        self.assertFalse(w.boss_waiting(w.s.channel("engineering")))

    def test_the_boss_is_never_left_without_an_answer(self):
        w, said, _ = self.world("[[REACT: nonsense]]")
        go(w, w.on_boss_message("engineering", "thanks teo", ref=7))
        self.assertEqual(said[0][2], "👍")
        w, said, _ = self.world("[[REACT: 👍]]")
        w.put_reaction = AsyncMock(return_value=False)
        go(w, w.on_boss_message("engineering", "thanks teo", ref=7))
        self.assertEqual(said[0][2], "👍")

    def test_not_offered_without_a_known_message_or_when_off(self):
        w, _, llm = self.world("ok")
        go(w, w.on_boss_message("engineering", "thanks teo"))
        w.s.settings.reactions_enabled = False
        go(w, w.on_boss_message("engineering", "thanks teo", ref=8))
        self.assertFalse(any("EMOJI REACTION" in u for _, _, u in llm.calls))

    def test_the_boss_reacts(self):
        w, _, _ = self.world("Done! [reacted: Teo 😂]")
        run(w.speak(w.s.agent("teo"), w.s.channel("engineering"), "report", subject="x"))
        self.assertEqual(self.last(w), "Done!")  # copying the notation does nothing
        self.assertTrue(w.reactions.from_boss(100, "🎉"))
        w.reactions.from_boss(100, "🎉")
        self.assertEqual(self.last(w), "Done! [reacted: Boss 🎉]")
        self.assertFalse(w.reactions.from_boss(999, "🎉"))


class DiscordReactionTests(unittest.TestCase):
    def test_reacting_and_missing_permission(self):
        o = bot().offices[0]
        msg = NS(add_reaction=AsyncMock())
        o.channels_by_id["finance"] = NS(get_partial_message=lambda i: msg)
        self.assertTrue(run(o._react("finance", 5, "👍")))
        msg.add_reaction = AsyncMock(side_effect=forbidden())
        with self.assertLogs("agentco.discord", "WARNING") as log:
            self.assertFalse(run(o._react("finance", 5, "👍")))
            self.assertFalse(run(o._react("finance", 5, "👍")))
        self.assertEqual(len(log.output), 1)
        msg.add_reaction = AsyncMock(side_effect=discord.HTTPException(MagicMock(status=400, reason="x"), "Unknown Emoji"))
        self.assertFalse(run(o._react("finance", 5, "👍")))

    def test_only_your_own_reactions_count(self):
        b = bot()
        seen = b.offices[0].world.reactions.from_boss = MagicMock(return_value=True)
        for user in (42, 99):
            run(b.on_raw_reaction_add(NS(user_id=user, message_id=5, emoji=discord.PartialEmoji(name="👍"))))
        seen.assert_called_once_with(5, "👍")


if __name__ == "__main__":
    unittest.main()
