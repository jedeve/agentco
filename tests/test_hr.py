import json
import random
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine.hr import HIRE_SYSTEM, REVIEW_SYSTEM, WELLBEING_SYSTEM  # noqa: E402
from engine.scenario import load_scenario  # noqa: E402
from engine.world import World  # noqa: E402
from test_world import TUESDAY_11, make, run  # noqa: E402

CANDIDATE = {
    "id": "Robin", "name": "Robin Vale", "role": "Data Analyst",
    "personality": "Methodical analyst who distrusts gut feelings and wants every launch decision backed by data, which will annoy Nova.",
    "voice": "Dry and numeric.", "quirks": ["quotes a percentage"], "reports_to": "marcus", "channels": ["finance", "nope", "boardroom"],
    "salary": 900000,  # absurd on purpose: must be clamped
}


def llm_for(review=None, wellbeing=None, candidate=CANDIDATE):
    def reply(model, system, user):
        if system == HIRE_SYSTEM:
            return json.dumps(candidate)
        if system == REVIEW_SYSTEM:
            return json.dumps(review or {"rating": 4, "strengths": "Reliable.", "improve": "Delegate more.", "recommendation": "none"})
        if system == WELLBEING_SYSTEM:
            return json.dumps(wellbeing or {"action": "none"})
        return "Noted."
    return reply


def hr_world(**kw):
    return make(reply=llm_for(**{k: kw.pop(k) for k in ("review", "wellbeing", "candidate") if k in kw}), **kw)


def drain(w):
    run(w.drain())


def go(w, coro):
    """Run a coroutine and let everything it scheduled (messages, announcements) finish before the loop closes."""
    async def f():
        r = await coro
        await w.drain()
        return r
    return run(f())


def shortlist(w, days=3):
    """Let the vacancy run its course: applications arrive and HR presents the shortlist."""
    w.clock[0] += days * 86400
    return go(w, w.hr.vac.step())


def first_day(w):
    """Everyone with an offer accepts it and starts."""
    for key in ("answer", "start"):
        w.clock[0] = max([w.clock[0], *(o[key] for o in w.hr.offers.all())])
        go(w, w.hr.offers.step())


def dec(w, pid, approve):
    async def f():
        r = w.hr.decide(pid, approve)
        await w.drain()
        return r
    return run(f())


class RosterTests(unittest.TestCase):
    def test_hr_person_has_a_dm_and_salaries_are_loaded(self):
        w, _, _ = hr_world()
        dana = w.s.agent("dana")
        self.assertTrue(dana.hr)
        self.assertIn("hr", dana.aliases())
        self.assertIsNotNone(w.s.channel("dm-dana"))
        self.assertEqual(w.s.agent("vera").salary, 175000)
        self.assertAlmostEqual(w.hr.monthly_payroll(), sum(a.salary for a in w.s.agents) / 12)

    def test_scenario_without_hr_is_untouched(self):
        w, _, _ = make("pirate_radio")
        self.assertFalse(w.hr.enabled)
        self.assertIn("no HR", go(w, w.hr.cmd_hire("a cook")))
        self.assertFalse(go(w, w.hr.step()))


