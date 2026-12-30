"""Deleting a company from the office PC."""
import asyncio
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
from engine.matrix_api import MatrixError  # noqa: E402
from engine.scenario import load_scenario  # noqa: E402
from engine.state import State  # noqa: E402
from engine.web import OfficePC  # noqa: E402
from test_discord_bot import bot as discord_bot, forbidden  # noqa: E402
from test_matrix_bot import BOSS, bot as matrix_bot  # noqa: E402
from test_world import make, run  # noqa: E402

KEYS = ("space_company", "pirate_radio")


class FilesTests(unittest.IsolatedAsyncioTestCase):
    """The page's side of it: who may, what has to be typed, and what is gone afterwards."""

    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "data").mkdir()
        offices = []
        for key in KEYS:
            (self.root / "scenarios" / key).mkdir(parents=True)
            text = (ROOT / "scenarios" / key / "scenario.yaml").read_text(encoding="utf-8")
            (self.root / "scenarios" / key / "scenario.yaml").write_text(text, encoding="utf-8")
            w, _, _ = make(key)
            w.state = State(str(self.root / "data" / f"{key}.db"))
            self.addCleanup(w.state.db.close)
            offices.append(NS(world=w, scenario=w.s))
        self.names = [o.scenario.company for o in offices]

        async def remove(office):
            self.bot.offices.remove(office)
            await asyncio.sleep(0)
            return "left"
        self.bot = NS(offices=offices, is_ready=lambda: True, remove=AsyncMock(side_effect=remove))
        self.pc = OfficePC(self.bot, "pw", founder=Founder(self.root, self.bot, None))
        self.c = await self.client(self.pc)
        await self.c.post("/api/login", json={"password": "pw"})

    async def client(self, pc):
        c = TestClient(TestServer(pc.app()), cookie_jar=CookieJar(unsafe=True))
        await c.start_server()
        self.addAsyncCleanup(c.close)
        return c

    async def delete(self, key, name):
        r = await self.c.post("/api/company/delete" + (f"?c={key}" if key else ""), json={"name": name})
        return r.status, await r.json() if r.content_type == "application/json" else {}

    def files(self):
        return sorted(p.name for d in ("data", "scenarios") for p in (self.root / d).iterdir())

    async def test_everything_of_it_goes_and_the_other_stays(self):
        cs.remember_added(self.root, "pirate_radio")
        self.assertEqual(await self.delete("pirate_radio", f" {self.names[1]} "), (200, {"ok": True, "left": "left"}))
        self.assertEqual(self.files(), ["companies.txt", "deleted.txt", "space_company", "space_company.db"])
        self.assertEqual(cs.added(self.root), [])
        self.assertEqual([c["key"] for c in (await (await self.c.get("/api/state")).json())["companies"]], ["space_company"])
        self.assertEqual((await self.c.get("/api/state?c=pirate_radio")).status, 404)

    async def test_the_name_has_to_be_right(self):
        before = self.files()
        for name in ("", self.names[0], self.names[1].lower(), None):
            status, answer = await self.delete("pirate_radio", name)
            self.assertEqual(status, 400)
            self.assertIn(self.names[1], answer["error"])
        self.assertEqual((await self.delete(None, self.names[0]))[0], 400)  # it never falls back on the first one
        self.assertEqual((await self.delete("nope", self.names[0]))[0], 400)
        self.bot.remove.assert_not_awaited()
        self.assertEqual(self.files(), before)

    async def test_only_for_the_boss(self):
        await self.c.post("/api/logout", json={})
        self.assertEqual((await self.delete("pirate_radio", self.names[1]))[0], 401)
        self.bot.remove.assert_not_awaited()

    async def test_the_last_one_stays_also_with_two_requests_at_once(self):
        results = await asyncio.gather(self.delete(KEYS[0], self.names[0]), self.delete(KEYS[1], self.names[1]))
        self.assertEqual(sorted(status for status, _ in results), [200, 400])
        self.assertIn("only company", next(a for s, a in results if s == 400)["error"])
        self.assertEqual(len(self.bot.offices), 1)

    async def test_not_before_the_chat_is_there_or_without_write_access(self):
        self.bot.is_ready = lambda: False
        self.assertEqual((await self.delete("pirate_radio", self.names[1]))[0], 400)
        self.bot.is_ready = lambda: True
        with mock.patch("engine.founding.os.access", return_value=False):
            self.assertIn("written", (await self.delete("pirate_radio", self.names[1]))[1]["error"])
        self.bot.remove.assert_not_awaited()

    async def test_you_stay_logged_in_after_deleting_the_first_one(self):
        self.assertEqual((await self.delete("space_company", self.names[0]))[0], 200)
        self.assertEqual(OfficePC(self.bot, "pw")._key, self.pc._key)  # what a restart makes of it

    async def test_a_company_in_env_is_skipped_until_it_exists_again(self):
        names = " space_company , pirate_radio"
        self.assertEqual(cs.without_deleted(self.root, names), list(KEYS))
        await self.delete("space_company", self.names[0])
        self.assertEqual(cs.without_deleted(self.root, names), ["pirate_radio"])
        self.assertEqual(cs.without_deleted(self.root, "typo"), ["typo"])  # still an error at the start
        cs.save(self.root / "scenarios", "space_company", {})
        self.assertEqual(cs.without_deleted(self.root, names), list(KEYS))


