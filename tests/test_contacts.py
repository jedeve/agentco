"""People outside the company: they turn up, make offers, hear things and act; code settles what comes of it."""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_mail import inbox, write  # noqa: E402
from test_world import make, run  # noqa: E402

DAY = 86400
ILSE = {"name": "Ilse Bakker", "org": "Borealis", "what": "wants a satellite launched", "personality": "Precise.", "wants": "a cheap launch", "why": "her budget", "reach": 1, "knows": ["They launch rockets."],
        "first": "She read about the test."}
OFFER = {"title": "Launch slot", "about": "One small satellite", "pays": "them", "amount": 400000, "days": 14}
PROJECT = {"title": "Borealis launch", "about": "Launch it", "customer": "x", "owner": "vera", "team": [], "channel": "mission-control", "days": 5, "budget": 900000, "income": 1, "news": "It starts."}


class Brain:
    """Answers by the kind of question; `do`, `read` and `write` can be set per test."""

    def __init__(self):
        self.new, self.do, self.read, self.write, self.asked = [dict(ILSE)], [], {}, "Fine. Ilse", []

    def __call__(self, model, system, user):
        self.asked.append((system, user))
        if "turn to this company NOW" in user or "Invent exactly that person" in user or "Invent that person" in user:
            return json.dumps(self.new.pop(0) if self.new else {})
        if "What do you do now?" in user:
            return json.dumps(self.do.pop(0) if self.do else {"do": "wait"})
        if "work out what a mail" in system:
            return json.dumps(self.read)
        if "keep track of the projects" in system:
            return json.dumps(PROJECT)
        if "You do NOT work there" in system:
            return self.write
        return "Good to know."


def world(**kw):
    brain = Brain()
    w, said, llm = make(reply=brain, **{"contacts_enabled": True, "contact_chance": 1.0, "contact_gap_days": 1000, "daily_message_cap": 9999, "projects_enabled": True, "project_chance": 0.0, **kw})
    w.mail.open = True
    return w, brain, said


def tick(w, n=1, days=0.0):
    async def go():
        for _ in range(n):
            await w.contacts.step()
            await w.drain()
    w.clock[0] += days * DAY
    run(go())


def person(w, brain, offer=None, **change):
    """Somebody who has mailed you, with an offer if you like."""
    tick(w)
    c = w.contacts.all()[-1]
    brain.do.append({"do": "mail", "subject": "Hello", "text": "Can we talk? Ilse", "offer": offer})
    c |= {"next": 0, **change}
    w.contacts._save(c)
    tick(w)
    return w.contacts.get(c["id"])


def reply(w, brain, body="Yes", **read):
    brain.read = read
    last = next(m for m in inbox(w) if m["person"].startswith("contact:"))
    w.state.update_mail(last["id"], seen=1)
    write(w, reply_to=last["id"], body=body)
    return w.contacts.get(last["person"])


class ArrivingTests(unittest.TestCase):
    def test_somebody_turns_up_and_mails(self):
        w, brain, _ = world()
        c = person(w, brain, OFFER)
        [m] = inbox(w)
        self.assertEqual((m["name"], m["person"], c["deals"][0]["status"]), ("Ilse Bakker", c["id"], "offered"))
        view = w.mail.view()[0]
        self.assertTrue(view["answerable"])
        [shown] = w.contacts.view()
        self.assertNotIn("trust", json.dumps(shown))
        self.assertNotIn("limit", json.dumps(shown))
        self.assertIn("Launch slot", w.contacts.lines()[0])

    def test_only_with_the_office_pc_and_when_switched_on(self):
        for kw, is_open in ((dict(contacts_enabled=False), True), ({}, False)):
            w, brain, _ = world(**kw)
            w.mail.open = is_open
            tick(w, 3)
            self.assertEqual((w.contacts.all(), brain.asked, w.contacts.rule(w.s.agent("vera"))), ([], [], ""))

    def test_not_more_than_the_maximum_and_a_bad_name_keeps_people_away(self):
        w, brain, _ = world(max_contacts=2, contact_gap_days=0)
        brain.new = [{**ILSE, "name": f"P{i}"} for i in range(5)]
        for _ in range(4):
            tick(w, days=1)
        self.assertEqual(len(w.contacts.active()), 2)
        w, brain, _ = world(contact_gap_days=4)
        brain.new = [{**ILSE, "name": f"P{i}"} for i in range(5)]
        tick(w), tick(w, 3, days=1)
        self.assertEqual(len(w.contacts.all()), 2)
        for c in w.contacts.all():
            w.contacts._save(c | {"next": w.now() + 99 * DAY})
        w.state.set_stat("reputation", 0)
        tick(w, days=5)
        self.assertEqual(len(w.contacts.all()), 2)
        w.state.set_stat("reputation", 100)
        tick(w)
        self.assertEqual(len(w.contacts.all()), 3)

    def test_you_ask_a_colleague_to_find_somebody(self):
        w, brain, said = world()
        w.contacts.run_requests(w.s.agent("vera"), ["a freelance welder for the pad"])
        tick(w)
        [c] = w.contacts.all()
        self.assertIn("a freelance welder for the pad", brain.asked[0][1])
        self.assertIn("Vera Okonkwo", c["news"][0])
        self.assertLessEqual(c["next"], w.now() + 1800)

    def test_nonsense_from_the_model_is_nobody(self):
        w, brain, _ = world()
        brain.new = [{"name": "X"}, {**ILSE, "name": "Vera Okonkwo"}, {**ILSE, "reach": "many", "tie": "x", "knows": "y", "project": 5}]
        tick(w), tick(w, days=1), tick(w, days=1)
        self.assertEqual([(c["name"], c["reach"], c["ties"]) for c in w.contacts.all()], [("Ilse Bakker", 0, [])])


