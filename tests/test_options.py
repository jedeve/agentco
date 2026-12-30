"""The Settings window: what you choose there wins from the files, counts at once and survives a restart."""
import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace as NS

from aiohttp import CookieJar
from aiohttp.test_utils import TestClient, TestServer

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine.options import ALL, OPTIONS, Options, clean, shown  # noqa: E402
from engine.scenario import Settings, load_scenario  # noqa: E402
from engine.state import State  # noqa: E402
from engine.web import OfficePC  # noqa: E402
from engine.world import World  # noqa: E402
from test_world import FakeLLM  # noqa: E402


async def silent(*a, **k):
    return None


class OptionsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.open()

    def env(self, scenario):
        scenario.settings.daily_message_cap = 150

    def world(self, name, state=None):
        s = load_scenario(ROOT / "scenarios" / name)
        self.options.tune(s)
        return World(s, state or State(), FakeLLM(), silent)

    def open(self, state=None):
        """As at a start of the bot."""
        self.options = Options(self.root, self.env)
        self.w, self.other = self.world("space_company", state), self.world("pirate_radio")
        self.w.sharing = self.other.sharing = [self.w, self.other]

    def change(self, w=None, **changes):
        self.options.change(w or self.w, changes, [self.w, self.other])

    def option(self, name, w=None):
        return next(o for g in self.options.view(w or self.w)["groups"] for o in g["options"] if o["name"] == name)

    def saved(self):
        return json.loads((self.root / "data" / "settings.json").read_text())

    def test_every_option_exists_and_its_default_fits(self):
        self.assertEqual(len({o.name for o in OPTIONS}), len(OPTIONS))
        s = load_scenario(ROOT / "scenarios" / "space_company")
        for o in OPTIONS:
            if o.agreed:
                continue
            for home in (Settings(), s.settings) if o.name in Settings.__dataclass_fields__ else (s,):
                value = getattr(home, o.name)
                self.assertEqual(clean(o, json.loads(json.dumps(shown(o, value)))), value, o.name)

    def test_shared_and_own(self):
        self.change(daily_message_cap=400, max_staff=20)
        for w in (self.w, self.other):
            self.assertEqual(w.s.settings.daily_message_cap, 400)
        self.assertEqual((self.w.s.settings.max_staff, self.other.s.settings.max_staff), (20, 15))
        self.assertEqual(self.saved(), {ALL: {"daily_message_cap": 400}, "space_company": {"max_staff": 20}})

    def test_survives_a_restart(self):
        self.change(daily_message_cap=400, chatter_interval_seconds=5, work_hours=["08:30", "16:00"], player_name="Kim", news_feeds="https://example.com/feed")
        self.open()
        st = self.w.s.settings
        self.assertEqual((st.daily_message_cap, st.chatter_interval_seconds, st.work_hours, st.news_feeds), (400, 300.0, (8.5, 16.0), ["https://example.com/feed"]))
        self.assertEqual(self.w.s.player_name, "Kim")

    def test_back_to_the_files(self):
        self.change(daily_message_cap=400)
        o = self.option("daily_message_cap")
        self.assertEqual((o["value"], o["usual"], o["changed"]), (400, 150, True))
        self.change(daily_message_cap=150)
        self.assertEqual((self.saved(), self.option("daily_message_cap")["changed"], self.w.s.settings.daily_message_cap), ({}, False, 150))
        self.change(human_latency=False)
        self.change(human_latency=None)
        self.assertTrue(self.w.s.settings.human_latency)

    def test_a_reached_limit_opens_again(self):
        self.w.s.settings.daily_message_cap = 1
        for _ in range(2):
            self.w.state.add_message("engineering", "teo", "Teo", "Engineer", "hi", True, ts=self.w.now())
        self.assertTrue(self.w.cap_reached())
        self.change(daily_message_cap=200)
        self.assertFalse(self.w.cap_reached())

    def test_what_hr_agreed_is_shown_and_can_be_replaced(self):
        st = self.w.s.settings
        usual, meetings = st.chatter_interval_seconds, st.meeting_chance
        self.w.policy.put({"chat": "quieter"})
        self.w.policy.put({"meetings": "fewer"})
        o = self.option("chatter_interval_seconds")
        self.assertEqual((o["value"], o["usual"], o["changed"]), (usual * 2 / 60, usual / 60, True))
        self.assertIn("HR", o["note"])
        self.assertEqual(self.option("meetings")["value"], "fewer")
        self.change(max_staff=9)  # something else leaves it alone, and does not count it twice
        self.assertEqual((st.chatter_interval_seconds, st.meeting_chance), (usual * 2, meetings * 0.3))
        self.change(chatter_interval_seconds=3, meetings="more")
        self.assertEqual((st.chatter_interval_seconds, st.meeting_chance), (180, meetings * 2.5))
        self.assertEqual((self.w.policy.lines(), self.option("chatter_interval_seconds")["note"]), (["Meetings: more than usual."], ""))
        self.w.policy.put({"chat": "livelier"})  # and HR can change it again after that
        self.assertEqual((st.chatter_interval_seconds, self.option("chatter_interval_seconds")["value"]), (108, 1.8))
        self.change(chatter_interval_seconds=usual / 60, meetings="normal")
        self.assertEqual((st.chatter_interval_seconds, st.meeting_chance, self.w.policy.lines()), (usual, meetings, []))
        self.assertNotIn("chatter_interval_seconds", self.saved()["space_company"])

    def test_hours_agreed_with_hr(self):
        st, files = self.w.s.settings, tuple(self.w.s.settings.work_hours)
        self.w.policy.put({"hours": {"core": (10.0, 15.0), "span": (7.0, 19.0)}})
        self.assertEqual((self.option("work_hours")["value"], self.option("flex_hours")["value"]), (["10:00", "15:00"], ["07:00", "19:00"]))
        self.change(work_hours=["09:30", "20:00"])
        self.assertEqual((st.work_hours, self.option("flex_hours")["value"]), ((9.5, 20.0), ["07:00", "20:00"]))
        with self.assertRaises(ValueError):
            self.change(flex_hours=["10:00", "20:00"])
        self.change(flex_hours=["09:30", "20:00"])  # the same for everybody
        self.assertEqual((st.work_hours, self.w.policy.hours_of("teo")), ((9.5, 20.0), None))
        self.change(work_hours=["08:00", "16:00"])
        self.assertEqual(self.option("flex_hours")["value"], ["08:00", "16:00"])
        self.change(flex_hours=["07:00", "18:00"])
        self.assertTrue(7 <= self.w.policy.hours_of("teo")[0] <= 8)
        self.change(work_hours=None, flex_hours=[self.option("work_hours")["usual"][0], self.option("work_hours")["usual"][1]])
        self.assertEqual((tuple(st.work_hours), self.w.policy.lines()), (files, []))
        self.w.policy.put({"hours": {"core": (10.0, 15.0), "span": (7.0, 19.0)}})
        self.change(flex_hours=["10:00", "15:00"])  # only the freedom goes, not the hours that were agreed
        self.assertEqual(tuple(st.work_hours), (10.0, 15.0))

    def test_house_rules(self):
        self.w.policy.put({"rule": "No work talk at lunch."})
        self.w.policy.put({"rule": "Nobody works on Friday afternoon."})
        self.assertEqual(self.option("rules")["value"], "No work talk at lunch.\nNobody works on Friday afternoon.")
        self.change(rules="Nobody works on Friday afternoon.\n  Dogs are   welcome. \n")
        self.assertEqual(self.w.policy.lines(), ["Rule 2: Nobody works on Friday afternoon.", "Rule 3: Dogs are welcome."])
        self.assertIn("Dogs are welcome", self.w.policy.prompt_section())
        self.assertEqual(self.other.policy.lines(), [])
        for bad in ("x" * 201, "\n".join(f"Rule number {i}" for i in range(13))):
            with self.assertRaises(ValueError):
                self.change(rules=bad)
        state = self.w.state
        self.open(state)
        self.assertEqual(len(self.w.policy.lines()), 2)
        self.change(rules="")
        self.assertEqual(self.w.policy.prompt_section(), "")

    def test_place(self):
        self.change(timezone="Europe/Amsterdam", country="nl")
        for w in (self.w, self.other):
            self.assertEqual((w.tz.key, w.country), ("Europe/Amsterdam", "NL"))
        self.assertTrue(self.w.holiday_name(date(2026, 4, 27)))
        self.change(holidays_enabled=False)
        self.assertFalse(self.w.holiday_name(date(2026, 4, 27)))

    def test_nonsense_changes_nothing(self):
        for bad in ({"daily_message_cap": 0}, {"daily_message_cap": "400"}, {"daily_message_cap": 1.5}, {"daily_message_cap": True}, {"daily_message_cap": float("nan")}, {"human_latency": 1},
                    {"work_hours": ["17:00", "09:00"]}, {"work_hours": ["9", "x"]}, {"work_hours": 3}, {"main_model": "gpt"}, {"timezone": "Mars/Base"}, {"timezone": "../../etc/passwd"},
                    {"country": "ZZ"}, {"player_name": ""}, {"player_name": "Kim Lee"}, {"player_name": "Nova"}, {"news_feeds": "file:///etc/passwd"}, {"news_feeds": ["x"]}, {"payroll_stat": "x"}, {}, None, []):
            with self.assertRaises(ValueError, msg=str(bad)):
                self.options.change(self.w, {"max_staff": 30, **bad} if isinstance(bad, dict) and bad else bad, [self.w])
        self.assertEqual(self.w.s.settings.max_staff, 15)
        self.assertFalse((self.root / "data" / "settings.json").exists())

    def test_a_damaged_file_does_not_keep_the_company_closed(self):
        f = self.root / "data" / "settings.json"
        f.parent.mkdir()
        for text in ("{", "[]", '{"*": 3}', '{"*": {"daily_message_cap": -5, "nope": 1, "max_staff": 3}, "space_company": {"max_staff": 12, "daily_message_cap": 9}}'):
            f.write_text(text)
            self.open()
            self.assertEqual(self.w.s.settings.daily_message_cap, 150)
        self.assertEqual(self.w.s.settings.max_staff, 12)

    def test_another_model_in_the_files_stays_possible(self):
        self.options.files["space_company"]["main_model"] = "claude-something"
        self.assertEqual(self.option("main_model")["choices"][-1], ["claude-something", "claude-something"])
        self.change(main_model="claude-haiku-5-5")
        self.change(main_model="claude-something")
        self.assertEqual(self.w.s.settings.main_model, "claude-something")

    def test_a_deleted_company_is_forgotten(self):
        self.change(max_staff=20, daily_message_cap=400)
        self.options.forget("space_company")
        self.assertEqual(self.saved(), {ALL: {"daily_message_cap": 400}})

    async def test_page(self):
        bot = NS(offices=[NS(world=w, scenario=w.s) for w in (self.w, self.other)], is_ready=lambda: True)
        c = TestClient(TestServer(OfficePC(bot, "pw", options=self.options).app()), cookie_jar=CookieJar(unsafe=True))
        await c.start_server()
        self.addAsyncCleanup(c.close)
        self.assertEqual((await c.get("/api/settings")).status, 401)
        self.assertEqual((await c.post("/api/settings", json={"changes": {"max_staff": 30}})).status, 401)
        await c.post("/api/login", json={"password": "pw"})
        self.assertTrue((await (await c.get("/api/state")).json())["settings"])
        r = await c.post("/api/settings?c=pirate_radio", json={"changes": {"max_staff": 30}})
        self.assertEqual(r.status, 200)
        self.assertEqual((self.w.s.settings.max_staff, self.other.s.settings.max_staff), (15, 30))
        r = await c.post("/api/settings", json={"changes": {"max_staff": 999}})
        self.assertEqual((r.status, "Most people" in (await r.json())["error"]), (400, True))
        c2 = TestClient(TestServer(OfficePC(bot, "pw").app()), cookie_jar=CookieJar(unsafe=True))
        await c2.start_server()
        self.addAsyncCleanup(c2.close)
        await c2.post("/api/login", json={"password": "pw"})
        self.assertEqual((await c2.get("/api/settings")).status, 404)


if __name__ == "__main__":
    unittest.main()
