"""What you ask a supervisor is divided, done, and only comes back to you when it has to."""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine.debug import gist  # noqa: E402
from engine.lead import SYSTEM as LOOK  # noqa: E402
from engine.scenario import PLAYER  # noqa: E402
from engine.tasks import PLAN_SYSTEM, WORK_SYSTEM  # noqa: E402
from test_hr import go  # noqa: E402
from test_team_agents import grown  # noqa: E402

ORDER = "On it. [[TASK: new | Get the hot-fire test back on schedule | friday]]"


def world(plans=None, work=None, chat=ORDER, look=(), **kw):
    """plans: {supervisor: tasks}; work: called with the ids of the running tasks and the prompt."""
    w, said, llm = grown(tasks_enabled=True, **kw)
    w.s.settings.supervisors_decide = True
    w.private.step = lambda: None
    base = llm.reply
    plans = plans or {"nova": [("nova-lena", "Fix the valve", 0), ("nova-abel", "Update the plan", 1)]}

    def reply(model, system, user):
        if system == PLAN_SYSTEM:
            who = next(i for i in plans if f"SUPERVISOR\n{w.s.agent(i).name}," in user)
            return json.dumps({"title": "Hot-fire back on schedule", "days": 3, "tasks": [
                {"who": p, "title": t, "about": f"{t}, completely.", "days": d, "say": f"Can you do this: {t}?"} for p, t, d in plans[who]]})
        if system == WORK_SYSTEM:
            return json.dumps(work([t for t in w.tasks.all() if f"- {t['id']}: " in user], user))
        if system == LOOK:
            return json.dumps({"actions": list(look)})
        text = base(model, system, user)
        return chat if text == "Fine." and "The boss just spoke" in user else text
    llm.reply = reply
    return w, said, llm


def rounds(w, n=1):
    for _ in range(n):
        w.clock[0] += 4 * 3600
        t = w.local_now()
        if not 9 <= t.hour < 18 or t.weekday() > 4:
            w.clock[0] = w.cal.next_workday_start(w.now()).timestamp() + 60
        for _ in range(3):
            go(w, w.tasks.step())


def by_title(w, title):
    return next(t for t in w.tasks.all() if t["title"] == title)


def steady(points=50):
    return lambda tasks, user: {"updates": [{"id": t["id"], "progress": points, "text": f"Worked on {t['title']}."} for t in tasks if t["status"] == "active"]}


