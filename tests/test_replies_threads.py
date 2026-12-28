"""Discord's Reply button and threads."""
import asyncio
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import ANY, AsyncMock, MagicMock

import discord

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_discord_bot import OWNER, bot  # noqa: E402
from test_hr import go  # noqa: E402
from test_vacancies import NAMED  # noqa: E402
from test_world import make, run  # noqa: E402

T = "boardroom~555"


class WorldSideTests(unittest.TestCase):
    def test_reply_addresses_that_person_with_context(self):
        w, said, llm = make()
        go(w, w.on_boss_message("boardroom", "why?", to="marcus", quote='replying to Marcus Hale: "We are broke"'))
        self.assertEqual([a for _, a, _ in said], ["marcus"])
        self.assertIn('(replying to Marcus Hale: "We are broke") why?', llm.calls[0][2])

    def test_reply_can_bring_in_others(self):
        w, said, _ = make()
        go(w, w.on_boss_message("boardroom", "what does nova think?", to="marcus"))
        self.assertEqual([a for _, a, _ in said][:2], ["marcus", "nova"])

    def test_reply_to_a_team_member(self):
        w, said, _ = make(teams_enabled=True, staff_manager_chance=0.0)
        w.state.put("staff:nova", json.dumps(NAMED))
        go(w, w.on_boss_message("engineering", "nice!", to="nova-lena"))
        self.assertEqual([a for _, a, _ in said], ["nova-lena"])

    def test_reply_to_someone_who_left_is_answered_by_someone_else(self):
        w, said, _ = make()
        go(w, w.on_boss_message("boardroom", "hm", to="ghost"))
        self.assertEqual(len({a for _, a, _ in said}), 1)

    def test_a_thread_has_its_own_history_and_keeps_its_partner(self):
        w, said, llm = make()
        w.state.add_message("boardroom", "vera", "Vera", "COO", "MAIN CHANNEL TALK", True, ts=w.now())
        w.open_thread(T, "Money", 'Marcus Hale: "We are broke"')
        go(w, w.on_boss_message(T, "how broke?", to="marcus"))
        go(w, w.on_boss_message(T, "and next month?"))
        self.assertEqual([(c, a) for c, a, _ in said], [(T, "marcus")] * 2)
        p = llm.calls[0][2]
        self.assertIn('boardroom (in the thread "Money")', p)
        self.assertIn("We are broke", p)
        self.assertNotIn("MAIN CHANNEL TALK", p)
        self.assertNotIn(T, [c.id for c in w.s.channels])
        self.assertIsNone(w.s.channel("nope~1"))

    def test_private_threads_stay_private(self):
        w, _, llm = make(social_enabled=True, social_gap_minutes=0, social_min_messages=1)
        self.assertTrue(w.s.channel("dm-dana~9").private)
        for _ in range(10):
            w.state.add_message("dm-dana~9", "dana", "Dana", "HR", "SECRET", True, ts=w.now())
        run(w.social.digest())
        self.assertEqual(llm.calls, [])


class DiscordSideTests(unittest.TestCase):
    def setUp(self):
        self.b = bot()
        self.b.offices[0].chan_key_by_discord_id[7] = "boardroom"
        self.b.offices[0].world.on_boss_message = AsyncMock()

    def hook_msg(self, name, text):
        m = MagicMock(spec=discord.Message)
        m.webhook_id, m.content, m.author = 1, text, NS(name=name, bot=True)
        return m

    def send(self, **kw):
        msg = NS(**{**dict(author=NS(bot=False, id=OWNER), webhook_id=None, channel=NS(id=7), content="why?", id=1, type=discord.MessageType.default, reference=None), **kw})

        async def f():
            await self.b.on_message(msg)
            await asyncio.sleep(0.01)
        run(f())
        return self.b.offices[0].world.on_boss_message

    def test_reply_button(self):
        for resolved in (True, False):
            ref = self.hook_msg("Marcus Hale · Old Title", "We are broke")
            ch = NS(id=7, fetch_message=AsyncMock(return_value=ref))
            called = self.send(channel=ch, type=discord.MessageType.reply, reference=NS(message_id=3, resolved=ref if resolved else None))
            called.assert_awaited_with("boardroom", "why?", to="marcus", quote='replying to Marcus Hale: "We are broke"', ref=ANY)

    def test_system_messages_are_not_the_boss_talking(self):
        self.send(type=discord.MessageType.thread_created).assert_not_awaited()

    def test_thread_on_a_message(self):
        th = MagicMock(spec=discord.Thread)
        th.id, th.parent_id, th.name = 555, 7, "Money"
        self.b.offices[0].channels_by_id["boardroom"] = NS(fetch_message=AsyncMock(return_value=self.hook_msg("Marcus Hale · CFO", "We are broke")))
        self.send(channel=th).assert_awaited_with(T, "why?", to="marcus", quote="", ref=ANY)
        self.assertIn("We are broke", self.b.offices[0].world.state.recent(T, 1)[0]["text"])

    def test_answers_go_into_the_thread_through_the_channels_webhook(self):
        hook = NS(send=AsyncMock())
        self.b.offices[0].webhooks["boardroom"] = hook
        self.b.offices[0].channels_by_id["boardroom"] = NS(typing=AsyncMock())
        self.b.offices[0].world.wait_plan = lambda *a: (0, 0.001)
        bad = AsyncMock(side_effect=discord.Forbidden(MagicMock(status=403, reason="x"), "no"))
        self.b.get_partial_messageable = lambda i: NS(typing=bad)
        vera = self.b.offices[0].scenario.agent("vera")
        run(self.b.offices[0]._say(T, vera, "hi"))  # not being allowed to show "typing" doesn't stop the message
        self.assertEqual(hook.send.await_args.kwargs["thread"].id, 555)
        run(self.b.offices[0]._say("boardroom", vera, "hi"))
        self.assertNotIn("thread", hook.send.await_args.kwargs)
        run(self.b.offices[0]._send_file(T, vera, "a.txt", b"x"))
        self.assertEqual(hook.send.await_args.kwargs["thread"].id, 555)


if __name__ == "__main__":
    unittest.main()
