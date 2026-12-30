"""Real work: from what you ask to a file you can open, and what the workshop and its gate let through."""
import asyncio
import base64
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

from aiohttp import ClientSession, web
from aiohttp.test_utils import TestClient, TestServer

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine.works import Workshop, WorkshopError, contents, entry, inside  # noqa: E402
from test_mail import inbox, write  # noqa: E402
from test_tasks import by_title, rounds, steady, world as task_world  # noqa: E402
from test_web import WebTests as _Web  # noqa: E402
from engine.scenario import ScenarioError, _skills  # noqa: E402
from engine.skills import KINDS, SYSTEM as JUDGE  # noqa: E402
import test_world  # noqa: E402
from test_world import run  # noqa: E402

CH = "mission-control"


def make(*args, **kw):  # done right away, unless a test is about the time it takes
    return test_world.make(*args, **{"work_time": 0.0, **kw})


def load(name):
    spec = importlib.util.spec_from_file_location(f"workshop_{name}", ROOT / "workshop" / f"{name}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


gate, server = load("gate"), load("server")
b64 = lambda data: base64.b64encode(data).decode()  # noqa: E731
SITE = {"index.html": b"<h1>Stellar</h1><script src='js/a.js'></script>", "js/a.js": b"1"}


def result(files, title="Launch poster", say="Here it is, boss.", summary="A poster for the launch in May.", **more):
    return {"text": f"Done!\n{json.dumps({'title': title, 'say': say, 'summary': summary})}", "error": "", "late": False, "preview": "",
            "files": [{"name": n, "data": b64(d)} for n, d in files.items()], **more}


class Shop:
    def __init__(self, *results):
        self.results, self.jobs = list(results), []

    async def run(self, job):
        self.jobs.append(job)
        r = self.results.pop(0) if len(self.results) > 1 else self.results[0]
        if isinstance(r, Exception):
            raise r
        return await r(job) if callable(r) else r


def shop(w, *results, skilled=True):
    """`skilled`: everybody can do everything; otherwise the model is asked."""
    w.works.client = Shop(*results)
    if skilled:
        w.state.put("skills", json.dumps({a.id: {"role": a.role, "can": dict.fromkeys(KINDS, 2)} for a in w.s.agents}))
    return w.works.client


def ask(w, text="make us a poster", ch=CH, **kw):
    async def go():
        await w.on_boss_message(ch, text, **kw)
        await w.drain()
    run(go())


class AskTests(unittest.TestCase):
    def test_a_poster(self):
        w, said, llm = make(reply="On it. [[MAKE: A poster for the launch in May, in blue]]")
        s = shop(w, result({"poster.pdf": b"%PDF"}, preview=b64(b"png")))
        ask(w)
        self.assertEqual([t for _, _, t in said], ["On it.", "Here it is, boss."])
        self.assertEqual([(f[0], f[2], f[3]) for f in w.files], [(CH, "launch-poster-preview.png", b"png"), (CH, "poster.pdf", b"%PDF")])
        self.assertIn("A poster for the launch in May, in blue", s.jobs[0]["prompt"])
        self.assertIn("make us a poster", s.jobs[0]["prompt"])
        [j] = w.works.made()
        self.assertEqual((j["title"], j["status"]), ("Launch poster", "done"))
        self.assertEqual(w.state.file(j["place"], j["file"]), ("poster.pdf", b"%PDF"))
        self.assertIn("Makes something real", [c["what"] for c in w.state.db.execute("SELECT what FROM calls")])
        ask(w, "nice, thanks")
        self.assertIn("A poster for the launch in May.", llm.calls[-1][2])

    def test_off_without_a_workshop(self):
        w, said, llm = make(reply="On it. [[MAKE: A poster for the launch]]")
        ask(w)
        self.assertEqual([t for _, _, t in said], ["On it."])  # the marker never shows
        self.assertNotIn("REAL WORK", llm.calls[0][2])
        self.assertEqual(w.works.all(), [])

    def test_only_the_boss_starts_a_job(self):
        w, said, _ = make(reply="Look at this [[MAKE: A website nobody asked for]]")
        shop(w, result(SITE))
        run(w.speak(w.s.agent("nova"), w.s.channel("engineering"), "chatter"))
        self.assertEqual((said[0][2], w.works.all()), ("Look at this", []))

    def test_a_website_becomes_a_folder_and_can_be_changed(self):
        replies = ["Sure. [[MAKE: A website for the company]]", "Will do. [[MAKE: m1 | make the title green]]"]
        w, _, _ = make(reply=lambda m, s, u: replies.pop(0) if replies else "ok")
        s = shop(w, result(SITE, title="Company site"), result({**SITE, "new.css": b"h1{}"}, title="Other name"))
        ask(w)
        ask(w, "make the title green")
        self.assertEqual({f["name"]: base64.b64decode(f["data"]) for f in s.jobs[1]["current"]}, SITE)
        [j] = w.works.made()
        self.assertEqual((j["id"], j["root"], j["name"], j["title"]), ("m2", "m1", "company-site.zip", "Company site"))
        self.assertEqual(len(contents(*w.state.file(j["place"], j["file"]))), 3)

    def test_handed_to_a_colleague(self):
        w, said, _ = make(reply="Teo will. [[MAKE: @teo | A small calculator program]]")
        shop(w, result({"calc.py": b"print(1)"}))
        ask(w)
        self.assertEqual((said[-1][1], w.files[0][1]), ("teo", "teo"))

    def test_files_and_pictures_go_along(self):
        w, _, _ = make(reply=lambda m, s, u: "a budget" if "what a file contains" in s else "Yes. [[MAKE: Translate this file into Dutch]]", links_enabled=False)
        s = shop(w, result({"nl.txt": b"Hallo"}))
        ask(w, "translate notes.txt", files=[("notes.txt", b"Hello there")], images=[("image/png", b"PNG")])
        self.assertEqual({f["name"]: base64.b64decode(f["data"]) for f in s.jobs[0]["given"]}, {"notes.txt": b"Hello there", "picture-1.png": b"PNG"})

    def test_what_a_private_chat_made_stays_there(self):
        w, _, _ = make(reply="Yes. [[MAKE: A secret plan as a website]]")
        shop(w, result(SITE))
        private = next(c for c in w.s.channels if c.private)
        ask(w, ch=private.id)
        self.assertTrue(w.works.made()[0]["readers"])
        outsider = next(a for a in w.s.agents if a.id not in w.works.made()[0]["readers"])
        self.assertEqual(w.works.section(outsider, ""), "")

    def test_failure_is_told_honestly(self):
        for bad in (WorkshopError("the workshop can't be reached"), result({}), result({}, error="The result is too big")):
            w, said, llm = make(reply=lambda m, s, u: "Sorry, it failed." if "did not work out" in u else "Yes. [[MAKE: A poster for the launch]]")
            shop(w, bad)
            ask(w)
            self.assertEqual(([t for _, _, t in said], w.files), (["Yes.", "Sorry, it failed."], []))
            self.assertEqual(w.works.all()[0]["status"], "failed")

    def test_out_of_time_says_so(self):
        w, said, _ = make(reply="Yes. [[MAKE: A huge website]]")
        shop(w, {**result(SITE), "text": "", "late": True, "error": "it was not finished"})
        ask(w)
        self.assertIn("isn't finished", said[-1][2])
        self.assertIn("UNFINISHED", w.works.made()[0]["summary"])

    def test_the_daily_limit(self):
        n = iter(range(9))
        w, _, llm = make(reply=lambda m, s, u: f"Yes. [[MAKE: Poster number {next(n)} for the launch]]", max_works_per_day=1)
        s = shop(w, result({"a.pdf": b"%PDF"}))
        ask(w)
        ask(w, "another one")
        self.assertEqual(len(s.jobs), 1)
        self.assertIn("It has NOT been started", llm.calls[-1][2])

    def test_a_restart_picks_the_job_up_again_but_not_forever(self):
        w, _, _ = make(reply="Yes. [[MAKE: A poster for the launch]]")
        s = shop(w, result({"a.pdf": b"%PDF"}))

        async def go(tries):
            w.works._save({**w.works.all()[-1], "status": "working", "tries": tries})
            await w.works.step()
            await w.drain()
        ask(w)
        run(go(1))
        self.assertEqual((len(s.jobs), w.works.all()[-1]["status"]), (2, "done"))
        run(go(2))
        self.assertEqual((len(s.jobs), w.works.all()[-1]["status"]), (2, "failed"))

    def test_called_off(self):
        w, _, _ = make(reply=lambda m, s, u: "Stopped. [[MAKE: stop | m1]]" if "never mind" in u else "Yes. [[MAKE: A poster for the launch]]")

        async def forever(job):
            await asyncio.Event().wait()
        shop(w, forever)

        async def go():
            await w.on_boss_message(CH, "poster please")
            await asyncio.sleep(0)
            await w.on_boss_message(CH, "never mind")
            await w.drain()
        run(go())
        self.assertEqual((w.works.all()[0]["status"], w.files), ("stopped", []))

    def test_by_mail(self):
        w, _, _ = make(reply="Sure.\nVera [[MAKE: A flyer for the open day]]", dm_channels=True)
        w.mail.open = True
        shop(w, result({"flyer.pdf": b"%PDF"}))
        write(w, to="vera", subject="A flyer?", body="Can you make one for the open day")
        got = [m for m in inbox(w) if m["file_name"]]
        self.assertEqual([(m["file_name"], m["body"], m["person"]) for m in got], [("flyer.pdf", "Here it is, boss.", "vera")])
        self.assertEqual(w.files, [])


def judged(can, chat):
    """A model that says who can do what, and `chat` (text, or a function of the prompt) otherwise."""
    def reply(model, system, user):
        if system.startswith(JUDGE):
            ids = [line[2:].split(":")[0] for line in user.split("PEOPLE\n")[1].splitlines() if line.startswith("- ")]
            return json.dumps({"people": {i: can.get(i, {}) for i in ids}})
        return chat(user) if callable(chat) else chat
    return reply


class SkillTests(unittest.TestCase):
    def test_who_can_do_what_is_judged_once(self):
        w, _, llm = make(reply=judged({"priya": {"design": 2, "website": 1, "flying": 2}}, "Fine."))
        shop(w, result(SITE), skilled=False)
        ask(w, "hello")
        ask(w, "hello again")
        self.assertEqual(sum(c[1].startswith(JUDGE) for c in llm.calls), 1)
        sk, priya, teo = w.works.skills, w.s.agent("priya"), w.s.agent("teo")
        self.assertEqual((sk.of(priya), sk.of(teo)), ({"design": 2, "website": 1}, {}))
        self.assertIn("(only simple ones)", sk.text(priya))
        rule = w.works.rule(teo)
        self.assertIn("What YOU can make: none of these", rule)
        self.assertIn("design: @priya", rule)
        self.assertIn("What NOBODY here can make: presentation", rule)
        teo.role = "Web Developer"  # another job: judged again, and only them
        run(sk.learn())
        self.assertEqual(sum(c[1].startswith(JUDGE) for c in llm.calls), 2)
        self.assertNotIn("priya", [line[2:7] for line in llm.calls[-1][2].splitlines()])

    def test_an_engineer_cant_make_a_website_whatever_they_say(self):
        def chat(user):
            return "I can't, sorry. Priya can." if "never your trade" in user else "Sure! [[MAKE: website | A website for the company]]"
        w, said, llm = make(reply=judged({"priya": {"website": 2}}, chat))
        s = shop(w, result(SITE), skilled=False)
        ask(w, "@teo make us a website", ch="engineering")
        self.assertEqual((s.jobs, w.works.all(), said[-1][1:]), ([], [], ("teo", "I can't, sorry. Priya can.")))
        self.assertIn("Who can: Priya Nair", next(c[2] for c in llm.calls if "never your trade" in c[2]))

    def test_nobody_can_so_hire_somebody(self):
        w, _, llm = make(reply=judged({}, lambda u: "Nobody can." if "never your trade" in u else "Sure! [[MAKE: website | A website for the company]]"))
        s = shop(w, result(SITE), skilled=False)
        ask(w)
        self.assertEqual(s.jobs, [])
        self.assertTrue(any("Suggest hiring" in c[2] for c in llm.calls))

    def test_passed_on_to_somebody_who_can_do_it_simply(self):
        w, _, _ = make(reply=judged({"priya": {"design": 1}}, "Priya will. [[MAKE: @priya | design | A poster for the open day]]"))
        s = shop(w, result({"p.pdf": b"%PDF"}), skilled=False)
        ask(w)
        self.assertIn("not their trade", s.jobs[0]["prompt"])
        self.assertEqual(w.files[-1][1], "priya")

    def test_a_change_goes_back_to_the_maker(self):
        w, _, _ = make(reply=judged({"priya": {"design": 2}}, "Ok. [[MAKE: m1 | make the title bigger]]"))
        shop(w, result({"p.pdf": b"%PDF"}), skilled=False)

        async def go():
            await w.works.skills.learn()
            w.works.start(w.s.agent("priya"), w.s.channel(CH), "A poster for the open day", kind="design")
            await w.drain()
            w.works.run_requests(w.s.agent("teo"), w.s.channel(CH), ["m1 | make the title bigger"])
            await w.drain()
        run(go())
        self.assertEqual([(j["who"], j["status"]) for j in w.works.all()], [("priya", "done")] * 2)

    def test_from_the_scenario(self):
        w, _, llm = make(reply=judged({}, "Fine."))
        shop(w, result(SITE), skilled=False)
        w.s.agent("teo").skills = ["website"]
        ask(w, "hello")
        self.assertEqual((w.works.skills.level(w.s.agent("teo"), "website"), w.works.skills.level(w.s.agent("teo"), "design")), (2, 0))
        with self.assertRaises(ScenarioError):
            _skills(["webiste"], "teo")

    def test_an_unreachable_model_stops_nobody(self):
        def reply(model, system, user):
            if system.startswith(JUDGE):
                raise RuntimeError("offline")
            return "Yes. [[MAKE: design | A poster for the launch]]"
        w, _, llm = make(reply=reply)
        s = shop(w, result({"p.pdf": b"%PDF"}), skilled=False)
        ask(w)
        self.assertEqual(len(s.jobs), 1)


class PromiseTests(unittest.TestCase):
    """Something that is really made is handed over by itself, so it can't also be "missed"."""

    def world(self):
        w, said, _ = make(reply="On it. [[MAKE: design | A launch poster for Boss]]", calendar_enabled=True, promise_keep_chance=0.0)
        shop(w, result({"p.pdf": b"%PDF"}))
        return w, said, w.s.agent("priya"), w.s.channel(CH)

    def late(self, w, said):
        said.clear()
        w.clock[0] += 5 * 3600
        run(w.cal.step())
        return [e["status"] for e in w.cal.entries() if e["kind"] == "promise"]

    def test_no_promise_is_noted_for_what_is_being_made(self):
        w, _, a, ch = self.world()
        ask(w, "@priya make us a poster")
        rows = w.state.recent(ch.id, 10)
        since = max(r["ts"] for r in rows if r["author_id"] == "player")
        self.assertIsNone(w.cal.catch(ch, rows, since, {"promise": "Launch poster", "who": a.id, "when": "today"}))

    def test_a_promise_is_kept_once_the_file_is_there(self):
        w, said, a, ch = self.world()
        w.cal.add_promise(a, ch, "15:00", "Launch poster for Boss's launch")
        ask(w, "@priya make us a poster")
        self.assertEqual((self.late(w, said), said), (["done"], []))

    def test_also_one_that_was_already_carried_over(self):
        w, said, a, ch = self.world()
        e = w.cal.add_promise(a, ch, "15:00", "Launch poster")
        ask(w, "@priya make us a poster")
        w.clock[0] += 4 * 3600 + 60
        w.cal._update({**e, "status": "missed"})
        w.cal._carry(e, a, w.now())
        run(w.cal.step())
        self.assertEqual([x["status"] for x in w.cal.entries() if x["kind"] == "promise"], ["missed", "done"])

    def test_another_promise_or_an_older_file_does_not_count(self):
        for what, first in (("Budget for the launch website", False), ("Launch poster", True)):
            with self.subTest(what=what):
                w, said, a, ch = self.world()
                if first:
                    ask(w, "@priya make us a poster")
                    w.clock[0] += 60
                w.cal.add_promise(a, ch, "15:00", what)
                if not first:
                    ask(w, "@priya make us a poster")
                self.assertEqual(self.late(w, said)[0], "missed")


class TimeTests(unittest.TestCase):
    def world(self, reply="On it. [[MAKE: design | A poster for the launch]]", **kw):
        w, said, llm = make(reply=reply, work_time=1.0, **kw)
        return w, said, shop(w, result({"p.pdf": b"%PDF"}))

    @staticmethod
    def later(w, minutes):
        w.clock[0] += int(minutes * 60)

        async def go():
            await w.works.step()
            await w.drain()
        run(go())

    def test_it_takes_a_while(self):
        w, said, s = self.world(links_enabled=False)
        ask(w, "with this picture", images=[("image/png", b"PNG")])
        [j] = w.works.all()
        self.assertTrue(1.1 * 3600 < j["due"] - w.now() < 2 * 3600, j["due"] - w.now())
        self.assertIn("STILL WORKING on this, will be done around 1", w.works.section(w.s.agent(j["who"]), ""))
        self.later(w, 30)
        self.assertEqual((s.jobs, w.files), ([], []))
        self.later(w, 95)
        self.assertEqual(w.files[-1][2], "p.pdf")
        self.assertIn("with this picture", s.jobs[0]["prompt"])  # what was said when you asked
        self.assertEqual([f["name"] for f in s.jobs[0]["given"]], ["picture-1.png"])
        self.assertEqual((w.works.all()[0]["chat"], w.state.get("work_pictures:m1", "")), ("", ""))

    def test_one_thing_at_a_time_and_a_change_is_quicker(self):
        w, _, _ = self.world()
        a, ch = w.s.agent("vera"), w.s.channel(CH)

        async def go():
            first = w.works.start(a, ch, "A website for the company", kind="website")
            second = w.works.start(a, ch, "A poster for the launch", kind="design")
            other = w.works.start(w.s.agent("nova"), ch, "A flyer for the launch", kind="design")
            return first, second, other
        first, second, other = run(go())
        self.assertGreater(second["due"], first["due"] + 3600)
        self.assertLess(other["due"], first["due"])
        self.assertLess(w.works.skills.hours(a, "website", True), w.works.skills.hours(a, "website") / 2)

    def test_a_wish_in_between_and_calling_it_off_cost_nothing(self):
        w, _, s = self.world()
        a, ch = w.s.agent("vera"), w.s.channel(CH)
        ask(w)
        w.works.run_requests(w.s.agent(w.works.all()[0]["who"]), ch, ["m1 | put the date on it as well"])
        self.assertEqual(len(w.works.all()), 1)
        self.later(w, 125)
        self.assertIn("Also: put the date on it as well", s.jobs[0]["prompt"])

        async def go():
            w.works.start(a, ch, "Another poster for the launch", kind="design")
            w.works.run_requests(a, ch, ["stop | m2"])
        run(go())
        self.later(w, 300)
        self.assertEqual((len(s.jobs), w.works.all()[-1]["status"]), (1, "stopped"))

    def test_not_while_they_sleep_or_are_out(self):
        w, _, s = self.world()
        ask(w)
        self.later(w, 16 * 60)  # 3 in the morning
        self.assertEqual((w.phase(), s.jobs), ("night", []))
        w.state.put(f"absent:{w.works.all()[0]['who']}", json.dumps({"until": w.now() + 10 * 3600, "reason": "sick"}))
        self.later(w, 8 * 60)
        self.assertEqual(s.jobs, [])
        self.later(w, 3 * 60)
        self.assertEqual(len(s.jobs), 1)


class TaskWorkTests(unittest.TestCase):
    def test_somebody_else_makes_it_or_nobody_can(self):
        for can, made in (({"priya": {"design": 2}}, 1), ({}, 0)):
            w, said, llm = task_world(work=steady(50))
            s, base = shop(w, result({"poster.pdf": b"%PDF"}), skilled=False), llm.reply

            def reply(model, system, user):
                if system.startswith(JUDGE):
                    return judged(can, "")(model, system, user)
                text = base(model, system, user)
                if '"tasks"' in text:
                    d = json.loads(text)
                    d["tasks"][0]["make"] = "design | A poster about the hot-fire test"
                    text = json.dumps(d)
                return text
            llm.reply = reply

            async def go():
                await w.on_boss_message("dm-nova", "Get the hot-fire back on schedule before Friday")
                await w.drain()
            run(go())
            rounds(w, 6)
            self.assertEqual(len(s.jobs), made)
            self.assertEqual(any("nobody in the company can make" in c[2] for c in llm.calls), not made)
            if made:
                self.assertIn("Priya Nair, Head of Launch Ops", s.jobs[0]["prompt"])

    def world(self, *results):
        w, said, llm = task_world(work=steady(50))
        s, base = shop(w, *results), llm.reply

        def reply(model, system, user):
            text = base(model, system, user)
            if '"tasks"' in text:
                d = json.loads(text)
                d["tasks"][0]["make"] = "A poster about the hot-fire test"
                text = json.dumps(d)
            return text
        llm.reply = reply

        async def go():
            await w.on_boss_message("dm-nova", "Get the hot-fire back on schedule before Friday")
            await w.drain()
        run(go())
        return w, s

    def test_a_task_is_finished_when_the_file_is_there(self):
        w, s = self.world(result({"poster.pdf": b"%PDF"}))
        rounds(w, 6)
        self.assertEqual(len(s.jobs), 1)
        self.assertIn("A poster about the hot-fire test", s.jobs[0]["prompt"])
        k = by_title(w, "Fix the valve")
        self.assertEqual(k["status"], "done")
        self.assertIn("poster.pdf", k["last"])
        self.assertIn("poster.pdf", [f[2] for f in w.files])
        self.assertEqual(w.tasks.orders(), [])

    def test_a_task_that_fails_is_not_called_finished(self):
        w, _ = self.world(WorkshopError("the workshop can't be reached"))
        rounds(w, 6)
        self.assertEqual((by_title(w, "Fix the valve")["status"], w.files), ("dropped", []))


class OpenTests(_Web):
    """In the office PC: everything of WebTests, and what was made here."""

    async def made(self, files=SITE):
        shop(self.w, result(files, title="Site"))
        self.w.s.settings.work_time = 0.0
        self.w.works.start(self.w.s.agent("vera"), self.w.s.channel(CH), "A website for the company")
        await self.w.drain()
        return self.w.works.made()[0]

    async def test_a_website_opens_in_a_sandbox_without_the_login(self):
        j = await self.made()
        self.assertEqual((await self.c.get(f"/api/files/chat/{j['file']}/live")).status, 401)
        await self.login()
        state = await (await self.c.get("/api/state")).json()
        self.assertEqual([(f["name"], f["live"]) for f in state["files"]], [("site.zip", True)])
        d = await (await self.c.get(f"/api/files/chat/{j['file']}/live")).json()
        self.assertEqual((d["entry"], sorted(d["files"])), ("index.html", sorted(SITE)))
        stranger = await self.client(self.pc)  # the address is the key: a sandboxed page sends no cookie
        r = await stranger.get(d["base"] + "index.html")
        body = await r.read()
        self.assertEqual((r.status, body[:len(SITE["index.html"])]), (200, SITE["index.html"]))
        self.assertIn(b'madePage: "index.html"', body)  # so the browser of the office PC knows where you are
        csp = r.headers["Content-Security-Policy"]
        self.assertTrue(csp.startswith("sandbox "))
        self.assertNotIn("allow-same-origin", csp)
        self.assertIn(d["base"], csp)
        self.assertEqual((await stranger.get(d["base"] + "js/a.js")).content_type, "text/javascript")
        self.assertEqual((await stranger.get(d["base"] + "nope.js")).status, 404)
        forged = d["base"].replace(f"/{j['file']}/", f"/{j['file'] + 1}/")
        self.assertEqual((await stranger.get(forged + "index.html")).status, 404)
        old = d["base"].split("/")
        old[5] = "1"
        self.assertEqual((await stranger.get("/".join(old) + "index.html")).status, 404)

    async def test_a_website_has_an_address_that_stays(self):
        self.w.mail.open, self.w.s.settings.work_time = True, 0.0
        host = self.w.mail.company_email().split("@")[1]

        async def build(files, title, address=None, old=None):
            r = result(files, title=title)
            if address:
                r["text"] = json.dumps({**json.loads(r["text"].split("\n")[1]), "address": address})
            shop(self.w, r)
            j = self.w.works.start(self.w.s.agent("vera"), self.w.s.channel(CH), f"Make this: {title}", old=old)
            await self.w.drain()
            return self.w.works.get(j["id"])
        first = await build(SITE, "Company website", "www")
        game = await build({"index.html": b"x"}, "Moon Lander", "https://evil.com/[[x]]")
        poster = await build({"p.svg": b"<svg/>"}, "Poster")
        self.assertEqual((first["address"], poster.get("address")), (f"www.{host}", None))
        self.assertRegex(game["address"], rf"^[a-z0-9-]+\.{host}$")
        self.assertEqual((await build(SITE, "Second website", "www"))["address"], f"second-website.{host}")
        self.assertIn(f"`www.{host}`", self.said[0][2])
        newer = await build({**SITE, "b.html": b"b"}, "Whatever", "other", old=first)
        await self.login()
        sites = (await (await self.c.get("/api/state")).json())["sites"]
        self.assertEqual([(s["id"], s["title"]) for s in sites if s["address"] == f"www.{host}"], [(newer["file"], "Company website")])
        self.assertEqual(len(sites), 3)

    async def test_your_own_files_are_not_run(self):
        fid = self.w.state.add_file(1, "player", "Boss", "x", "x.html", b"<script>1</script>")
        await self.login()
        self.assertEqual((await self.c.get(f"/api/files/chat/{fid}/live")).status, 404)


class PieceTests(unittest.TestCase):
    def test_paths_stay_inside(self):
        for bad in ("../x", "/etc/passwd", "a/../../b", "", "..\\x"):
            self.assertIsNone(inside(bad), bad)
            self.assertIsNone(server.safe(bad), bad)
        self.assertEqual(inside("css/./a.css"), "css/a.css")

    def test_what_opens_first(self):
        self.assertEqual(entry(["about.html", "index.html", "sub/index.html"]), "index.html")
        self.assertEqual(entry(["site/index.html", "site/a.css"]), "site/index.html")
        self.assertEqual(entry(["README.md", "logo.svg"]), "logo.svg")
        self.assertEqual(entry(["a.py", "b.py"]), "")

    def test_both_sides_make_the_same_key(self):
        self.assertEqual(Workshop("http://x", "s").key, gate.shared_key("s"))

    def test_only_real_files_come_back(self):
        with tempfile.TemporaryDirectory() as t:
            out = Path(t, "out")
            (out / "node_modules").mkdir(parents=True)
            (out / "node_modules" / "x.js").write_text("x")
            (out / "ok.txt").write_text("ok")
            (out / "link").symlink_to("/etc/passwd")
            (out / "dir").symlink_to("/etc")
            self.assertEqual([f["name"] for f in server.collect(out)[0]], ["ok.txt"])
            (out / "big").write_bytes(b"0" * (server.MAX_OUT + 1))
            files, wrong = server.collect(out)
            self.assertEqual(files, [])
            self.assertIn("too big", wrong)


class GateTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.seen = []

        async def claude(request):
            self.seen.append((request.path, dict(request.headers)))
            return web.Response(text="hello")

        async def job(request):
            async with ClientSession() as http:  # the workshop calls Claude while it works
                async with http.post(self.shop_side.make_url("/v1/messages?beta=true"), json={}, headers={"Authorization": "Bearer at-the-gate", "Cookie": "x=1"}) as r:
                    return web.json_response({"claude": await r.text(), "status": r.status})
        up, work = web.Application(), web.Application()
        up.router.add_route("*", "/{x:.*}", claude)
        work.router.add_post("/run", job)
        self.up, self.work = TestServer(up), TestServer(work)
        await self.up.start_server()
        await self.work.start_server()
        self.gate = gate.Gate("claude-cli", "real-token", str(self.work.make_url("")), str(self.up.make_url("")))
        self.office_side, self.shop_side = TestClient(TestServer(self.gate.office())), TestClient(TestServer(self.gate.claude()))
        await self.office_side.start_server()
        await self.shop_side.start_server()
        for x in (self.office_side, self.shop_side, self.up, self.work):
            self.addAsyncCleanup(x.close)

    async def test_the_token_is_put_on_at_the_gate(self):
        r = await Workshop(str(self.office_side.make_url("")), "real-token").run({"prompt": "x"})
        self.assertEqual(r, {"claude": "hello", "status": 200})
        path, headers = self.seen[0]
        self.assertEqual((path, headers["Authorization"]), ("/v1/messages", "Bearer real-token"))
        self.assertNotIn("Cookie", headers)

    async def test_nothing_else_gets_through(self):
        self.assertEqual((await self.shop_side.post("/v1/messages", json={})).status, 403)  # no job is running
        self.gate.running = 1
        for path in ("/v1/files", "/v1/organizations", "/run", "/api/oauth/profile"):
            self.assertIn((await self.shop_side.post(path, json={})).status, (404, 405), path)
        self.assertEqual((await self.office_side.post("/run", json={}, headers={"X-Key": "wrong"})).status, 403)
        self.assertEqual(self.seen, [])

    async def test_a_wrong_token_or_no_gate_is_an_error_in_words(self):
        with self.assertRaises(WorkshopError):
            await Workshop(str(self.office_side.make_url("")), "other").run({})
        with self.assertRaises(WorkshopError):
            await Workshop("http://127.0.0.1:1", "x").run({})


del _Web  # or its tests would run once more under this name


if __name__ == "__main__":
    unittest.main()