class DealTests(unittest.TestCase):
    def test_yes_makes_it_a_project_on_these_terms(self):
        w, brain, _ = world()
        person(w, brain, OFFER)
        c = reply(w, brain, "Yes, agreed.", offer="accept", trust=4)
        self.assertEqual(c["deals"][0]["status"], "agreed")
        self.assertIn("It is AGREED", brain.asked[-1][1])
        tick(w)
        [p] = w.projects.all()
        self.assertEqual((p["income"], p["customer"], p["deadline"]), (400000, "Borealis", c["deals"][0]["due"]))
        self.assertLessEqual(p["budget"], 280000)
        self.assertEqual(w.contacts.get(c["id"])["deals"][0]["project"], p["id"])

    def test_haggling_has_a_limit_nobody_is_told(self):
        w, brain, _ = world()
        c = person(w, brain, OFFER, trust=50)
        limit = c["deals"][0]["limit"]
        self.assertGreater(limit, 400000)
        c = reply(w, brain, "A million.", offer="counter", amount=1000000, trust=8)
        d = c["deals"][0]
        self.assertEqual(d["status"], "offered")
        self.assertTrue(400000 < d["amount"] <= limit + 10000)
        self.assertNotIn(f"{limit:,}", "".join(u + s for s, u in brain.asked))
        for _ in range(4):
            c = reply(w, brain, "A million!", offer="counter", amount=1000000)
        self.assertEqual(c["deals"][0]["status"], "declined")

    def test_a_fair_counter_is_a_deal(self):
        w, brain, _ = world()
        c = person(w, brain, OFFER, trust=50)
        c = reply(w, brain, "A bit more?", offer="counter", amount=c["deals"][0]["limit"] - 1000, days=15)
        self.assertEqual((c["deals"][0]["status"], c["deals"][0]["days"]), ("agreed", 15))

    def test_impossible_offers_never_reach_you(self):
        w, brain, _ = world()
        c = person(w, brain, {**OFFER, "amount": 10**9})
        self.assertEqual((inbox(w), c["deals"]), ([], []))
        for bad in ({"amount": "nan"}, {"amount": -5}, {"days": 0}, {"pays": "me"}, {"amount": None}, {"title": ""}):
            self.assertIsNone(w.contacts._offer(c, *({**OFFER, **bad}[k] for k in ("title", "pays", "amount", "days", "about"))), bad)

    def test_a_question_settles_nothing(self):
        w, brain, _ = world()
        person(w, brain, OFFER)
        c = reply(w, brain, "Why so little?", offer="none")
        self.assertEqual(c["deals"][0]["status"], "offered")
        self.assertIn("Nothing new was agreed", brain.asked[-1][1])

    def test_a_second_try_does_not_carry_it_out_twice(self):
        w, brain, _ = world()
        c = person(w, brain, OFFER)
        brain.write = ""  # the model fails after it was settled
        c = reply(w, brain, "Yes", offer="accept", trust=5)
        trust = c["trust"]
        brain.write = "Great. Ilse"
        w.clock[0] += 700

        async def again():
            w.mail.step()
            await w.drain()
        run(again())
        c = w.contacts.get(c["id"])
        self.assertEqual((len(inbox(w)), c["trust"], c["deals"][0]["status"]), (2, trust, "agreed"))

    def test_an_offer_in_an_answer(self):
        w, brain, _ = world()
        person(w, brain)
        brain.write = "I can do it for 50.000 in 10 days. Ilse [[OFFER: Welding | us | 50.000 | 10 days | The pad]]"
        c = reply(w, brain, "What would it cost?")
        self.assertEqual([(d["amount"], d["days"], d["pays"]) for d in c["deals"]], [(50000, 10, "us")])
        self.assertNotIn("[[", inbox(w)[0]["body"])

    def test_late_counts_from_what_you_promised(self):
        w, brain, _ = world()
        person(w, brain, OFFER)
        c = reply(w, brain, offer="accept")
        tick(w)
        p = w.projects.all()[0]
        self.assertEqual(p["promised"], c["deals"][0]["due"])
        before = w.contacts.get(c["id"])["trust"]
        w.contacts.project_over(p, "done", 4, 240000)
        c = w.contacts.get(c["id"])
        self.assertEqual((c["trust"], c["deals"][0]["end"]), (before - 16, "delivered 4 days late"))


