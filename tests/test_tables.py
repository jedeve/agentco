"""Tables in spreadsheets and documents: what is on file, who may know it, how it is written, and the grid on the office PC."""
import io
import json
import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from openpyxl import Workbook, load_workbook  # noqa: E402

from engine.docs import build_docx, sanitize_doc  # noqa: E402
from engine.grid import grid  # noqa: E402
from engine.hr import money  # noqa: E402
from engine.pages import as_pdf  # noqa: E402
from engine.reading import Unreadable, read_file  # noqa: E402
from engine.records import Records  # noqa: E402
from engine.sheets import build_workbook, sanitize_sheet  # noqa: E402
from engine.tables import cells, clean_table, number_format, show  # noqa: E402
import test_web  # noqa: E402
from test_world import make, run  # noqa: E402

SUPPLIERS = {"name": "Oxygen suppliers", "columns": [{"name": "Supplier"}, {"name": "Price", "kind": "money", "currency": "£"}, {"name": "Tax", "kind": "percent"}, {"name": "Since", "kind": "date"}],
             "rows": [["Brightwater", 1250.5, 20, "2024-03-01"], ["Polar", "£1,340", "12.5%", "unknown"]], "total": ["Price"]}
STAFF = {"name": "Everyone", "source": "employees", "columns": [{"field": "name", "name": "Naam"}, {"field": "salary", "name": "Salaris"}], "sort": "salary", "down": True, "total": ["Salaris"]}


def book(*tables, **more):
    return build_workbook(sanitize_sheet({"title": "T", "tables": list(tables)}, {"cash"}, **more), company="Acme", author="Vera", role="COO", when="today", stats={"cash": 5.0})


class CleanTests(unittest.TestCase):
    def test_kinds(self):
        t = clean_table(SUPPLIERS)
        self.assertEqual(t["rows"], [["Brightwater", 1250.5, 20, date(2024, 3, 1)], ["Polar", 1340, 12.5, "unknown"]])
        self.assertEqual([number_format(t, i) for i in range(4)], ["#,##0", '"£"#,##0.00', "0.0%", "d mmm yyyy"])
        self.assertEqual(cells(t, "Total"), ([["Brightwater", "£1,250.50", "20.0%", "1 Mar 2024"], ["Polar", "£1,340.00", "12.5%", "unknown"], ["Total", "£2,590.50", "", ""]], True))

    def test_nonsense(self):
        for bad in (None, "x", [], {}, {"columns": ["a"]}, {"columns": [], "rows": [[1]]}, {"columns": ["a"], "rows": ["x", None, [""]]}, {"columns": ["a"], "rows": [[float("nan")]]}):
            self.assertIsNone(clean_table(bad))

    def test_a_total_they_typed_becomes_a_formula(self):
        t = clean_table({"columns": ["Item", "Cost"], "rows": [["a", 1], ["b", 2.5], ["Total", 3.5]], "totals": True})
        self.assertEqual((len(t["rows"]), t["total"]), (2, [1]))
        t = clean_table({"columns": ["Item", "Cost"], "rows": [["a", 1], ["b", 2], ["c", 4]]})
        self.assertEqual((len(t["rows"]), t["total"]), (3, []))

    def test_how_values_are_written(self):
        for v, fmt, text in ((1234.5, "#,##0.00", "1,234.50"), (0.125, "0.0%", "12.5%"), (-5, '"$"#,##0', "-$5"), (3, "[$€-407]#,##0", "€3"), (2026, "0", "2026"), (0.1 + 0.2, "General", "0.3"),
                             (True, "General", "TRUE"), (None, "", ""), (date(2026, 1, 2), "x", "2 Jan 2026"), (-0.001, "0.00", "0.00"), (7, '0 "days"', "7 days")):
            self.assertEqual(show(v, fmt), text)


