"""The Discord layer, with stand-ins for Discord itself (no connection is made)."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import ANY, AsyncMock, MagicMock

import discord

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine.discord_bot import CompanyBot, split_message  # noqa: E402
from engine.scenario import load_scenario  # noqa: E402
from engine.state import State  # noqa: E402
from test_world import FakeLLM, run  # noqa: E402

OWNER = 42


def bot(owner=OWNER, keys=("space_company",)):
    async def build():
        return CompanyBot([(load_scenario(ROOT / "scenarios" / k), State()) for k in keys], FakeLLM(), 1, owner)
    return run(build())


def interaction(user=OWNER):
    return NS(user=NS(id=user), channel_id=7, response=NS(send_message=AsyncMock()), followup=NS(send=AsyncMock()))


def call(b, command, i, **kw):
    run(b.tree.get_command(command).callback(i, **kw))


def forbidden():
    return discord.Forbidden(MagicMock(status=403, reason="Forbidden"), "Missing Permissions")


class SplitTests(unittest.TestCase):
    def test_split(self):
        self.assertEqual(split_message("hi\n\nthere"), ["hi\n\nthere"])
        self.assertEqual(split_message(""), ["(nothing)"])
        text = "\n".join(f"line {i} " + "x" * 90 for i in range(60))
        parts = split_message(text)
        self.assertGreater(len(parts), 1)
        self.assertTrue(all(len(p) <= 1900 for p in parts))
        self.assertEqual("\n".join(parts), text)
        self.assertEqual("".join(split_message("y" * 5000)), "y" * 5000)

    def test_move_somebody_to_another_supervisor(self):
        b, i = bot(), interaction()
        call(b, "move", i, person="teo", supervisor="me")
        self.assertIn("reports to you instead of Dr. Nova Reyes", i.response.send_message.await_args.args[0])

    def test_long_memory_is_sent_in_parts(self):
        b, i = bot(), interaction()
        for n in range(20):
            for who in ("nova", "*"):
                b.offices[0].world.state.add_memory(who, f"{n} " + "remember this " * 13)
        self.assertGreater(len(b.offices[0].world.memory_text("nova")), 2000)
        call(b, "memory", i, agent="nova")
        sent = i.response.send_message.await_args_list + i.followup.send.await_args_list
        self.assertGreater(len(sent), 1)
        self.assertTrue(all(len(c.args[0]) <= 2000 and c.kwargs["ephemeral"] for c in sent))


class CommandTests(unittest.TestCase):
    def test_only_the_owner_commands(self):
        b, i = bot(), interaction(user=99)
        call(b, "pause", i)
        self.assertFalse(b.offices[0].world.paused)
        self.assertIn("Only the boss", i.response.send_message.await_args.args[0])
        call(b, "pause", interaction())
        self.assertTrue(b.offices[0].world.paused)

    def test_spending_commands_explain_a_pause(self):
        b = bot()
        b.offices[0].world.set_paused(True)
        for name, kw in (("arc", {}), ("event", {}), ("storyline", {}), ("review", {"person": "teo"})):
            i = interaction()
            call(b, name, i, **kw)
            self.assertIn("paused", i.response.send_message.await_args.args[0], name)
        self.assertEqual(b.offices[0].world.llm.calls, [])

    def test_messages_from_others_are_ignored(self):
        b = bot()
        b.offices[0].chan_key_by_discord_id[7] = "boardroom"
        b.offices[0].world.on_boss_message = AsyncMock()

        def msg(uid):
            return NS(author=NS(bot=False, id=uid), webhook_id=None, channel=NS(id=7), content="hi", id=1, type=discord.MessageType.default)

        async def f():
            import asyncio
            await b.on_message(msg(99))
            await b.on_message(msg(OWNER))
            await asyncio.sleep(0.01)
        run(f())
        b.offices[0].world.on_boss_message.assert_called_once_with("boardroom", "hi", to=None, quote="", ref=ANY)


class PrivacyTests(unittest.TestCase):
    def setup_channel(self, visible):
        everyone, me, owner = MagicMock(), MagicMock(), MagicMock()
        guild = NS(default_role=everyone, me=me, fetch_member=AsyncMock(return_value=owner))
        dch = NS(overwrites_for=lambda r: discord.PermissionOverwrite(view_channel=visible), edit=AsyncMock())
        return guild, dch

    def test_a_visible_private_channel_is_closed(self):
        b = bot()
        guild, dch = self.setup_channel(None)
        run(b.offices[0]._make_private(guild, b.offices[0].scenario.channel("dm-dana"), dch))
        ow = dch.edit.await_args.kwargs["overwrites"]
        self.assertIs(ow[guild.default_role].view_channel, False)

    def test_an_already_private_channel_is_left_alone(self):
        b = bot()
        guild, dch = self.setup_channel(False)
        run(b.offices[0]._make_private(guild, b.offices[0].scenario.channel("dm-dana"), dch))
        dch.edit.assert_not_awaited()

    def test_missing_permission_is_reported_and_startup_goes_on(self):
        b = bot()
        guild, dch = self.setup_channel(None)
        dch.edit.side_effect = forbidden()
        with self.assertLogs("agentco.discord", "ERROR") as logs:
            run(b.offices[0]._make_private(guild, b.offices[0].scenario.channel("dm-dana"), dch))
        self.assertIn("EVERYONE CAN READ IT", logs.output[0])


if __name__ == "__main__":
    unittest.main()