class ChatTests(unittest.TestCase):
    def check(self, b, gone):
        self.assertEqual([o.scenario.key for o in b.offices], ["space_company"])
        self.assertEqual(b.offices[0].world.sharing, [b.offices[0].world])
        self.assertTrue(gone.gone and gone.world.stopped)

    def test_matrix(self):
        b = matrix_bot(keys=KEYS)
        space, pirates = b.offices
        mx, others = b.mx, {r: set(m) for r, m in b.mx.members.items() if r in {*space.rooms.values(), space.space}}
        closed = pirates.rooms.pop("bridge")  # closed earlier: only the space still knows it

        async def go():
            busy = pirates.world.schedule(asyncio.sleep(60))
            left = await b.remove(pirates)
            late = pirates.world.schedule(asyncio.sleep(60))
            await asyncio.gather(late, return_exceptions=True)
            await pirates._ensure_rooms()  # something that was still on its way must not open it again
            return left, busy.cancelled(), late.cancelled()
        self.assertEqual(run(go()), ("", True, True))
        self.check(b, pirates)
        for room in (closed, pirates.space, *pirates.rooms.values()):
            self.assertEqual(mx.members[room], set())
        self.assertFalse([a for a in mx.aliases if a.startswith("#ac_pirate_radio")])
        self.assertEqual({r: mx.members[r] for r in others}, others)
        self.assertIn(BOSS, mx.members[space.space])

        async def again():
            with mock.patch("engine.matrix_bot.Office.chatter_loop", AsyncMock()), mock.patch("engine.matrix_bot.Office.status_loop", AsyncMock()), \
                    mock.patch("engine.matrix_bot.Office.meeting_loop", AsyncMock()):
                await b.add(load_scenario(ROOT / "scenarios" / "pirate_radio"), State())
        run(again())
        self.assertNotEqual(b.offices[1].rooms["bridge"], closed)

    def test_matrix_says_what_is_left(self):
        b = matrix_bot(keys=KEYS)
        real, stuck = b.mx.request, b.offices[1].rooms["bridge"]

        async def request(method, path, *args, **kw):
            if path.endswith("/leave") and stuck.strip("!").split(":")[0] == path.split("/rooms/")[1].split("%3A")[0].removeprefix("%21"):
                raise MatrixError(500, {"errcode": "M_UNKNOWN"})
            return await real(method, path, *args, **kw)
        b.mx.request = request
        with self.assertLogs("agentco.matrix", "WARNING"):
            left = run(b.remove(b.offices[1]))
        self.assertIn("Not all", left)

    def discord(self, *extra, fail=False):
        b = discord_bot(keys=KEYS)
        pirates = b.offices[1]
        made = [NS(id=i, name=ch.id, delete=AsyncMock(side_effect=forbidden() if fail else None)) for i, ch in enumerate(pirates.scenario.channels)]
        category = NS(name=pirates.scenario.company, channels=[*made, *extra], delete=AsyncMock())
        other = NS(name=b.offices[0].scenario.company, channels=[], delete=AsyncMock())
        b.get_guild = lambda _: NS(categories=[other, category])
        left = run(b.remove(pirates))
        self.check(b, pirates)
        other.delete.assert_not_awaited()
        for d in made:
            d.delete.assert_awaited_once()
        return left, category

    def test_discord(self):
        left, category = self.discord()
        self.assertEqual(left, "")
        category.delete.assert_awaited_once()

    def test_discord_keeps_what_is_yours(self):
        mine = NS(id=999, name="my-notes", delete=AsyncMock())
        left, category = self.discord(mine)
        self.assertIn("still in Discord", left)
        mine.delete.assert_not_awaited()
        category.delete.assert_not_awaited()

    def test_discord_without_permission(self):
        with self.assertLogs("agentco.discord", "WARNING"):
            left, category = self.discord(fail=True)
        self.assertIn("still in Discord", left)
        category.delete.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
