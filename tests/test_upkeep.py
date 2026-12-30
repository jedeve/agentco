"""Outdated and double memories are put right, and only when code agrees."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_world import at, make, run  # noqa: E402


def world(changes=(), **kw):
    return make(reply=json.dumps({"changes": list(changes)}), memory_enabled=True, **kw)


def add(w, who, *texts, importance=2):
    out = []
    for t in texts:
        w.clock[0] += 60
        w.state.add_memory(who, t, importance, w.now())
        out.append(w.state.memories(who, 1)[0]["id"])
    return out


class UpkeepTests(unittest.TestCase):
    def texts(self, w, who="*"):
        return [r["text"] for r in reversed(w.state.memories(who, 100))]

    def check(self, w, llm, changes, who="*"):
        llm.reply = json.dumps({"changes": changes})
        return run(w.upkeep.check(who))

    def test_merge_keeps_the_newest_place_and_can_be_undone(self):
        w, _, llm = world()
        a, b, c = add(w, "*", "The slot in January is tentative.", "The cat sleeps in the lobby.", "The January slot is firm now.")
        self.assertEqual(self.check(w, llm, [{"do": "merge", "ids": [a, c], "text": "The January slot is firm.", "importance": 3}]), 1)
        self.assertEqual(self.texts(w), ["The cat sleeps in the lobby.", "The January slot is firm."])
        self.assertEqual(w.state.memory(c)["importance"], 3)
        self.assertEqual(llm.calls[0][0], "claude-opus-5-5")
        shown = w.state.happened(1)[0]
        self.assertEqual(shown["kind"], "memory")
        self.assertIn("undo 1", shown["detail"])
        self.assertIn("Undone", w.upkeep.undo(1))
        self.assertEqual(self.texts(w), ["The slot in January is tentative.", "The cat sleeps in the lobby.", "The January slot is firm now."])
        self.assertIn("already", w.upkeep.undo(1))
        self.assertEqual(self.check(w, llm, [{"do": "merge", "ids": [a, c], "text": "The January slot is firm.", "importance": 3}]), 0)  # you put it back

    def test_a_merge_may_not_invent_anything(self):
        w, _, llm = world()
        a, b = add(w, "nova", "The slot in January is tentative.", "The January slot is firm now.")
        for text in ("The January slot is firm: 19 January.", "Teo says the January slot is firm.", "January slot cancelled because engine exploded yesterday evening.", ""):
            self.assertEqual(self.check(w, llm, [{"do": "merge", "ids": [a, b], "text": text}], "nova"), 0, text)
        self.assertEqual(len(self.texts(w, "nova")), 2)

    def test_drop_needs_something_newer_or_a_fact(self):
        w, _, llm = world()
        a, b, c, d = add(w, "nova", "I report to Vera.", "The stand is down.", "The stand works again.", "Bishop is annoying.")
        for because in ("", "#999", f"#{a}", "F999", "F0"):
            self.assertEqual(self.check(w, llm, [{"do": "drop", "ids": [b], "because": because}], "nova"), 0, because)
        self.assertEqual(self.check(w, llm, [{"do": "drop", "ids": [b], "because": f"#{c}"}, {"do": "drop", "ids": [c], "because": f"#{d}"},
                                             {"do": "drop", "ids": [a], "because": "F1"}], "nova"), 2)  # what proves something stays
        self.assertEqual(self.texts(w, "nova"), ["The stand works again.", "Bishop is annoying."])

    def test_pinned_and_other_peoples_are_left_alone_and_there_is_a_limit(self):
        w, _, llm = world()
        mine = add(w, "nova", *(f"Old thing {chr(97 + i)}." for i in range(10)))
        other = add(w, "teo", "Something of Teo.")[0]
        w.state.pin_memory(mine[0], True)
        drop = [{"do": "drop", "ids": [i], "because": f"#{mine[-1]}"} for i in [mine[0], other, *mine[1:-1]]]
        self.assertEqual(self.check(w, llm, drop, "nova"), 3)  # 40% of 9
        self.assertIsNotNone(w.state.memory(mine[0]))
        self.assertIsNotNone(w.state.memory(other))

    def test_rate(self):
        w, _, llm = world()
        a = add(w, "*", "There is a cat.")[0]
        self.assertEqual(self.check(w, llm, [{"do": "rate", "id": a, "importance": 1}, {"do": "rate", "id": a, "importance": 3}]), 1)
        self.assertEqual(w.state.memory(a)["importance"], 1)

    def test_nonsense_and_failures(self):
        w, _, llm = world()
        add(w, "*", "One.", "Two.", "Three.")
        self.assertEqual(self.check(w, llm, ["x", {}, {"do": "drop"}, {"do": "rate", "id": None, "importance": "a"}, {"do": "merge", "ids": "x"}]), 0)
        llm.reply = "Sorry, no."
        w.state.put("memcheck_seen", "{}")
        self.assertIn("stopped", run(w.upkeep.run()))
        self.assertEqual(w.upkeep.due(), ["*"])  # another chance next time

    def test_a_dropped_promise_is_closed(self):
        w, _, llm = world(calendar_enabled=True)
        a, ch = w.s.agent("dana"), w.s.channel("dm-dana")
        before = add(w, "dana", "The boss asked about the budget.")[0]
        w.clock[0] += 60
        p = w.cal.add_promise(a, ch, "17:00", "the budget headroom")
        self.assertIsNotNone(p)
        w.clock[0] += 60
        after = add(w, "dana", "The boss no longer needs the headroom.")[0]
        self.assertEqual(self.check(w, llm, [{"do": "close", "promise": "P1", "because": f"#{before}"}], "dana"), 0)
        self.assertEqual(self.check(w, llm, [{"do": "close", "promise": "P1", "because": f"#{after}"}], "dana"), 1)
        self.assertEqual(w.cal.promises("dana"), [])
        w.upkeep.undo(1)
        self.assertEqual(len(w.cal.promises("dana")), 1)

    def test_only_what_that_person_can_know(self):
        w, _, _ = world(calendar_enabled=True)
        w.cal.add_promise(w.s.agent("dana"), w.s.channel("dm-dana"), "17:00", "the secret salaries")
        e = w.cal.promises("dana")[0]
        w.cal._update({**e, "status": "done"})
        self.assertIn("secret salaries", str(w.upkeep.facts("dana")))
        for who in ("nova", "*"):
            self.assertNotIn("secret salaries", str(w.upkeep.facts(who)))

    def test_once_a_day_after_work(self):
        w, _, llm = world()
        add(w, "*", "One.", "Two.", "Three.")

        async def tick():
            w.upkeep.step()
            await w.drain()
        run(tick())
        self.assertEqual(llm.calls, [])  # the first time it waits for the evening
        w.clock[0] = at(2026, 12, 29, 17, 30)
        run(tick())
        self.assertEqual(llm.calls, [])
        w.clock[0] = at(2026, 12, 29, 19, 30)
        run(tick())
        run(tick())
        self.assertEqual(len(llm.calls), 1)
        w.clock[0] = at(2026, 12, 30, 19, 30)
        run(tick())
        self.assertEqual(len(llm.calls), 1)  # nothing new

    def test_twice_a_day_or_never(self):
        for n, calls in ((2, 1), (0, 0)):
            w, _, llm = world(memory_checks_per_day=n)
            w.state.put("memcheck_slot", "1")
            w.clock[0] = at(2026, 12, 29, 14)
            add(w, "*", "One.", "Two.", "Three.")

            async def tick():
                w.upkeep.step()
                await w.drain()
            run(tick())
            self.assertEqual(len(llm.calls), calls)

    def test_a_new_note_replaces_the_old_one_at_once(self):
        w, _, llm = world()
        old, cat = add(w, "*", "The January slot is tentative.", "The cat sleeps in the lobby.", importance=3)
        teo = add(w, "teo", "The January slot worries me.")[0]
        ch = w.s.channel("engineering")
        w.state.add_message(ch.id, "player", "Boss", "", "The slot is firm.", False, ts=w.now())
        w.state.add_message(ch.id, "nova", "Nova", "", "Great.", True, ts=w.now())
        llm.reply = json.dumps([{"who": "all", "note": "The January slot is firm.", "importance": 1, "replaces": [old, cat, teo]}])
        run(w.reflect(ch))
        self.assertIn(f"#{old} The January slot is tentative.", llm.calls[-1][2])
        self.assertEqual(self.texts(w), ["The cat sleeps in the lobby.", "The January slot is firm."])  # not the unrelated one
        self.assertEqual(w.state.memories("*", 1)[0]["importance"], 3)
        self.assertIsNotNone(w.state.memory(teo))
        w.upkeep.undo(1)
        self.assertIn("The January slot is tentative.", self.texts(w))

    def test_an_event_that_solves_something(self):
        w, _, llm = world()
        old = add(w, "*", "The permit for the slot is still waiting.")[0]
        llm.reply = json.dumps({"channel": "engineering", "reporter": "nova", "text": "The permit for the slot came in.", "effects": {}, "replaces": [old]})
        run(w.fire_event())
        self.assertEqual(self.texts(w), ["The permit for the slot came in."])


if __name__ == "__main__":
    unittest.main()
