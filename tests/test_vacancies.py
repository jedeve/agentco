import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine.hr import HIRE_SYSTEM  # noqa: E402
from engine.vacancies import TEAM_SYSTEM  # noqa: E402
from test_hr import dec, first_day, go, shortlist  # noqa: E402
from test_world import make, run  # noqa: E402

PERS = "Methodical person who distrusts gut feelings and wants every decision backed by data, which will annoy Nova."
AGENTS = [
    {"id": n.lower(), "name": f"{n} {last}", "role": "Data Analyst", "personality": PERS, "voice": "Dry.", "quirks": [],
     "reports_to": "marcus", "channels": ["finance"], "salary": 90000}
    for n, last in (("Robin", "Vale"), ("Quinn", "Adler"), ("Mara", "Voss"))
]
TEAM = [
    {"name": f"{n} {last}", "role": "Avionics Technician", "personality": "Quiet and careful, collects old radios.", "voice": "terse"}
    for n, last in (("Kai", "Moreau"), ("Ines", "Varga"), ("Tomas", "Berg"))
]
NAMED = [{"id": "nova-lena", "name": "Lena Brandt", "role": "Test Technician", "personality": "Dry.", "voice": ""}]


def llm():
    n = {"agent": 0, "team": 0}

    def reply(model, system, user):
        if system == HIRE_SYSTEM:
            n["agent"] += 1
            return json.dumps(AGENTS[(n["agent"] - 1) % 3])
        if system == TEAM_SYSTEM:
            n["team"] += 1
            return json.dumps({"people": [TEAM[(n["team"] - 1) % 3]]})
        return "Noted."
    return reply


def world(**kw):
    w, said, l = make(reply=llm(), teams_enabled=True, payroll_stat="cash", **kw)
    w.state.put("staff:nova", json.dumps(NAMED))
    return w, said, l


class VacancyTests(unittest.TestCase):
    def test_nobody_is_hired_before_applicants_have_applied(self):
        w, said, _ = world()
        go(w, w.hr.cmd_hire("a data analyst"))
        self.assertEqual(w.state.pending_proposals(), [])
        go(w, w.hr.vac.step())  # no time has passed: nobody has applied yet
        self.assertEqual(w.hr.vac.get(1)["applicants"], [])
        self.assertEqual(w.state.pending_proposals(), [])
        self.assertIn("1 ", w.hr.vac.text() + " ")

    def test_applicants_arrive_over_time_then_a_shortlist_is_presented(self):
        w, said, _ = world()
        go(w, w.hr.cmd_hire("a data analyst"))
        vac = w.hr.vac.get(1)
        w.clock[0] = vac["arrivals"][0] + 1  # the first application is in
        go(w, w.hr.vac.step())
        self.assertEqual(len(w.hr.vac.get(1)["applicants"]), 1)
        self.assertEqual(said, [])  # no running commentary; HR comes with the shortlist
        self.assertEqual(w.state.pending_proposals(), [])  # still collecting
        shortlist(w)
        self.assertEqual(len(w.state.pending_proposals()), 3)
        self.assertEqual(w.hr.vac.get(1)["status"], "review")

    def test_approving_one_fills_the_vacancy_and_turns_down_the_rest(self):
        w, _, _ = world()
        go(w, w.hr.cmd_hire("a data analyst"))
        shortlist(w)
        first = w.state.pending_proposals()[0]["id"]
        before = len(w.s.agents)
        out = dec(w, first, True)
        self.assertIn("is filled", out)
        self.assertEqual(len(w.s.agents), before)
        first_day(w)
        self.assertEqual(len(w.s.agents), before + 1)
        self.assertEqual(w.state.pending_proposals(), [])
        self.assertEqual(w.hr.vac.open_ones(), [])

    def test_declining_everybody_closes_it(self):
        w, _, _ = world()
        go(w, w.hr.cmd_hire("a data analyst"))
        shortlist(w)
        ids = [p["id"] for p in w.state.pending_proposals()]
        outs = [dec(w, i, False) for i in ids]
        self.assertIn("nobody was hired", outs[-1])
        self.assertEqual(w.hr.vac.open_ones(), [])

    def test_limits(self):
        w, _, _ = world(max_vacancies=1)
        go(w, w.hr.cmd_hire("a data analyst"))
        self.assertIn("already 1 open", go(w, w.hr.cmd_hire("a cook")))
        self.assertIn("closed", w.hr.vac.close(1))
        self.assertIn("HR is opening", go(w, w.hr.cmd_hire("a cook")))

    def test_closing_declines_the_shortlist(self):
        w, _, _ = world()
        go(w, w.hr.cmd_hire("a data analyst"))
        shortlist(w)
        w.hr.vac.close(1)
        self.assertEqual(w.state.pending_proposals(), [])