class TaskTests(unittest.TestCase):
    def test_an_order_is_divided_done_and_reported(self):
        w, said, llm = world(work=steady())
        go(w, w.on_boss_message("dm-nova", "Get the hot-fire back on schedule before Friday"))
        self.assertEqual(said, [("dm-nova", "nova", "On it.")])
        order = w.tasks.orders()[0]
        self.assertEqual((order["owner"], order["by"], order["status"]), ("nova", PLAYER, "new"))
        rounds(w)
        kids = w.tasks.kids(order)
        self.assertEqual([k["owner"] for k in kids], ["nova-lena", "nova-abel"])
        self.assertTrue(all(w.now() < k["due"] <= max(order["due"], w.now() + 86400) for k in kids))
        self.assertIn("Can you do this: Fix the valve?", [r["text"] for r in w.private.log(w.s.agent("nova"), w.s.agent("nova-lena"))])
        self.assertIn("Fix the valve", w.system_prompt(w.s.agent("nova-lena")))
        self.assertIn("Lena Brandt: Fix the valve", w.system_prompt(w.s.agent("nova")))
        del said[:]
        rounds(w, 3)
        self.assertEqual(w.tasks.orders(), [])
        self.assertEqual([ch for ch, _, _ in said], ["dm-nova"])  # you hear it once
        self.assertTrue(any("is finished: Hot-fire back on schedule" in u for _, _, u in llm.calls))
        self.assertIn("1 finished", w.tasks.record(w.s.agent("nova-lena")))
        log = [r["text"] for r in w.state.happened() if r["kind"] == "task"]
        self.assertTrue(any("divided it among Lena Brandt, Abel" in x for x in log))
        self.assertTrue(any("everything is finished" in x for x in log))

    def stuck(self, do, text="Use the spare one."):
        def work(tasks, user):
            out = {"updates": [], "decisions": []}
            for t in tasks:
                if t["status"] == "stuck":
                    out["decisions"].append({"id": t["id"], "do": do, "to": "nova-abel", "days": 2, "text": text})
                elif t["title"] == "Fix the valve":
                    first = not t["wishes"] and not any("Use" in x["text"] for x in t["log"])
                    out["updates"].append({"id": t["id"], "progress": 20, "text": "Opened it up.", "stuck": "The seal is missing." if first else ""})
            return out
        return work

    def test_a_supervisor_solves_it_without_you(self):
        for do, owner in (("help", "nova-lena"), ("give", "nova-abel"), ("more_time", "nova-lena")):
            w, said, _ = world(work=self.stuck(do))
            w.tasks.order(w.s.agent("nova"), "Repair the test stand", None, PLAYER)
            rounds(w, 2)
            valve = by_title(w, "Fix the valve")
            self.assertEqual((valve["status"], valve["problem"]), ("stuck", "The seal is missing."))
            rounds(w)
            valve = by_title(w, "Fix the valve")
            self.assertEqual((valve["status"], valve["owner"]), ("active", owner), do)
            self.assertEqual(said, [])

    def test_only_what_nobody_can_solve_reaches_you(self):
        w, said, llm = world(work=self.stuck("up", "Buy a new one or wait a week?"))
        w.tasks.order(w.s.agent("nova"), "Repair the test stand", None, PLAYER)
        rounds(w, 3)
        order = w.tasks.orders()[0]
        self.assertEqual((order["status"], order["problem"]), ("waiting", "Buy a new one or wait a week?"))
        self.assertEqual([x[:2] for x in said], [("dm-nova", "nova")])
        self.assertIn("(WAITS for the boss: Buy a new one", w.tasks.rule(w.s.agent("nova")))
        w.tasks.run_requests(w.s.agent("teo"), None, [f"stop | {order['id']}"])  # not his to decide
        w.tasks.run_requests(w.s.agent("nova"), None, [f"change | {order['id']} | Use the budget and buy one | none"])
        self.assertEqual({w.tasks.get(order["id"])["status"], by_title(w, "Fix the valve")["status"]}, {"active"})
        self.assertIn("buy one", by_title(w, "Fix the valve")["wishes"][0])

    def test_no_answer_from_you_and_they_go_on(self):
        w, _, _ = world(work=self.stuck("up", "Buy a new one or wait a week?"))
        w.tasks.order(w.s.agent("nova"), "Repair the test stand", None, PLAYER)
        rounds(w, 3)
        w.clock[0] += 25 * 3600
        w.tasks._tidy()
        self.assertEqual(w.tasks.orders()[0]["status"], "active")

    def test_it_goes_down_and_up_one_level_at_a_time(self):
        plans = {"vera": [("priya", "Test stand", 3)], "priya": [("priya-quint", "Fix the valve", 1)]}

        def work(tasks, user):
            if "SUPERVISOR: vera" in user:
                return {"decisions": [{"id": t["id"], "do": "help", "text": "Use the spare seal."} for t in tasks if t["status"] == "stuck"]}
            return self.stuck("up", "May we take the other seal?")(tasks, user)
        w, said, _ = world(plans=plans, work=work)
        w.tasks.order(w.s.agent("vera"), "Get testing going", None, PLAYER)
        rounds(w, 6)
        log = [r["text"] for r in reversed(w.state.happened()) if r["kind"] == "task"]
        order = [next(i for i, x in enumerate(log) if part in x) for part in ("stuck: The seal is missing", "asks Vera", "decided: Use the spare seal.")]
        self.assertEqual(order, sorted(order))  # Priya asked Vera, and you never heard of it
        self.assertEqual({x["status"] for x in w.tasks.all()}, {"active"})
        self.assertIn("Vera", by_title(w, "Fix the valve")["wishes"][0])
        self.assertEqual(said, [])

    def test_late_once_and_stop(self):
        w, said, llm = world(work=steady(1))
        w.tasks.order(w.s.agent("nova"), "Repair the test stand", w.now() + 86400, PLAYER)
        rounds(w, 9)
        self.assertEqual(sum("should have been finished" in u for _, _, u in llm.calls), 1)
        self.assertIn("LATE", w.tasks.text())
        w.tasks.run_requests(w.s.agent("nova"), None, [f"stop | {w.tasks.orders()[0]['id']}"])
        self.assertEqual({t["status"] for t in w.tasks.all()}, {"dropped"})
        self.assertIn("No work is running", w.tasks.text())

    def test_people_who_are_out_or_gone(self):
        w, _, _ = world(work=steady(20))
        w.tasks.order(w.s.agent("nova"), "Repair the test stand", None, PLAYER)
        rounds(w)
        w.state.put("absent:nova-lena", json.dumps({"reason": "sick", "since": w.now(), "until": w.now() + 40 * 3600, "days": 2}))
        rounds(w)
        self.assertEqual((by_title(w, "Fix the valve")["progress"], by_title(w, "Update the plan")["progress"]), (0, 20))

        async def fire():
            w.hr.lead.fire(w.s.agent("nova"), "nova-lena", "x", tell=False)
        go(w, fire())
        rounds(w)
        self.assertEqual(by_title(w, "Fix the valve")["owner"], "nova")

    def test_nonsense_from_the_model(self):
        for bad in ({"updates": "x", "decisions": 3}, {"updates": [None, {"id": "t99"}, {"id": "t2", "progress": "lots", "text": 4}]}, {}):
            w, said, _ = world(work=lambda *_: bad)
            w.tasks.order(w.s.agent("nova"), "Repair the test stand", None, PLAYER)
            rounds(w, 3)
            self.assertEqual((len(w.tasks.orders()), said), (1, []))
        w, _, _ = world(plans={"nova": [("nobody", "x", 0)]}, work=steady())  # divided among nobody: does it alone
        w.tasks.order(w.s.agent("nova"), "Repair the test stand", None, PLAYER)
        rounds(w, 4)
        self.assertEqual(w.tasks.orders(), [])

    def test_only_who_has_people_can_divide_work(self):
        w, _, _ = world()
        self.assertEqual(w.tasks.rule(w.s.agent("nova-lena")), "")
        self.assertIn("nobody to divide", w.tasks.order(w.s.agent("nova-lena"), "Do something", None, PLAYER))

    def test_a_supervisor_starts_something(self):
        w, said, _ = world(work=steady(), look=[{"do": "task", "what": "Tidy up the test logs", "days": 2}])
        for _ in range(3):
            go(w, w.hr.lead.look(w.s.agent("nova")))
        self.assertEqual([(t["owner"], t["by"]) for t in w.tasks.orders()], [("nova", "nova")])
        rounds(w, 4)
        self.assertEqual((w.tasks.orders(), said), ([], []))  # you didn't ask for it, so nobody reports it

    def test_old_orders_are_dropped_whole(self):
        w, _, _ = world()
        for i in range(60):
            t = w.tasks._new(f"o{i}", "x", "nova", PLAYER, None)
            k = [w.tasks._new("k", "x", "teo", "nova", None, t["id"], "done") for _ in range(3)]
            w.tasks._save(t | {"status": "done" if i else "active"}, *k)
        rows = w.tasks.all()
        self.assertLessEqual(len(rows), 150)
        self.assertIn("o0", [t["title"] for t in rows])
        self.assertTrue(all(not t["parent"] or w.tasks.get(t["parent"]) for t in rows))


