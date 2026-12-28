"""One bot that runs several companies."""
import asyncio
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import ANY, AsyncMock, MagicMock

import discord

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine.scenario import ScenarioError, load_companies  # noqa: E402
from test_discord_bot import OWNER, bot, call, interaction  # noqa: E402
from test_world import run  # noqa: E402

KEYS = ("space_company", "pirate_radio")


def two():
    b = bot(keys=KEYS)
    space, pirates = b.offices
    space.chan_key_by_discord_id[7], pirates.chan_key_by_discord_id[8] = "boardroom", "bridge"
    space.channels_by_id["boardroom"], pirates.channels_by_id["bridge"] = NS(category_id=70), NS(category_id=80)
    return b, space, pirates


def at(channel_id, user=OWNER, **channel):
    i = interaction(user)
    i.channel_id, i.channel = channel_id, NS(**channel)
    return i


def answer(i):
    return i.response.send_message.await_args.args[0]


class RoutingTests(unittest.TestCase):
    def test_messages_go_to_the_company_of_the_channel(self):
        b, space, pirates = two()
        space.world.on_boss_message, pirates.world.on_boss_message = AsyncMock(), AsyncMock()

        async def f():
            for cid in (8, 999):
                await b.on_message(NS(author=NS(bot=False, id=OWNER), webhook_id=None, channel=NS(id=cid), content="ahoy", id=1, type=discord.MessageType.default))
            await asyncio.sleep(0.01)
        run(f())
        space.world.on_boss_message.assert_not_awaited()
        pirates.world.on_boss_message.assert_awaited_once_with("bridge", "ahoy", to=None, quote="", ref=ANY)

    def test_commands_follow_the_channel_thread_or_category(self):
        b, _, _ = two()
        for i, name in ((at(7), "Stellar"), (at(8), "Salt"), (at(555, parent_id=8), "Salt"), (at(556, category_id=80), "Salt"), (at(557, category_id=70), "Stellar")):
            call(b, "status", i)
            self.assertIn(name, answer(i))

    def test_elsewhere_you_are_asked_which_company(self):
        b, _, _ = two()
        for command, kw in (("status", {}), ("hr", {}), ("pause", {})):
            i = at(999)
            call(b, command, i, **kw)
            self.assertIn("Which company?", answer(i))

    def test_one_company_answers_anywhere(self):
        i = at(999)
        call(bot(), "status", i)
        self.assertIn("Stellar", answer(i))

    def test_every_command_uses_the_right_company(self):
        b, space, pirates = two()
        call(b, "remember", at(8), text="The parrot is on the payroll")
        self.assertEqual([len(o.world.state.memories("*", 5)) for o in (space, pirates)], [0, 1])
        choices = run(b.tree.get_command("memory")._params["agent"].autocomplete(at(8), ""))
        self.assertEqual({c.value for c in choices}, {a.id for a in pirates.scenario.agents})
        self.assertEqual(run(b.tree.get_command("memory")._params["agent"].autocomplete(at(999), "")), [])

    def test_pause_here_or_everywhere(self):
        b, space, pirates = two()
        call(b, "pause", at(8))
        self.assertEqual((space.world.paused, pirates.world.paused), (False, True))
        call(b, "resume", at(999), everywhere=True)
        self.assertEqual((space.world.paused, pirates.world.paused), (False, False))
        i = at(8, user=99)
        call(b, "pause", i, everywhere=True)
        self.assertIn("Only the boss", answer(i))
        self.assertFalse(space.world.paused or pirates.world.paused)

    def test_one_company_that_cannot_open_does_not_stop_the_other(self):
        b, space, pirates = two()
        b.get_guild = lambda _: NS(name="Server")
        space.open, pirates.open = AsyncMock(side_effect=discord.Forbidden(MagicMock(status=403, reason="x"), "no")), AsyncMock()
        with self.assertLogs("agentco.discord", "ERROR"):
            run(b.on_ready())
        pirates.open.assert_awaited_once()

    def test_each_company_gets_its_own_category_and_webhooks(self):
        b = bot(keys=KEYS)
        b._connection.user = NS(id=1)
        made = []

        async def category(name):
            return NS(name=name, id=len(made) + 1, text_channels=[])

        async def channel(name, category, **kw):
            d = NS(id=1000 + len(made), name=name, category_id=category.id, webhooks=AsyncMock(return_value=[]), create_webhook=AsyncMock(return_value=NS(send=AsyncMock())))
            made.append((category.name, name))
            return d
        guild = NS(name="S", categories=[], create_category=category, create_text_channel=channel, default_role=1, me=2, fetch_member=AsyncMock(return_value=3))

        async def f():
            for o in b.offices:
                await o._ensure_channels(guild)
        run(f())
        self.assertEqual({c for c, _ in made}, {o.scenario.company for o in b.offices})
        for o in b.offices:
            self.assertEqual(set(o.webhooks), {c.id for c in o.scenario.channels})
        self.assertFalse(set(b.offices[0].chan_key_by_discord_id) & set(b.offices[1].chan_key_by_discord_id))


class BudgetTests(unittest.TestCase):
    def test_the_daily_limit_is_shared(self):
        b, space, pirates = two()
        for o in (space, pirates):
            o.scenario.settings.daily_message_cap = 4
        for o, n in ((space, 3), (pirates, 1)):
            self.assertFalse(pirates.world.cap_reached())
            for _ in range(n):
                o.world.state.add_message("x", "a", "A", "r", "hi", True, ts=o.world.now())
        self.assertTrue(space.world.cap_reached() and pirates.world.cap_reached())

    def test_model_calls_are_shared_too(self):
        b, space, pirates = two()
        for o in (space, pirates):
            o.scenario.settings.daily_call_cap = 2
            run(o.world.complete("m", "s", "u", 1))
        self.assertTrue(space.world.cap_reached() and pirates.world.cap_reached())


class LoadTests(unittest.TestCase):
    def test_list(self):
        got = load_companies(ROOT / "scenarios", " space_company, pirate_radio ,space_company,")
        self.assertEqual([s.key for s in got], list(KEYS))
        for bad in ("", " , ", "space_company,nope"):
            with self.assertRaises(ScenarioError):
                load_companies(ROOT / "scenarios", bad)

    def test_same_company_name_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            for k in ("a", "b"):
                (Path(tmp) / k).mkdir()
                (Path(tmp) / k / "scenario.yaml").write_text((ROOT / "scenarios/pirate_radio/scenario.yaml").read_text())
            with self.assertRaisesRegex(ScenarioError, "same company name"):
                load_companies(Path(tmp), "a,b")

    def test_reset_refuses_more_than_one(self):
        # --check keeps it from starting; the refusal comes before anything is removed
        r = subprocess.run([sys.executable, str(ROOT / "main.py"), "--scenario", "nope,nope2", "--reset", "--check"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        src = (ROOT / "main.py").read_text()
        self.assertLess(src.index("wipes one company at a time"), src.index("db.unlink()"))


if __name__ == "__main__":
    unittest.main()