class RecordTests(unittest.TestCase):
    def setUp(self):
        self.w, _, _ = make()

    def staff(self, who, private):
        r = Records(self.w, self.w.s.agent(who), [] if private else None)
        t = clean_table(STAFF, r)
        return r, {row[0]: row[1] if len(row) > 1 else None for row in t["rows"]}

    def test_who_may_know_what_somebody_earns(self):
        everybody = [a.name for a in self.w.s.agents]
        r, got = self.staff("dana", True)  # HR, in private
        self.assertEqual(sorted(got), sorted(everybody))
        self.assertEqual(got, {a.name: a.salary for a in self.w.s.agents})
        self.assertEqual(list(got.values()), sorted(got.values(), reverse=True))
        r, got = self.staff("dana", False)  # HR, where others get the file too
        self.assertEqual(set(got.values()), {None})
        self.assertIn("other people get this file too", r.prompt())
        self.assertNotIn(str(self.w.s.agent("vera").salary), r.prompt())
        boss = next(a for a in self.w.s.agents if self.w.s.reports_of(a.id) and not Records(self.w, a)._below("dana"))
        _, got = self.staff(boss.id, True)  # a manager: only their own people and themselves
        self.assertTrue(got[self.w.s.reports_of(boss.id)[0].name])
        self.assertEqual(got[self.w.s.agent("dana").name], "")

    def test_only_the_boss_gets_it(self):
        w, dana = self.w, self.w.s.agent("dana")
        self.assertEqual(w.also_get(dana, w.s.channel("dm-dana")), [])
        self.assertIsNone(w.also_get(dana, w.s.channel("watercooler")))
        self.assertEqual(w.also_get(dana, w.s.channel("watercooler"), "mail"), [])
        self.assertIsNone(w.also_get(dana, w.s.channel("watercooler"), "both"))

    def test_a_supervisor_may_see_the_pay_of_the_people_below_them(self):
        w = self.w
        boss = next(a for a in w.s.agents if not a.hr and w.s.reports_of(a.id) and not Records(w, a)._below("dana"))
        below = {x.name for x in w.s.agents if Records(w, boss)._below(x.id)}
        r = Records(w, w.s.agent("dana"), [boss.id])
        self.assertEqual({x["name"] for x in r.rows["employees"] if x.get("salary")}, below)
        self.assertIn("only filled in for", r.prompt())
        self.assertEqual(Records(w, w.s.agent("dana"), [boss.id, "contact:1"]).open_to, set())  # nobody outside knows anything
        text = w.hr.prompt_section(boss)
        report = w.s.reports_of(boss.id)[0]
        self.assertIn(f"{report.name} {money(report.salary)}", text)
        self.assertNotIn("Dana", text)
        self.assertNotIn("BELOW YOU", w.hr.prompt_section(next(a for a in w.s.agents if not a.hr and not w.s.reports_of(a.id))))

    def test_rows_can_be_chosen(self):
        r = Records(self.w, self.w.s.agent("vera"))
        t = clean_table({"source": "employees", "columns": ["name", "manager", "salary", "nonsense"], "where": [{"field": "name", "is": ["vera okonkwo"]}]}, r)
        self.assertEqual(([c["name"] for c in t["columns"]], [x[0] for x in t["rows"]], t["filed"], t["estimate"]), (["Name", "Manager"], ["Vera Okonkwo"], True, False))
        self.assertEqual(len(clean_table({"source": "employees", "columns": ["name"], "first": 2}, r)["rows"]), 2)
        for bad in ({"source": "secrets", "columns": ["name"]}, {"source": "employees", "columns": ["nonsense"]}, {"source": "employees", "columns": ["name"], "where": [{"field": "name", "is": "x"}]}):
            self.assertIsNone(clean_table(bad, r))

    def test_everything_on_file_can_be_read(self):
        w, _, _ = make(projects_enabled=True, tasks_enabled=True, contacts_enabled=True, pto_enabled=True)
        w.state.add_ledger(w.now(), "cash", -1, 4, "test change")
        vera = w.s.agent("vera")
        w.tasks._save(w.tasks._new("Fix the pad", "x", "vera", "player", w.now() + 86400, status="active"))
        w.projects._save({"id": "p1", "title": "Moon", "customer": "Lunar Ltd", "owner": "vera", "team": [], "ch": "finance", "status": "active", "progress": 12.4, "deadline": w.now(), "budget": 10, "spent": 1, "income": 0, "last": "", "ask": None})
        r = Records(w, vera, [])
        for part in ("Fix the pad", "Moon | Lunar Ltd", "test change", "vacation_days_left"):
            self.assertIn(part, r.prompt())
        self.assertLess(len(r.prompt()), 12_000)

    def test_a_request_from_start_to_finish(self):
        def reply(model, system, user):
            return json.dumps({"title": "Staff", "tables": [STAFF]}) if "spreadsheet content" in system else "Here you go. [[SHEET: everybody with their pay]]"
        for ch, paid in (("dm-dana", True), ("watercooler", False)):
            w, _, llm = make(reply=reply)

            async def go():
                await w.on_boss_message(ch, "@dana a table of everybody and what they earn please")
                await w.drain()
            run(go())
            ws = load_workbook(io.BytesIO(w.files[0][3]), data_only=True)["Everyone"]
            self.assertEqual([ws["A6"].value, ws["B6"].value], ["Naam", "Salaris" if paid else None])
            self.assertEqual(ws["B" + str(ws.max_row)].value, sum(a.salary for a in w.s.agents) if paid else None)
            self.assertIn("own records", ws["A4"].value)