class ReadableTests(unittest.TestCase):
    def test_gist(self):
        self.assertEqual(gist("PASS"), ("Had nothing to say.", True))
        self.assertEqual(gist('```json\n{"actions": []}\n```'), ("Nothing needed doing.", True))
        self.assertEqual(gist('{"updates": [{"id": "t1", "progress": 20, "text": "Opened it up."}]}'), ("Opened it up.", False))
        self.assertEqual(gist("Before four. [[PROMISE: 16:00 | x]]"), ("Before four.", False))
        self.assertEqual(gist("[[MEETING: now]]"), ("[[MEETING: now]]", False))
        self.assertEqual(gist("{broken"), ("{broken", False))

    def test_everything_leaves_a_line(self):
        w, _, _ = grown()
        w.apply_effects({"cash": -500}, "New seals")
        w.hr.lead.give_raise(w.s.agent("nova"), "Lena", 5)
        a, b = w.s.agent("vera"), w.s.agent("teo")
        w.llm.reply = lambda *_: json.dumps({"lines": [{"who": "vera", "text": "Coffee?"}, {"who": "teo", "text": "Sure."}], "remember": {}})
        go(w, w.private.talk(a, b))
        rows = {r["kind"]: r for r in w.state.happened()}
        self.assertIn("New seals", rows["money"]["text"])
        self.assertIn("raise of 5%", rows["team"]["text"])
        self.assertIn("Teo Lindqvist: Sure.", rows["talk"]["detail"])
        self.assertEqual(w.state.call(rows["talk"]["call"])["what"], "Two colleagues talk in private")


if __name__ == "__main__":
    unittest.main()