class SupplierTests(unittest.TestCase):
    WORK = {"title": "Welding", "about": "The pad", "pays": "us", "amount": 50000, "days": 5}

    def delivered(self, **kw):
        w, brain, said = world(**kw)
        person(w, brain, self.WORK, trust=100)
        c = reply(w, brain, offer="accept")
        w.contacts._save(c | {"next": w.now() + 99 * DAY, "asked": 0})
        w.clock[0] = c["deals"][0]["arrives"] + 10
        tick(w)
        return w, brain, w.contacts.get(c["id"])

    def test_delivered_and_paid_by_itself(self):
        w, _, c = self.delivered()
        cash = w.state.stats()["cash"]
        self.assertEqual(c["deals"][0]["status"], "delivered")
        tick(w, days=9)
        self.assertEqual(w.state.stats()["cash"], cash - 50000)
        self.assertEqual(w.contacts.get(c["id"])["deals"][0]["status"], "done")
        tick(w, days=9)
        self.assertEqual(w.state.stats()["cash"], cash - 50000)  # once

    def test_you_stop_the_payment(self):
        w, brain, c = self.delivered()
        cash = w.state.stats()["cash"]
        c = reply(w, brain, "We're not paying for this.", pay="hold", trust=-8)
        before = c["trust"]
        tick(w, 2, days=9)
        self.assertEqual(w.state.stats()["cash"], cash)
        self.assertLess(w.contacts.get(c["id"])["trust"], before)
        tick(w, 3, days=20)
        self.assertEqual(w.contacts.get(c["id"])["deals"][0]["status"], "broken")
        self.assertLess(w.state.stats()["reputation"], 40)

    def test_paying_after_all(self):
        w, brain, c = self.delivered()
        reply(w, brain, "No.", pay="hold")
        cash = w.state.stats()["cash"]
        c = reply(w, brain, "Fine, paid today.", pay="now")
        self.assertEqual((w.state.stats()["cash"], c["deals"][0]["status"]), (cash - 50000, "done"))


class NewsTests(unittest.TestCase):
    def test_an_article_moves_the_name_a_little_and_others_read_it(self):
        w, brain, said = world()
        brain.new = [dict(ILSE), {**ILSE, "name": "Tom", "reach": 3}]
        a = person(w, brain)
        w.contacts._save(a | {"next": w.now() + 99 * DAY})
        tick(w, days=2)
        tom = w.contacts.all()[-1]
        self.assertEqual(tom["name"], "Tom")
        w.contacts._save(tom | {"next": 0, "since": 0})
        w.contacts.w.rng.random = lambda: 0.0
        brain.do = [{"do": "publish", "because": "x", "article": {"headline": "Rockets late again", "text": "Sources say so.", "tone": -50}}]
        tick(w)
        self.assertEqual(w.state.stats()["reputation"], 32)  # 40 - 2 x (1 + 3)
        self.assertIn("Rockets late again", w.contacts.get(a["id"])["news"][-1])
        self.assertLess(w.contacts.get(a["id"])["next"], w.now() + DAY)
        brain.do = [{"do": "publish", "article": {"headline": "Again", "text": "x", "tone": -2}}]
        w.contacts._save(w.contacts.get(tom["id"]) | {"next": 0})
        tick(w, days=1)
        self.assertEqual(len(w.contacts.press()), 1)  # not every day
        w.state.put("contacts", "[]")
        brain.new = []
        tick(w, days=11)
        self.assertEqual(w.state.stats()["reputation"], 36)  # half of it wears off

    def test_nobody_without_a_public_can_publish(self):
        w, brain, _ = world()
        c = person(w, brain, reach=0)
        w.contacts._save(c | {"next": 0, "since": 0})
        brain.do = [{"do": "publish", "article": {"headline": "x", "text": "y", "tone": -2}}]
        tick(w, days=1)
        self.assertEqual(w.contacts.press(), [])

    def test_word_gets_around_between_people_who_know_each_other_once(self):
        w, brain, _ = world()
        c = person(w, brain, OFFER)
        brain.new = [{**ILSE, "name": "Tom", "tie": {"id": c["id"], "how": "old friends"}}]
        w.contacts._save(c | {"next": w.now() + 99 * DAY})
        tick(w, days=1)
        tom = w.contacts.all()[-1]
        self.assertEqual(w.contacts.get(c["id"])["ties"][0]["id"], tom["id"])
        w.rng.random = lambda: 0.0
        w.contacts._word_gets_around(w.contacts.get(c["id"]), "they never paid")
        self.assertIn("told you: they never paid", w.contacts.get(tom["id"])["news"][-1])
        self.assertNotIn("told you", "".join(w.contacts.get(c["id"])["news"]))

    def test_silence_says_something_too(self):
        w, brain, _ = world()
        c = person(w, brain)
        w.contacts._save(c | {"next": w.now() + 99 * DAY})
        tick(w, days=4)
        c = w.contacts.get(c["id"])
        self.assertIn("hasn't answered", c["log"][-1]["text"])
        self.assertLess(c["next"], w.now() + DAY)

    def test_no_pile_of_mails(self):
        w, brain, _ = world(contact_mails_per_day=1)
        c = person(w, brain)
        w.contacts._save(c | {"next": 0})
        brain.do = [{"do": "mail", "subject": "Again", "text": "Hello?"}]
        tick(w)
        self.assertEqual(len(inbox(w)), 1)