class FileTests(unittest.TestCase):
    def test_reading_it_back(self):
        text = read_file("a.xlsx", book(SUPPLIERS))[0]
        for part in ("Brightwater | 1250.5 | 20% | 2024-03-01", "Polar | 1340 | 12.5% | unknown", "Total | 2590.5"):
            self.assertIn(part, text)

    def test_a_document_with_a_table(self):
        d = sanitize_doc({"title": "Memo", "sections": [{"heading": "Prices", "table": SUPPLIERS}, {"heading": "x", "table": "nonsense"}]})
        self.assertEqual(len(d["sections"]), 1)
        blob = build_docx(d, "Acme", "Vera", "COO", "today")
        self.assertIn("£1,340.00", read_file("a.pdf", as_pdf("a.docx", blob))[0])
        text = read_file("a.docx", blob)[0]
        for part in ("Supplier | Price | Tax | Since", "Polar | £1,340.00 | 12.5% | unknown", "Total | £2,590.50", "are estimates"):
            self.assertIn(part, text)

    def test_grid(self):
        s, = grid("a.xlsx", book(SUPPLIERS))["sheets"]
        self.assertEqual((s["name"], s["head"], s["logo"]), ("Oxygen suppliers", 6, True))
        self.assertEqual([c["t"] for c in s["rows"][6]], ["Brightwater", "£1,250.50", "20.0%", "1 Mar 2024"])
        self.assertEqual(s["rows"][8][1], {"t": "£2,590.50", "b": True, "r": "right"})
        self.assertEqual(s["rows"][5][0]["c"], "#ffffff")

    def test_grid_of_other_files(self):
        wb = Workbook()
        ws = wb.active
        ws.append(["Fuel", 5])
        ws.append(["Sum", "=B1*2"])
        ws["A3"] = "wide"
        ws.merge_cells("A3:C4")
        wb.create_sheet("Secret").sheet_state = "hidden"
        buf = io.BytesIO()
        wb.save(buf)
        s, = grid("a.xlsx", buf.getvalue())["sheets"]
        self.assertEqual((s["rows"][1][1]["t"], s["rows"][2][0]["s"], s["rows"][2][1]), ("=B1*2", [2, 3], None))
        self.assertEqual(grid("a.csv", b"a,b\n1,2\n3,4")["sheets"][0]["rows"][1], [{"t": "1"}, {"t": "2"}])
        for name, data in (("a.xlsx", b"PK"), ("a.xlsx", b""), ("a.csv", b"")):
            with self.assertRaises(Unreadable):
                grid(name, data)


class WindowTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp, client, login = test_web.WebTests.asyncSetUp, test_web.WebTests.client, test_web.WebTests.login

    async def test_over_http(self):
        fid = self.w.state.add_file(1.0, "vera", "Vera", "x", "a.xlsx", book(SUPPLIERS))
        at = f"/api/files/chat/{fid}/pages"
        self.assertEqual((await self.c.get(at)).status, 401)
        await self.login()
        self.assertEqual((await (await self.c.get(at)).json())["sheets"][0]["name"], "Oxygen suppliers")
        logo = await self.c.get(at + "/0")
        self.assertEqual((logo.status, logo.content_type), (200, "image/png"))
        self.assertEqual((await self.c.get(at + "/1")).status, 404)

    async def test_favicon(self):
        r = await self.c.get("/favicon.svg")
        self.assertEqual((r.status, r.content_type), (200, "image/svg+xml"))
        self.assertIn("favicon.svg", await (await self.c.get("/")).text())


if __name__ == "__main__":
    unittest.main()
