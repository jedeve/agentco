"""A new company from the office PC."""
import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock
from unittest.mock import AsyncMock

from aiohttp import CookieJar
from aiohttp.test_utils import TestClient, TestServer

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine import company_setup as cs  # noqa: E402
from engine.founding import Founder  # noqa: E402
from engine.scenario import load_companies, load_scenario  # noqa: E402
from engine.state import State  # noqa: E402
from engine.web import OfficePC  # noqa: E402
from test_discord_bot import bot as discord_bot  # noqa: E402
from test_language_setup import ANSWERS, draft  # noqa: E402
from test_matrix_bot import bot as matrix_bot  # noqa: E402
from test_world import make, run  # noqa: E402

PIRATES = ROOT / "scenarios" / "pirate_radio"


class LLM:
    def __init__(self, *replies):
        self.replies, self.prompts = list(replies), []

    async def complete(self, model, system, user, tokens):
        self.prompts.append(user)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return json.dumps(reply)


class FoundingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "scenarios").mkdir()
        w, _, _ = make()
        self.bot = NS(offices=[NS(world=w, scenario=w.s)], is_ready=lambda: True, add=AsyncMock())
        self.llm, self.tuned = LLM(draft()), []
        self.founder = Founder(self.root, self.bot, self.llm, self.tuned.append)
        self.c = TestClient(TestServer(OfficePC(self.bot, "pw", founder=self.founder).app()), cookie_jar=CookieJar(unsafe=True))
        await self.c.start_server()
        self.addAsyncCleanup(self.c.close)
        await self.c.post("/api/login", json={"password": "pw"})

    async def do(self, what, status=200, **body):
        r = await self.c.post(f"/api/setup/{what}", json=body)
        self.assertEqual(r.status, status, await r.text())
        if self.founder._task:
            await asyncio.gather(self.founder._task, return_exceptions=True)
        return await r.json(), await (await self.c.get("/api/setup")).json()

    async def test_from_questions_to_an_open_company(self):
        first, after = await self.do("begin", **ANSWERS)
        self.assertEqual((first["status"], after["status"]), ("busy", "ready"))
        self.assertEqual([p["manager"] for p in after["draft"]["people"]], ["you", "Ada Bun", "you"])
        self.assertEqual(list((self.root / "scenarios").iterdir()), [])  # nothing is saved yet
        self.llm.replies = [draft(tagline="Drama.")]
        _, after = await self.do("change", change="more drama")
        self.assertIn("more drama", self.llm.prompts[-1])
        self.assertEqual(after["draft"]["tagline"], "Drama.")
        _, after = await self.do("open")
        self.assertEqual((after["status"], after["key"], after["error"]), ("done", "crumb_co", ""))
        scenario, state = self.bot.add.await_args.args
        state.db.close()
        self.assertEqual((scenario.company, scenario.language, self.tuned), ("Crumb & Co", "Dutch", [scenario]))
        self.assertEqual(cs.added(self.root), ["crumb_co"])
        self.assertEqual([s.key for s in load_companies(self.root / "scenarios", ",".join(cs.added(self.root)))], ["crumb_co"])
        _, after = await self.do("cancel")
        self.assertEqual((after["status"], after["draft"]), ("form", None))
        self.assertIn("already have", (await self.do("begin", 400, **ANSWERS))[0]["error"])

    async def test_only_for_the_boss(self):
        await self.c.post("/api/logout", json={})
        self.assertEqual((await self.c.get("/api/setup")).status, 401)
        self.assertEqual((await self.c.post("/api/setup/begin", json=ANSWERS)).status, 401)

    async def test_wrong_answers(self):
        for bad in ({"company": " "}, {"about": ""}, {"first": "Robin Vale"}, {"people": 2}, {"people": 11}, {"people": "6"}, {"people": True}):
            await self.do("begin", 400, **{**ANSWERS, **bad})
        self.assertEqual((self.founder.status, self.llm.prompts), ("form", []))

    async def test_failures_keep_what_you_had(self):
        self.llm.replies = [RuntimeError("limit reached")]
        with self.assertLogs("agentco.founding", "WARNING"):
            _, after = await self.do("begin", **ANSWERS)
        self.assertEqual((after["status"], after["answers"]["company"]), ("form", "Crumb & Co"))
        self.assertIn("limit reached", after["error"])
        self.llm.replies = [draft(), RuntimeError("limit reached")]
        await self.do("begin", **ANSWERS)
        with self.assertLogs("agentco.founding", "WARNING"):
            _, after = await self.do("change", change="x")
        self.assertEqual((after["status"], after["draft"]["tagline"]), ("ready", "Bread."))
        self.bot.add.side_effect = RuntimeError("no server")
        with self.assertLogs("agentco.founding", "ERROR"):
            _, after = await self.do("open")
        self.bot.add.await_args.args[1].db.close()
        self.assertEqual(after["status"], "done")
        self.assertIn("saved", after["error"])
        self.assertEqual(cs.added(self.root), ["crumb_co"])

    async def test_out_of_order(self):
        for what in ("open", "change"):
            await self.do(what, 400)
        await self.do("begin", **ANSWERS)
        await self.do("begin", 400, **ANSWERS)
        self.bot.is_ready = lambda: False
        await self.do("open", 400)

    async def test_read_only_folder_is_told_before_the_wait(self):
        with mock.patch("engine.founding.os.access", return_value=False):
            self.assertIn("can't be written", (await self.do("begin", 400, **ANSWERS))[0]["error"])

    async def test_old_history_is_not_inherited(self):
        (self.root / "data").mkdir()
        (self.root / "data" / "crumb_co.db").touch()
        await self.do("begin", 400, **ANSWERS)

    async def test_off_without_a_founder(self):
        c = TestClient(TestServer(OfficePC(self.bot, "pw").app()), cookie_jar=CookieJar(unsafe=True))
        await c.start_server()
        self.addAsyncCleanup(c.close)
        await c.post("/api/login", json={"password": "pw"})
        self.assertIsNone((await (await c.get("/api/state")).json())["setup"])
        self.assertEqual((await c.get("/api/setup")).status, 404)


class AddTests(unittest.TestCase):
    def check(self, b):
        self.assertEqual([o.scenario.key for o in b.offices], ["space_company", "pirate_radio"])
        space, pirates = (o.world for o in b.offices)
        self.assertIs(space.sharing, pirates.sharing)
        self.assertEqual(space.sharing, [space, pirates])  # one daily limit
        self.assertTrue(pirates.mail.open)

    def test_matrix(self):
        b = matrix_bot()
        b.pc = NS()

        async def go():
            with mock.patch("engine.matrix_bot.Office.chatter_loop", AsyncMock()), mock.patch("engine.matrix_bot.Office.status_loop", AsyncMock()), \
                    mock.patch("engine.matrix_bot.Office.meeting_loop", AsyncMock()):
                await b.add(load_scenario(PIRATES), State())
        run(go())
        self.check(b)
        self.assertIn("bridge", b.offices[1].rooms)
        self.assertFalse(set(b.offices[0].keys_by_room) & set(b.offices[1].keys_by_room))

    def test_discord(self):
        b = discord_bot()
        b.pc, guild = NS(), NS(name="S")
        b.get_guild = lambda _: guild
        with mock.patch("engine.discord_bot.Office.open", AsyncMock()) as opened:
            run(b.add(load_scenario(PIRATES), State()))
        opened.assert_awaited_once_with(guild)
        self.check(b)


if __name__ == "__main__":
    unittest.main()
