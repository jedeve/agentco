"""The office PC's web server, over real HTTP on this machine."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

from aiohttp import CookieJar
from aiohttp.test_utils import TestClient, TestServer

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine import web as web_module  # noqa: E402
from engine.web import OfficePC  # noqa: E402
from test_world import make  # noqa: E402

PASSWORD = "correct horse é"


def bot(*worlds, ready=True):
    return NS(offices=[NS(world=w, scenario=w.s) for w in worlds], is_ready=lambda: ready)


class WebTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.w, self.said, self.llm = make(calendar_enabled=True)
        self.other, _, _ = make("pirate_radio")
        self.pc = OfficePC(bot(self.w, self.other), PASSWORD)
        self.c = await self.client(self.pc)

    async def client(self, pc):
        c = TestClient(TestServer(pc.app()), cookie_jar=CookieJar(unsafe=True))
        await c.start_server()
        self.addAsyncCleanup(c.close)
        return c

    async def login(self, password=PASSWORD):
        return await self.c.post("/api/login", json={"password": password})

    async def test_nothing_without_logging_in(self):
        mid = self.w.mail.deliver(self.w.s.agent("vera"), "Secret", "x", file_name="a.docx", file_data=b"PK")
        for path in ("/api/state", f"/api/mail/{mid}/file"):
            self.assertEqual((await self.c.get(path)).status, 401)
        for path in ("/api/mail", f"/api/mail/{mid}/delete", "/api/pause"):
            self.assertEqual((await self.c.post(path, json={})).status, 401)
        page = await self.c.get("/")
        self.assertEqual(page.status, 200)
        self.assertNotIn("Stellar", await page.text())
        self.assertIn("default-src 'self'", page.headers["Content-Security-Policy"])

    async def test_chat_window_only_with_an_element_address(self):
        await self.login()
        self.assertEqual((await (await self.c.get("/api/state")).json())["chat"], "")
        self.assertNotIn("frame-src", (await self.c.get("/")).headers["Content-Security-Policy"])
        c = await self.client(OfficePC(self.pc.bot, PASSWORD, chat="https://atlas.example.ts.net:8443"))
        self.assertTrue((await c.get("/")).headers["Content-Security-Policy"].endswith("; frame-src https://atlas.example.ts.net:8443"))
        await c.post("/api/login", json={"password": PASSWORD})
        self.assertEqual((await (await c.get("/api/state")).json())["chat"], "https://atlas.example.ts.net:8443")
        for bad in ("javascript:alert(1)", "atlas:8443", "http://a b", "http://x; script-src *"):
            self.assertEqual(OfficePC(self.pc.bot, PASSWORD, chat=bad).chat, "", bad)

    async def test_login_cookie(self):
        self.assertEqual((await self.login("wrong")).status, 403)
        self.assertEqual((await self.login(f" {PASSWORD}\n")).status, 200)  # copied with a space
        r = await self.login()
        self.assertEqual(r.status, 200)
        cookie = r.cookies["office_pc"]
        self.assertTrue(cookie["httponly"])
        self.assertEqual(cookie["samesite"], "Strict")
        self.assertEqual((await self.c.get("/api/state")).status, 200)
        until, sig = cookie.value.split(".")
        for forged in (f"{int(until) + 9}.{sig}", f"1.{self.pc._sign('1')}", "", ".", "x.y", "²." + self.pc._sign("²")):
            r = NS(cookies={"office_pc": forged})
            self.assertFalse(self.pc._logged_in(r), forged)
        self.assertTrue(OfficePC(self.pc.bot, PASSWORD)._logged_in(NS(cookies={"office_pc": cookie.value})))  # a restart keeps you logged in
        self.assertFalse(OfficePC(self.pc.bot, "new one")._logged_in(NS(cookies={"office_pc": cookie.value})))
        await self.c.post("/api/logout", json={})
        self.assertEqual((await self.c.get("/api/state")).status, 401)

    async def test_guessing_is_slowed_down(self):
        for _ in range(web_module.MAX_WRONG):
            await self.login("wrong")
        self.assertEqual((await self.login()).status, 429)

    async def test_forms_from_other_websites_are_refused(self):
        await self.login()
        r = await self.c.post("/api/pause", data='{"paused": true}', headers={"Content-Type": "text/plain"})
        self.assertEqual(r.status, 415)
        self.assertFalse(self.w.paused)

    async def test_screen_shows_the_real_company(self):
        await self.login()
        self.w.cal.add_event(self.w.s.agent("nova"), None, "15:00-16:00", "Design review with @Teo")
        d = await (await self.c.get("/api/state")).json()
        self.assertEqual((d["company"], d["paused"]), ("Stellar Dynamics", False))
        self.assertEqual({s["name"]: (s["value"], s["max"]) for s in d["stats"]}, {"cash": (5000000, None), "morale": (70, 100), "reputation": (40, 100)})
        [e] = d["calendar"]
        self.assertEqual((e["title"], e["mine"], e["who"]), ("Design review with Teo", False, ["Dr. Nova Reyes", "Teo Lindqvist"]))
        self.assertEqual(e["ids"], ["nova", "teo"])
        d = await (await self.c.get("/api/state?c=pirate_radio")).json()
        self.assertEqual(d["key"], "pirate_radio")
        self.assertEqual((await self.c.get("/api/state?c=nope")).status, 404)

    async def test_earlier_meetings_stay_in_the_calendar(self):
        await self.login()
        cal, now = self.w.cal, self.w.now()
        def entry(i, ago, status="done", kind="event"):
            return {"id": f"c{i}", "kind": kind, "agent": "nova", "title": f"Meeting {i}", "start": now - ago - 3600, "end": now - ago, "with": [], "status": status}
        cal.save([entry(0, 200 * 86400), entry(1, 20 * 86400), *(entry(i, 86400) for i in range(2, 60)), entry(60, 3600, "cancelled")])
        titles = [e["title"] for e in (await (await self.c.get("/api/state")).json())["calendar"]]
        self.assertEqual(len(titles), 59)
        self.assertIn("Meeting 1", titles)

    async def test_calendar_says_which_meetings_are_yours(self):
        await self.login()
        self.w.cal.add_event(self.w.s.agent("nova"), None, "15:00-16:00", "Budget talk", live={"kind": "meeting", "boss": True, "agenda": []})
        [e] = (await (await self.c.get("/api/state")).json())["calendar"]
        self.assertEqual((e["ids"], e["who"]), (["player", "nova"], ["You", "Dr. Nova Reyes"]))

    async def test_debug_shows_what_you_did_not_see(self):
        self.assertEqual((await self.c.get("/api/debug")).status, 401)
        self.assertEqual((await self.c.get("/api/debug/1")).status, 401)
        await self.login()
        s, ch = self.w.s, self.w.s.channel("engineering")
        for reply in ("All good.", "PASS", "Before four. [[PROMISE: 16:00 | the test report]]"):
            self.llm.reply = reply
            await self.w.speak(s.agent("teo"), ch, "chatter")

        async def broken(*_, **__):
            raise RuntimeError("no connection")
        self.llm.complete = broken
        with self.assertLogs("agentco", "ERROR"):
            await self.w.speak(s.agent("teo"), ch, "chatter")
        calls = (await (await self.c.get("/api/debug")).json())["calls"]
        self.assertEqual([(c["shown"], c["hidden"]) for c in calls], [(False, True), (True, True), (False, True), (True, False)])
        self.assertIn("no connection", calls[0]["error"])
        self.assertEqual((calls[1]["who"], calls[1]["place"]), ("Teo Lindqvist", "#engineering"))
        full = await (await self.c.get(f"/api/debug/{calls[1]['id']}")).json()
        self.assertIn("[[PROMISE", full["answer"])
        self.assertIn("Teo", full["system"])
        self.assertTrue(full["prompt"])
        self.assertEqual((await self.c.get("/api/debug/999")).status, 404)
        self.assertEqual((await (await self.c.get("/api/debug?c=pirate_radio")).json())["calls"], [])

    def test_only_the_last_calls_are_kept(self):
        from engine.state import KEEP_CALLS
        for i in range(KEEP_CALLS + 5):
            self.w.state.add_call(ts=i, seconds=0, what="x", who="", place="", model="m", system="s", prompt="p", answer=str(i), error="")
        rows = self.w.state.calls()
        self.assertEqual((len(rows), rows[0]["answer"]), (KEEP_CALLS, str(KEEP_CALLS + 4)))

    async def test_employees(self):
        await self.login()
        s = self.w.s
        s.settings.teams_enabled = True
        self.w.teams.add_person(s.agent("nova"), {"id": "sam", "name": "Sam Field", "role": "Technician", "personality": "x"})
        self.w.state.add_review(2000.0, "vera", 4, "Checklists.", "Delegating.", "none")
        r = await self.c.get("/api/state")
        self.assertNotIn(s.agent("vera").personality.strip()[:30], await r.text())  # that is not on file
        people = {p["id"]: p for p in (await r.json())["employees"]}
        self.assertLessEqual({a.id for a in s.agents}, set(people))
        vera, sam = people["vera"], people["sam"]
        self.assertEqual((vera["manager"], vera["salary"], vera["hired"], vera["mail"]), ("You", 175000, self.w.state.person("vera")["hired_ts"], True))
        self.assertEqual([x["rating"] for x in vera["reviews"]], [4])
        self.assertEqual(people["nova"]["team"] - people["nova"]["unnamed"], 1)
        self.assertEqual((sam["manager"], sam["salary"], sam["mail"]), ("Dr. Nova Reyes", 85000, False))

    async def test_mail_round_trip(self):
        await self.login()
        r = await self.c.post("/api/mail", json={"to": "vera", "subject": "Hi", "body": "All good?"})
        self.assertEqual(r.status, 200)
        await self.w.drain()
        mails = (await (await self.c.get("/api/state")).json())["mails"]
        got = next(m for m in mails if m["direction"] == "in")
        self.assertEqual((got["name"], got["body"], got["seen"]), ("Vera Okonkwo", "Sure thing.", False))
        await self.c.post(f"/api/mail/{got['id']}/seen", json={})
        self.assertTrue(self.w.state.mail(got["id"])["seen"])
        await self.c.post(f"/api/mail/{got['id']}/delete", json={})
        self.assertIsNone(self.w.state.mail(got["id"]))
        self.assertEqual((await self.c.post(f"/api/mail/{got['id']}/delete", json={})).status, 404)
        r = await self.c.post("/api/mail", json={"to": "ghost", "body": "x"})
        self.assertEqual((r.status, (await r.json())["error"]), (400, "Choose who it is for."))
        for bad in ([], {"body": "x", "reply_to": "1"}, {"body": "x", "reply_to": 10**30}):
            self.assertEqual((await self.c.post("/api/mail", json=bad)).status, 400)

    async def test_file_is_a_download(self):
        await self.login()
        mid = self.w.mail.deliver(None, "x", "x", name="Out", file_name='bud"get é.xlsx', file_data=b"PK1")
        r = await self.c.get(f"/api/mail/{mid}/file")
        self.assertEqual((await r.read(), r.headers["Content-Disposition"]), (b"PK1", "attachment; filename*=UTF-8''bud%22get%20%C3%A9.xlsx"))
        self.assertEqual((await self.c.get(f"/api/mail/{mid}/file?c=pirate_radio")).status, 404)

    async def test_files_window(self):
        fid = self.w.state.add_file(1.0, "vera", "Vera Okonkwo", "Memo", "memo.docx", b"PK2")
        self.assertEqual((await self.c.get(f"/api/files/chat/{fid}")).status, 401)
        await self.login()
        d = await (await self.c.get("/api/state")).json()
        self.assertEqual([(f["name"], f["size"], f["place"]) for f in d["files"]], [("memo.docx", 3, "chat")])
        self.assertEqual(await (await self.c.get(f"/api/files/chat/{fid}")).read(), b"PK2")
        for path in (f"mail/{fid}", "chat/99", "secret/1"):
            self.assertEqual((await self.c.get(f"/api/files/{path}")).status, 404)

    async def test_mail_to_several_and_not_before_the_chat_is_there(self):
        await self.login()
        self.pc.bot.is_ready = lambda: False
        self.assertEqual((await self.c.post("/api/mail", json={"to": ["vera"], "body": "x"})).status, 503)
        self.pc.bot.is_ready = lambda: True
        for bad in ({"to": [1], "body": "x"}, {"to": ["vera"], "cc": "teo", "body": "x"}):
            self.assertEqual((await self.c.post("/api/mail", json=bad)).status, 400)
        r = await self.c.post("/api/mail", json={"to": ["vera", "group:finance"], "cc": ["teo"], "body": "Budget?"})
        self.assertEqual(r.status, 200)
        await self.w.drain()
        d = await (await self.c.get("/api/state")).json()
        self.assertIn("group:all", [g["id"] for g in d["groups"]])
        sent = next(m for m in d["mails"] if m["direction"] == "out")
        self.assertEqual([x["name"] for x in sent["to"]], ["Vera Okonkwo", "finance@"])
        self.assertEqual([x["id"] for x in sent["cc"]], ["teo"])

    async def test_pause(self):
        await self.login()
        await self.c.post("/api/pause", json={"paused": True})
        self.assertTrue(self.w.paused)
        self.assertIn("paused", (await (await self.c.get("/api/state")).json())["notice"])
        await self.c.post("/api/pause", json={"paused": False})
        self.assertFalse(self.w.paused)

    async def test_start_and_a_port_that_is_taken(self):
        first = OfficePC(self.pc.bot, PASSWORD, port=0)
        await first.start()
        self.assertTrue(self.w.mail.open)
        port = first._runner.addresses[0][1]
        self.w.mail.open = False
        second = OfficePC(self.pc.bot, PASSWORD, port=port)
        with self.assertLogs("agentco.web", "ERROR"):
            await second.start()  # logged, not raised: the company opens anyway
        self.assertFalse(self.w.mail.open)
        await first.stop()

    def test_needs_a_password(self):
        with self.assertRaises(ValueError):
            OfficePC(self.pc.bot, "")


if __name__ == "__main__":
    unittest.main()