class TeamHiringTests(unittest.TestCase):
    def test_team_vacancy_to_hire_and_payroll(self):
        w, said, _ = world()
        nova, t = w.s.agent("nova"), w.teams
        pay0 = w.hr.monthly_payroll()
        self.assertIn("HR is opening", go(w, w.hr.cmd_teamhire("nova", 2, "avionics technicians")))
        self.assertEqual(t.size(nova), 14)  # not hired yet
        shortlist(w)
        props = w.state.pending_proposals()
        self.assertEqual({p["kind"] for p in props}, {"teamhire"})
        self.assertEqual(len(props), 3)
        out1 = dec(w, props[0]["id"], True)
        self.assertNotIn("filled", out1)  # two positions: one left
        out2 = dec(w, props[1]["id"], True)
        self.assertIn("is filled", out2)
        self.assertEqual((t.size(nova), w.hr.monthly_payroll()), (14, pay0))
        first_day(w)
        self.assertEqual(t.size(nova), 16)
        self.assertEqual(w.state.proposal(props[2]["id"])["status"], "declined")
        names = [p.name for p in t.staff_of("nova")]
        self.assertEqual(names[0], "Lena Brandt")
        self.assertEqual(len(names), 3)  # hired people become named characters
        self.assertAlmostEqual(w.hr.monthly_payroll() - pay0, 2 * 85000 / 12)

    def test_applicant_names_do_not_clash_with_the_company(self):
        w, _, _ = world()
        go(w, w.hr.cmd_teamhire("nova", 1, "technician"))
        shortlist(w)
        firsts = [json.loads(p["payload"])["person"]["name"].split()[0] for p in w.state.pending_proposals()]
        self.assertEqual(len(set(firsts)), len(firsts))

    def test_team_limit_and_unknown_supervisor(self):
        w, _, _ = world(max_team_size=15)
        self.assertIn("limit", go(w, w.hr.cmd_teamhire("nova", 3, "x")))
        self.assertIn("don't know", go(w, w.hr.cmd_teamhire("ghost", 1, "x")))

    def test_hire_by_chat_marker(self):
        w, said, _ = world()
        go(w, w.hr.run_actions(w.s.channel("dm-dana"), ["teamhire | nova | 2 | test technicians"]))
        v = w.hr.vac.get(1)
        self.assertEqual((v["kind"], v["manager"], v["count"]), ("team", "nova", 2))


class PayrollAndCutTests(unittest.TestCase):
    def test_payroll_includes_teams_and_is_charged_once_a_month(self):
        w, _, _ = world()
        base = sum(a.salary for a in w.s.agents) / 12
        extra = (14 * 85000 + 6 * 62000 + 3 * 58000 + 3 * 55000) / 12
        self.assertAlmostEqual(w.hr.monthly_payroll(), base + extra)
        cash = w.state.stats()["cash"]
        w.state.put("payroll:2026-11", "1")  # not the first month, so it is charged in full
        go(w, w.hr.payroll_step())
        self.assertAlmostEqual(cash - w.state.stats()["cash"], round(base + extra))
        w2, _, _ = make(reply=llm(), teams_enabled=False)
        self.assertAlmostEqual(w2.hr.monthly_payroll(), base)  # teams off: no team costs

    def test_everyone_knows_the_payroll(self):
        w, _, _ = world()
        self.assertIn("BUDGET: the monthly payroll", w.system_prompt(w.s.agent("marcus")))

    def test_cut_anonymous_people_first_with_severance(self):
        w, _, _ = world()
        nova = w.s.agent("nova")
        cash = w.state.stats()["cash"]
        out = go(w, w.hr.cmd_teamcut("nova", "3", "budget"))
        self.assertIn("Proposal", out)
        self.assertEqual(w.teams.size(nova), 14)  # needs approval
        (p,) = w.state.pending_proposals()
        dec(w, p["id"], True)
        self.assertEqual(w.teams.size(nova), 11)
        self.assertEqual([x.name for x in w.teams.staff_of("nova")], ["Lena Brandt"])  # the named person stayed
        self.assertAlmostEqual(cash - w.state.stats()["cash"], round(3 * 85000 / 12))

    def test_cut_a_named_person(self):
        w, _, _ = world()
        go(w, w.hr.cmd_teamcut("nova", "Lena", "keeps missing deadlines"))
        (p,) = w.state.pending_proposals()
        self.assertIn("Lena Brandt", p["summary"])
        dec(w, p["id"], True)
        self.assertEqual(w.teams.staff_of("nova"), [])
        self.assertEqual(w.teams.size(w.s.agent("nova")), 13)

    def test_cut_validation(self):
        w, _, _ = world()
        self.assertIn("how many", go(w, w.hr.cmd_teamcut("nova", "some", "x")))
        self.assertIn("no team", go(w, w.hr.cmd_teamcut("juno", "1", "x")))
        go(w, w.hr.cmd_teamcut("nova", "2", "x"))
        self.assertIn("Already waiting", go(w, w.hr.cmd_teamcut("nova", "2", "x")))


if __name__ == "__main__":
    unittest.main()
