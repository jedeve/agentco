"""You are away: the automatic reply, the colleague who takes over, and your own days off in the right place."""
import json
import sys
import unittest
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine.scenario import PLAYER  # noqa: E402
from test_contacts import DAY, OFFER, Brain, person, reply, tick, world  # noqa: E402
from test_leave import world as leave_world  # noqa: E402
from test_mail import inbox  # noqa: E402


def iso(w, days):
    return (w.local_now().date() + timedelta(days=days)).isoformat()


class Colleague(Brain):
    """`cover`: what the stand-in writes."""
    cover, report = {"text": "I stand in. Vera", "offer": "none"}, {"subject": "Welcome back", "text": "Ilse wrote. Vera"}

    def __call__(self, model, system, user):
        if "You answer mail from outside the company for them" in user:
            self.asked.append((system, user))
            return json.dumps(self.cover)
        if "was away and is back" in user:
            self.asked.append((system, user))
            return json.dumps(self.report)
        return super().__call__(model, system, user)


def office(**kw):
    w, old, said = world(**kw)
    brain = Colleague()
    w.llm.reply = brain
    return w, brain


class AwayTests(unittest.TestCase):
    def test_colleague_takes_over_and_the_offer_waits(self):
        w, brain = office()
        c = person(w, brain, OFFER)
        w.away.set(iso(w, 20), who="vera")
        tick(w)
        c = w.contacts.get(c["id"])
        m = inbox(w)[0]
        self.assertEqual((m["person"], json.loads(m["to_ids"]), json.loads(m["cc_ids"])), ("vera", [c["id"]], [PLAYER]))
        self.assertIn("may NOT decide", brain.asked[-1][1])
        self.assertEqual((c["deals"][0]["status"], c["asked"]), ("offered", 0.0))
        log = " ".join(x["text"] for x in c["log"])
        self.assertIn("automatic reply", log)
        self.assertIn("answered for the boss: I stand in", log)
        trust, n = c["trust"], len(inbox(w))
        w.contacts._save(c | {"next": w.now() + 99 * DAY})
        tick(w, 3, days=14)  # longer than offers last
        c = w.contacts.get(c["id"])
        self.assertEqual((c["deals"][0]["status"], c["trust"], len(inbox(w))), ("offered", trust, n))
        self.assertIn("is away", w.system_prompt(w.s.agent("teo")))
        self.assertIn("You stand in", w.system_prompt(w.s.agent("vera")))

    def test_only_with_your_leave_they_decide(self):
        for allowed, status in ((False, "offered"), (True, "agreed")):
            w, brain = office()
            c = person(w, brain, OFFER)
            brain.cover = {"text": "Agreed. Vera", "offer": "accept"}
            w.away.set(iso(w, 5), who="vera", decide=allowed)
            tick(w)
            self.assertEqual(w.contacts.get(c["id"])["deals"][0]["status"], status)
            if allowed:
                self.assertIn("AGREED", " ".join(x["text"] for x in w.contacts.get(c["id"])["log"]))

    def test_without_anybody_they_get_your_message_and_wait(self):
        w, brain = office()
        c = person(w, brain, OFFER)
        w.away.set(iso(w, 12), "Back soon!")
        n = len(inbox(w))
        w.contacts._save(w.contacts.get(c["id"]) | {"next": w.now() + 99 * DAY})
        tick(w), tick(w, 2, days=7)
        c = w.contacts.get(c["id"])
        self.assertEqual((len(inbox(w)), sum("Back soon!" in x["text"] for x in c["log"])), (n, 1))
        self.assertFalse(any("hasn't answered" in x["text"] for x in c["log"]))
        tick(w, days=7)  # back: from now on silence counts again
        self.assertIsNone(w.away.view())
        self.assertFalse(any("hasn't answered" in x["text"] for x in w.contacts.get(c["id"])["log"]))
        tick(w, days=4)
        self.assertTrue(any("hasn't answered" in x["text"] for x in w.contacts.get(c["id"])["log"]))

    def test_you_answered_yourself(self):
        w, brain = office()
        person(w, brain, OFFER)
        reply(w, brain, "Let me think.")
        w.away.set(iso(w, 5), who="vera")
        tick(w, 2)
        self.assertFalse(any(m["person"] == "vera" for m in inbox(w)))

    def test_back_again_with_a_report_once(self):
        w, brain = office()
        person(w, brain, OFFER)
        w.away.set(iso(w, 5), who="vera")
        tick(w)
        w.away.off()
        tick(w, 3)
        self.assertEqual([m["subject"] for m in inbox(w)].count("Welcome back"), 1)
        self.assertIn("I stand in", next(u for _, u in brain.asked if "was away and is back" in u))

    def test_ahead_of_time(self):
        w, brain = office()
        person(w, brain, OFFER)
        w.away.set(iso(w, 9), who="vera", start=iso(w, 2))
        tick(w)
        self.assertIsNone(w.away.now())
        self.assertFalse(w.away.view()["on"])
        self.assertFalse(any(m["person"] == "vera" for m in inbox(w)))
        w.away.off()
        self.assertEqual(w.away.since(5), 5)

    def test_nonsense_is_refused(self):
        w, _ = office()
        for args in (("",), (iso(w, 0),), (iso(w, 200),), (iso(w, 5), "", "ghost"), (iso(w, 5), "", "", False, iso(w, 5)), (iso(w, 5), "", "", False, "x")):
            with self.assertRaises(ValueError):
                w.away.set(*args)
        self.assertIsNone(w.away.view())


class YourDayOffTests(unittest.TestCase):
    def test_a_date_somebody_wrote_down_becomes_your_time_off(self):
        w, _, _ = leave_world()
        dana, ch = w.s.agent("dana"), w.s.channels[0]
        w.cal.register(dana, ch, [("DATE", f"thursday | {w.s.player_name} out, day off")], boss=True)
        (row,) = w.leave.view()
        self.assertEqual((row["who"], row["first"], row["yours"]), (PLAYER, "2026-12-31", True))
        self.assertFalse(any("day off" in e["title"] for e in w.cal.entries()))
        self.assertEqual(w.leave.coming(), {"start": "2026-12-31", "back": "2027-01-01"})

    def test_one_from_before_is_moved_too(self):
        w, _, _ = leave_world()
        w.cal.add_event(w.s.agent("dana"), None, "thursday", f"{w.s.player_name} out, day off", free=True)
        w.leave.turn()
        self.assertEqual([r["who"] for r in w.leave.view()], [PLAYER])

    def test_other_dates_stay(self):
        w, _, _ = leave_world()
        for title in (f"{w.s.player_name} signs off the launch", f"{w.s.player_name} decides on Vera's time off", "Office day off"):
            w.cal.add_event(w.s.agent("dana"), None, "thursday", title, free=True)
        w.leave.turn()
        self.assertEqual((w.leave.view(), len(w.cal.entries())), ([], 3))


if __name__ == "__main__":
    unittest.main()