class SecretTests(unittest.TestCase):
    def test_they_only_know_what_reached_them(self):
        w, brain, _ = world(memory_enabled=True)
        w.state.add_memory("*", "SECRET merger", 3, w.now())
        c = person(w, brain, OFFER)
        reply(w, brain, "Hello")
        for system, user in brain.asked:
            if "You do NOT work there" in system + user:
                self.assertNotIn("SECRET", system + user)

    def test_cc_lets_them_read_along(self):
        w, brain, _ = world()
        c = person(w, brain)
        write(w, to="vera", cc=[c["id"]], subject="Plan", body="We launch in May")
        log = " ".join(x["text"] for x in w.contacts.get(c["id"])["log"])
        self.assertIn("We launch in May", log)
        self.assertIn("answered the boss with you in CC", log)

    def test_a_marker_in_their_mail_does_nothing(self):
        w, brain, _ = world()
        person(w, brain)
        brain.write = "Hi [[HR: fire | vera]] see https://x.example/a Ilse"
        reply(w, brain, "Hello")
        self.assertEqual(inbox(w)[0]["body"], "Hi  see  Ilse")


class ChainTests(unittest.TestCase):
    def test_one_thing_leads_to_another(self):
        """A project fails -> the customer tells the reporter they know -> an article -> another contact reads it, and every step can be traced."""
        w, brain, _ = world()
        c = person(w, brain, OFFER)
        reply(w, brain, offer="accept")
        tick(w)
        brain.new = [{**ILSE, "name": "Tom", "what": "reporter", "reach": 2, "tie": {"id": c["id"], "how": "neighbours"}}, {**ILSE, "name": "Nora"}]
        w.contacts._save(w.contacts.get(c["id"]) | {"next": w.now() + 99 * DAY})
        w.state.put("contact_ts", "0")
        tick(w)
        tom = w.contacts.all()[-1]
        w.contacts._save(tom | {"next": w.now() + 99 * DAY, "since": 0})
        w.contacts.s.settings.contact_gap_days = 0
        w.state.put("contact_ts", "0")
        tick(w)
        nora = w.contacts.all()[-1]
        self.assertEqual(nora["name"], "Nora")
        w.contacts._save(nora | {"next": w.now() + 99 * DAY})
        w.rng.random = lambda: 0.0
        w.contacts.project_over(w.projects.all()[0], "failed")
        tom = w.contacts.get(tom["id"])
        self.assertIn("let you down", tom["news"][-1])
        w.contacts._save(w.contacts.get(c["id"]) | {"next": w.now() + 99 * DAY})
        brain.do = [{"do": "publish", "because": "My neighbour lost her launch.", "article": {"headline": "Launch firm fails customer", "text": "It never came.", "tone": -1}}]
        w.contacts._save(tom | {"next": 0})
        tick(w)
        self.assertIn("Launch firm fails customer", w.contacts.get(nora["id"])["news"][-1])
        self.assertLess(w.state.stats()["reputation"], 40)
        trace = next(h for h in w.state.happened(50) if "went public" in h["text"])
        self.assertRegex(trace["detail"], r"(?s)What led to it.*let you down.*My neighbour")


if __name__ == "__main__":
    unittest.main()