class HiringTests(unittest.TestCase):
    def test_hire_needs_approval_then_persists(self):
        w, said, _ = hr_world()
        before = len(w.s.agents)
        go(w, w.hr.cmd_hire("a data analyst"))
        drain(w)
        self.assertEqual(w.state.pending_proposals(), [])  # first a vacancy, not a candidate
        self.assertEqual(len(w.hr.vac.open_ones()), 1)
        shortlist(w)
        (p,) = w.state.pending_proposals()
        self.assertEqual(p["kind"], "hire")
        self.assertEqual(len(w.s.agents), before)  # nothing happens before /approve
        self.assertTrue(any('has closed' in u for _, _, u in w.llm.calls))  # said by a person, in their own words
        self.assertFalse(any("/approve" in (t or "") or "Proposal #" in (t or "") for _, _, t in said))
        spec = json.loads(p["payload"])
        self.assertEqual(spec["id"], "robin")
        self.assertEqual(spec["channels"][:2], ["finance", "boardroom"])  # the invented 'nope' channel is dropped
        self.assertIn("watercooler", spec["channels"])  # everyone is in the company-wide channel
        paid = sorted(a.salary for a in w.s.agents)
        self.assertLessEqual(spec["salary"], paid[len(paid) // 2] * 2)  # the absurd ask was clamped

        called = []

        async def changed():
            called.append(1)

        w.roster_changed = changed
        self.assertIn("not accepted yet", dec(w, p["id"], True))
        self.assertIsNone(w.s.agent("robin"))  # only an offer went out
        first_day(w)
        robin = w.s.agent("robin")
        self.assertEqual(len(w.s.agents), before + 1)
        self.assertEqual(robin.rank, 2)  # reports to marcus
        self.assertIsNone(w.s.channel("dm-robin"))  # only if you open one
        self.assertIn("is open", go(w, w.chans.open_dm(robin)))
        self.assertTrue(called)  # the Discord side is told to open the channel
        self.assertTrue(any(a == "robin" for _, a, _ in said))  # the new hire introduces themself
        intro = [u for _, s, u in w.llm.calls if "You are Robin" in s][0]
        self.assertIn("Introduce yourself to the team", intro)
        self.assertIn("new Data Analyst and report to Marcus", intro)
        self.assertIn("already approved", dec(w, p["id"], True))

        # a restart: same database, fresh scenario
        w2 = World(load_scenario(ROOT / "scenarios/space_company"), w.state, w.llm, None, now=lambda: TUESDAY_11)
        self.assertEqual(w2.s.agent("robin").role, "Data Analyst")
        self.assertIsNotNone(w2.s.channel("dm-robin"))

    def test_unusable_candidates_are_rejected(self):
        for bad in ({**CANDIDATE, "id": "nova", "name": "Nova Smith"}, {**CANDIDATE, "personality": "short"}, {**CANDIDATE, "name": "R2D2"}):
            w, said, _ = hr_world(candidate=bad)
            go(w, w.hr.cmd_hire("analyst"))
            shortlist(w)
            self.assertEqual(w.state.pending_proposals(), [])
            self.assertEqual(w.hr.vac.open_ones(), [])
            self.assertTrue(any('Nobody applied' in u for _, _, u in w.llm.calls))  # said by a person, in their own words

    def test_staff_limit(self):
        w, _, _ = hr_world(max_staff=len(load_scenario(ROOT / "scenarios/space_company").agents))
        self.assertIn("limit", go(w, w.hr.cmd_hire("anyone")))

    def test_declining_changes_nothing(self):
        w, _, _ = hr_world()
        go(w, w.hr.cmd_hire("analyst"))
        shortlist(w)
        n = len(w.s.agents)
        pid = w.state.pending_proposals()[0]["id"]
        self.assertIn("Declined", dec(w, pid, False))
        self.assertEqual(len(w.s.agents), n)
        self.assertIn("already declined", dec(w, pid, True))


class FiringTests(unittest.TestCase):
    def test_fire_removes_person_reassigns_team_and_charges_severance(self):
        w, said, _ = hr_world(payroll_stat="cash")
        cash = w.state.stats()["cash"]
        go(w, w.hr.cmd_fire("teo", "keeps skipping safety checks"))
        drain(w)
        self.assertIsNotNone(w.s.agent("teo"))  # still here until approved
        pid = w.state.pending_proposals()[0]["id"]
        dec(w, pid, True)
        drain(w)
        self.assertIsNone(w.s.agent("teo"))
        self.assertEqual(w.s.agent("juno").reports_to, "nova")  # teo's team moves up to their manager
        self.assertEqual(w.s.agent("juno").rank, 2)
        self.assertIsNone(w.s.channel("dm-teo"))
        self.assertAlmostEqual(w.state.stats()["cash"], cash - round(110000 / 12))
        self.assertTrue(any(c == "dm-teo" and a == "teo" for c, a, _ in said))  # a farewell, in their own DM
        w2 = World(load_scenario(ROOT / "scenarios/space_company"), w.state, w.llm, None, now=lambda: TUESDAY_11)
        self.assertIsNone(w2.s.agent("teo"))  # stays gone after a restart
        self.assertEqual(w2.s.agent("juno").reports_to, "nova")

    def test_hr_cannot_be_fired_and_unknown_people_are_refused(self):
        w, _, _ = hr_world()
        self.assertIn("cannot", go(w, w.hr.cmd_fire("dana", "x")))
        self.assertIn("don't know", go(w, w.hr.cmd_fire("zzz", "x")))
        self.assertEqual(w.state.pending_proposals(), [])

    def test_proposal_for_someone_who_already_left_is_dropped(self):
        w, _, _ = hr_world()
        go(w, w.hr.cmd_fire("juno", "a"))
        go(w, w.hr.cmd_promote("juno", "Senior Engineer"))
        fire, promo = w.state.pending_proposals()
        dec(w, fire["id"], True)
        drain(w)
        self.assertIn("no longer works here", dec(w, promo["id"], True))


class PromotionAndPayTests(unittest.TestCase):
    def test_promote_with_raise(self):
        w, _, _ = hr_world(memory_enabled=True)
        go(w, w.hr.cmd_promote("juno", "Engineer", 10))
        dec(w, w.state.pending_proposals()[0]["id"], True)
        drain(w)
        juno = w.s.agent("juno")
        self.assertEqual((juno.role, juno.salary), ("Engineer", 77000))
        self.assertIn("Promoted from Junior Engineer", " ".join(r["text"] for r in w.state.memories("juno")))
        w2 = World(load_scenario(ROOT / "scenarios/space_company"), w.state, w.llm, None, now=lambda: TUESDAY_11)
        self.assertEqual((w2.s.agent("juno").role, w2.s.agent("juno").salary), ("Engineer", 77000))

    def test_raise_and_decline_tells_the_person(self):
        w, said, _ = hr_world()
        go(w, w.hr.cmd_raise("priya", 10))
        go(w, w.hr.cmd_raise("priya", 5))  # already waiting
        self.assertEqual(len(w.state.pending_proposals()), 1)
        pid = w.state.pending_proposals()[0]["id"]
        dec(w, pid, False)
        drain(w)
        self.assertEqual(w.s.agent("priya").salary, 125000)
        self.assertTrue(any(c == "dm-priya" and a == "priya" for c, a, _ in said))
        go(w, w.hr.cmd_raise("priya", 10))
        dec(w, w.state.pending_proposals()[0]["id"], True)
        self.assertEqual(w.s.agent("priya").salary, 137500)

    def test_an_approved_promotion_is_really_put_in_writing(self):
        w, _, _ = hr_world()
        w.mail.open = True
        go(w, w.hr.cmd_promote("juno", "Engineer", 10))
        dec(w, w.state.pending_proposals()[0]["id"], True)
        drain(w)
        letters = [m for m in w.mail.view() if m["subject"].startswith("Promotion: ")]
        self.assertEqual(len(letters), 1)
        self.assertIn("to Engineer", letters[0]["body"])

    def test_promotion_that_would_create_a_loop_is_refused(self):
        w, _, _ = hr_world()
        go(w, w.hr.cmd_promote("vera", "President"))
        pid = w.state.pending_proposals()[0]["id"]
        p = json.loads(w.state.proposal(pid)["payload"])
        p["new_reports_to"] = "priya"  # priya reports to vera
        w.state.db.execute("UPDATE proposals SET payload=? WHERE id=?", (json.dumps(p), pid))
        self.assertIn("loop", dec(w, pid, True))
        self.assertEqual(w.s.agent("vera").role, "COO")

    def test_payroll_is_charged_once_a_month(self):
        w, _, _ = hr_world(payroll_stat="cash")
        cash = w.state.stats()["cash"]
        go(w, w.hr.step())
        go(w, w.hr.step())
        first = round(w.hr.monthly_payroll() * 3 / 31)  # started on the 29th: only three days of December are left
        self.assertAlmostEqual(cash - w.state.stats()["cash"], first)
        self.assertIn("Payroll for December 2026", [r["reason"] for r in w.state.ledger()][0])
        w.clock[0] += 31 * 86400
        go(w, w.hr.step())
        self.assertAlmostEqual(cash - w.state.stats()["cash"], first + round(w.hr.monthly_payroll()))

    def test_hr_knows_exact_pay_and_others_know_their_own(self):
        w, _, _ = hr_world()
        sp = w.system_prompt(w.s.agent("dana"))
        self.assertIn("salary 190,000/year", sp)
        self.assertIn("only the boss decides", sp)
        self.assertIn("Your salary is 70,000", w.system_prompt(w.s.agent("juno")))
        self.assertNotIn("190,000", w.system_prompt(w.s.agent("juno")))


class ReviewTests(unittest.TestCase):
    def test_review_is_stored_and_a_good_one_proposes_a_raise(self):
        w, said, _ = hr_world(memory_enabled=True, review={"rating": 5, "strengths": "Great.", "improve": "Rest.", "recommendation": "raise", "reason": "excellent year"})
        go(w, w.hr.cmd_review("teo"))
        drain(w)
        self.assertEqual(w.state.person("teo")["rating"], 5)
        (p,) = w.state.pending_proposals()
        self.assertEqual((p["kind"], json.loads(p["payload"])["pct"]), ("raise", 10))
        self.assertTrue(any('Performance review of Teo' in u for _, _, u in w.llm.calls))  # said by a person, in their own words
        self.assertIn("HR review: 5/5", " ".join(r["text"] for r in w.state.memories("teo")))

    def test_rules_override_the_model(self):
        w, _, _ = hr_world()
        teo = w.s.agent("teo")
        s = w.hr.sanitize_review
        self.assertEqual(s({"rating": 1, "recommendation": "fire"}, teo)["rec"], "warn")  # no earlier bad review
        w.state.add_review(1.0, "teo", 2, "x", "y", "warn")
        self.assertEqual(s({"rating": 1, "recommendation": "fire"}, teo)["rec"], "fire")
        self.assertEqual(s({"rating": 3, "recommendation": "fire"}, teo)["rec"], "none")
        self.assertEqual(s({"rating": 3, "recommendation": "promote", "new_role": "Lead"}, teo)["rec"], "raise")
        self.assertEqual(s({"rating": 2, "recommendation": "raise"}, teo)["rec"], "none")
        self.assertEqual(s({"rating": 9, "recommendation": "bogus"}, teo)["rating"], 5)
        self.assertIsNone(s({"rating": "x"}, teo))
        self.assertIsNone(s("nope", teo))

    def test_due_reviews_happen_on_their_own_and_only_when_due(self):
        w, _, _ = hr_world(hr_chance=1.0, hr_gap_minutes=0)
        self.assertFalse(go(w, w.hr.step()))  # nobody has been here long enough
        w.clock[0] += 15 * 86400
        self.assertTrue(go(w, w.hr.step()))
        drain(w)
        self.assertEqual(len(w.state.db.execute("SELECT * FROM reviews").fetchall()), 1)


class WellbeingTests(unittest.TestCase):
    def test_perk_is_cheap_and_boosts_morale_when_approved(self):
        w, _, _ = hr_world(payroll_stat="cash", hr_chance=1.0, hr_gap_minutes=0,
                           wellbeing={"action": "perk", "title": "Team lunch", "description": "Pizza.", "cost": 99999999, "morale": 99, "why": "tired"})
        w.state.put("payroll:2026-12", "1")  # skip this month's payroll so cash is easy to compare
        w.rng = type("R", (random.Random,), {"random": lambda self: 0.0})()
        self.assertTrue(go(w, w.hr.step()))
        drain(w)
        (p,) = w.state.pending_proposals()
        payload = json.loads(p["payload"])
        self.assertLessEqual(payload["cost"], 100000)  # at most 2% of the 5M budget
        cash, morale = w.state.stats()["cash"], w.state.stats()["morale"]
        dec(w, p["id"], True)
        drain(w)
        self.assertEqual(w.state.stats()["cash"], cash - payload["cost"])
        self.assertEqual(w.state.stats()["morale"], morale + 5)  # the model asked for 99; a perk is worth at most +5

    def test_time_off_sets_a_leave_that_is_not_called_sick(self):
        w, _, _ = hr_world(hr_chance=1.0, hr_gap_minutes=0,
                           wellbeing={"action": "timeoff", "person": "nova", "days": 2, "why": "all-nighters"})
        w.rng = type("R", (random.Random,), {"random": lambda self: 0.0})()
        self.assertTrue(go(w, w.hr.step()))
        drain(w)
        dec(w, w.state.pending_proposals()[0]["id"], True)
        drain(w)
        ab = w.absence("nova")
        self.assertEqual((ab["reason"], ab["days"]), ("leave", 2))
        self.assertIn("TIME OFF", w.system_prompt(w.s.agent("nova")))
        self.assertIn("On time off right now", w.system_prompt(w.s.agent("vera")))
        self.assertNotIn("HOME SICK", w.system_prompt(w.s.agent("nova")))

    def test_bad_wellbeing_output_is_ignored(self):
        w, _, _ = hr_world()
        for bad in ({"action": "timeoff", "person": "ghost"}, {"action": "timeoff", "person": "dana"}, {"action": "perk", "title": ""}, {"action": "x"}, "nope"):
            self.assertIsNone(w.hr.sanitize_wellbeing(bad))


class PayTalkTests(unittest.TestCase):
    def test_someone_overdue_for_a_raise_asks_and_hr_files_a_proposal(self):
        w, said, _ = hr_world(hr_chance=1.0, hr_gap_minutes=0, review_interval_days=10**6)
        w.clock[0] += 61 * 86400
        w.state.put("wellbeing_ts", str(w.now()))
        self.assertTrue(go(w, w.hr.step()))
        drain(w)
        (p,) = w.state.pending_proposals()
        self.assertEqual(p["kind"], "raise")
        asker = p["agent_id"]
        self.assertTrue(any(c == f"dm-{asker}" and a == asker for c, a, _ in said))
        self.assertTrue(w.state.get(f"paytalk:{asker}"))

    def test_open_proposals_stop_hr_from_piling_on(self):
        w, _, _ = hr_world(hr_chance=1.0, hr_gap_minutes=0, max_pending=1)
        go(w, w.hr.cmd_raise("teo", 5))
        w.clock[0] += 100 * 86400
        self.assertFalse(go(w, w.hr.step()))


def chatty(script):
    """An LLM whose replies depend on the boss's last message: script maps a phrase to Dana's reply."""
    base = llm_for()

    def reply(model, system, user):
        if system in (HIRE_SYSTEM, REVIEW_SYSTEM, WELLBEING_SYSTEM):
            return base(model, system, user)
        for phrase, text in script.items():
            if phrase in user.split("Recent messages:")[-1].split("\n\n")[0].split("\n")[-1].lower():
                return text
        return "Fine."
    return reply


def chat(w, channel, text):
    async def f():
        await w.on_boss_message(channel, text)
        await w.drain()
    run(f())


class ChatTests(unittest.TestCase):
    """The same HR actions, driven by normal conversation instead of slash commands."""

    def test_ask_in_plain_words_then_say_yes(self):
        w, said, llm = make(reply=chatty({
            "10% raise": "Sure, I'll prepare that. [[HR: raise | teo | 10]]",
            "yes": "Great, going ahead. [[HR: approve | 1]]",
        }))
        chat(w, "dm-dana", "Can we give Teo a 10% raise?")
        (p,) = w.state.pending_proposals()
        self.assertEqual((p["kind"], p["agent_id"]), ("raise", "teo"))
        self.assertEqual(w.s.agent("teo").salary, 110000)  # a request only prepares a proposal
        texts = [t for ch, _, t in said if ch == "dm-dana"]
        self.assertTrue(any(t == "Sure, I'll prepare that." for t in texts))  # the marker never reaches the chat
        self.assertFalse(any("[[" in (t or "") for _, _, t in said))
        chat(w, "dm-dana", "yes please")
        self.assertEqual(w.s.agent("teo").salary, 121000)
        self.assertEqual(w.state.proposal(1)["status"], "approved")
        self.assertFalse(any("Approved #1" in (t or "") for _, _, t in said))  # people talk about it; no form in the chat

    def test_no_to_a_proposal(self):
        w, said, _ = make(reply=chatty({"no thanks": "Understood. [[HR: decline | 1]]"}))
        go(w, w.hr.cmd_raise("teo", 5))
        chat(w, "dm-dana", "no thanks, not now")
        self.assertEqual(w.state.proposal(1)["status"], "declined")
        self.assertEqual(w.s.agent("teo").salary, 110000)

    def test_hire_by_chat(self):
        w, said, _ = make(reply=chatty({"we need an analyst": "I'll find someone. [[HR: hire | data analyst]]"}))
        chat(w, "dm-dana", "we need an analyst")
        self.assertEqual(w.state.pending_proposals(), [])  # only a vacancy was opened
        self.assertEqual(len(w.hr.vac.open_ones()), 1)
        self.assertIsNone(w.s.agent("robin"))

    def test_approvals_only_count_in_hr_private_channel(self):
        w, said, llm = make(reply=chatty({"sure": "Done. [[HR: approve | 1]]"}))
        go(w, w.hr.cmd_raise("teo", 5))
        chat(w, "boardroom", "@dana sure")
        self.assertEqual(w.state.proposal(1)["status"], "pending")
        self.assertTrue(any('Decisions are made in' in u for _, _, u in llm.calls))  # said by a person, in their own words

    def test_markers_from_anyone_else_are_ignored_and_hidden(self):
        w, said, _ = make(reply=chatty({"hello": "Hi there. [[HR: fire | juno | because]]"}))
        chat(w, "dm-teo", "hello")
        self.assertEqual(w.state.pending_proposals(), [])
        self.assertIsNotNone(w.s.agent("juno"))

    def test_bad_requests_are_reported_not_obeyed(self):
        w, said, llm = make(reply=chatty({"fire": "Okay. [[HR: fire | nobody | x]] [[HR: raise | teo | lots]]"}))
        chat(w, "dm-dana", "fire nobody")
        self.assertEqual(w.state.pending_proposals(), [])
        out = " ".join(u for _, _, u in llm.calls)  # what HR was asked to tell you
        self.assertIn("don't know who", out)
        self.assertIn("percentage", out)

    def test_a_marker_alone_still_gets_a_reply(self):
        w, said, _ = make(reply=chatty({"review teo": "[[HR: review | teo]]"}))
        chat(w, "dm-dana", "review teo please")
        self.assertIn("On it.", [t for _, _, t in said])
        self.assertEqual(len(w.state.db.execute("SELECT * FROM reviews").fetchall()), 1)

    def test_only_hr_is_told_about_actions(self):
        w, _, llm = make(reply=chatty({}))
        chat(w, "dm-teo", "hi")
        chat(w, "dm-dana", "hi")
        teo_prompt = [u for _, s, u in llm.calls if "You are Teo" in s][0]
        dana_prompt = [u for _, s, u in llm.calls if "You are Dana" in s][0]
        self.assertNotIn("[[HR:", teo_prompt)
        self.assertIn("[[HR: approve", dana_prompt)


class CommandHelperTests(unittest.TestCase):
    def test_resolve_pending_and_dashboard(self):
        w, _, _ = hr_world()
        self.assertEqual(w.hr.resolve_pending(None)[0], None)
        go(w, w.hr.cmd_raise("teo", 5))
        self.assertEqual(w.hr.resolve_pending(None)[0], 1)
        go(w, w.hr.cmd_raise("juno", 5))
        pid, msg = w.hr.resolve_pending(None)
        self.assertIsNone(pid)
        self.assertIn("#1", msg)
        text = w.hr.dashboard_text()
        self.assertIn("Dana Whitfield", text)
        self.assertIn("Raise for Teo", text)
        self.assertLessEqual(len(text), 2000)

    def test_find_by_name_role_or_id(self):
        w, _, _ = hr_world()
        for q in ("teo", "Teo", "the propulsion engineer", "CFO"):
            self.assertIsNotNone(w.hr.find(q), q)
        self.assertIsNone(w.hr.find("engineer"))  # ambiguous: two engineers


if __name__ == "__main__":
    unittest.main()
