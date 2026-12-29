"""Vacancies: nobody is hired out of thin air.

Every hire (a new character, or people for a team) starts as a **vacancy**. HR opens it, applications come in one by
one over the next days (`vacancy_days`, `vacancy_applicants`), and when enough have arrived, or the deadline passes,
HR presents the shortlist: one proposal per applicant. Approving one sends them the offer (engine/offers.py) and fills the position; when all positions are
filled the rest are turned down. Declining all of them closes the vacancy with nobody hired.

As elsewhere, the model only invents the applicants (checked by code: unique names, real channels and managers,
pay in line with the company); code owns the timing, the counts and the outcome lines."""
from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING

from .scenario import Agent
from .teams import first_name

if TYPE_CHECKING:  # pragma: no cover
    from .hr import HRDesk

log = logging.getLogger("agentco.vacancies")
DAY = 86400
TEAM_SYSTEM = "You invent one job applicant for a workplace roleplay. Output ONLY a JSON object, no prose."


class Vacancies:
    def __init__(self, hr: "HRDesk"):
        self.hr = hr
        self.w = hr.w
        self.s = hr.s
        self.state = hr.state

    # --- storage (key/value, no schema change) ---------------------------------------------
    def all(self) -> list[dict]:
        raw = self.state.get("vacancies")
        return json.loads(raw) if raw else []

    def _save(self, items: list[dict]) -> None:
        self.state.put("vacancies", json.dumps(items))

    def get(self, vid: int) -> dict | None:
        return next((v for v in self.all() if v["id"] == vid), None)

    def _update(self, vac: dict) -> None:
        self._save([vac if v["id"] == vac["id"] else v for v in self.all()])

    def open_ones(self) -> list[dict]:
        return [v for v in self.all() if v["status"] in ("open", "review")]

    def _manager(self, vac: dict) -> Agent | None:
        return self.w.teams.lead(vac.get("manager"))  # if they left, whoever took over the team

    # --- opening -----------------------------------------------------------------------------
    def open(self, kind: str, role: str, manager: Agent | None = None, count: int = 1) -> tuple[dict | None, str]:
        st = self.s.settings
        own = kind == "team" and self.hr.lead.on  # a supervisor's own business: not limited by what you have open
        if not own and sum(not (v["kind"] == "team" and self.hr.lead.on) for v in self.open_ones()) >= st.max_vacancies:
            return None, f"There are already {st.max_vacancies} open vacancies (`max_vacancies`). Wait for those or close one with `/closevacancy`."
        if kind == "agent":
            pending = sum(v["count"] - v["filled"] for v in self.open_ones() if v["kind"] == "agent")
            if self.hr.headcount() + self.hr.offers.count() + pending + count > st.max_staff:
                return None, f"The company is at its limit of {st.max_staff} people (`max_staff`), counting open vacancies."
        else:
            queued = sum(v["count"] - v["filled"] for v in self.open_ones() if v["manager"] and self._manager(v) is manager)
            if self.w.teams.size(manager) + self.hr.offers.count(manager) + queued + count > st.max_team_size:
                return None, f"{manager.name}'s team would pass its limit of {st.max_team_size} people (`max_team_size`)."
        now = self.w.now()
        n = max(1, st.vacancy_applicants)
        days = max(0.01, st.vacancy_days)
        seq = int(self.state.get("vacancy_seq", "0")) + 1
        self.state.put("vacancy_seq", str(seq))
        vac = {
            "id": seq, "kind": kind, "role": role, "manager": manager.id if manager else None, "count": count, "filled": 0,
            "opened": now, "deadline": now + days * DAY, "seen": 0, "status": "open", "applicants": [], "proposals": [],
            "arrivals": sorted(now + self.w.rng.uniform(0.08, 0.8) * days * DAY for _ in range(n)),
        }
        self._save(self.all() + [vac])
        if not own:  # a supervisor's own vacancy is in the log as their decision
            self.w.happened("hiring", f"A vacancy opened: {self.describe(vac)}", manager.name if manager else "")
        return vac, ""

    def describe(self, vac: dict) -> str:
        who = self._manager(vac)
        where = f" on {who.name}'s team" if who else ""
        many = f"{vac['count']} x " if vac["count"] > 1 else ""
        return f"#{vac['id']} {many}{vac['role']}{where}"

    def opened_text(self, vac: dict) -> str:
        days = self.s.settings.vacancy_days
        span = f"{days:g} day{'s' if days != 1 else ''}"
        return (
            f"📢 **Vacancy {self.describe(vac)}** is open for {span}. Applications arrive over that time; HR then brings you a "
            f"shortlist and you choose. Nobody is hired before that."
        )

    # --- applicants -------------------------------------------------------------------------------
    async def _applicant(self, vac: dict) -> dict | None:
        """Invent one applicant (one retry), checked by code. None if the model gave nothing usable."""
        hr = self.hr
        st = self.s.settings
        have = vac["applicants"]
        for _ in range(2):
            try:
                if vac["kind"] == "agent":
                    note = "; ".join(f"{a['name']} ({a['role']})" for a in have)
                    prompt = hr.hire_prompt(vac["role"]) + (f"\nOther applicants for this job so far (this one must be clearly different): {note}" if note else "")
                    d = parse_json(await self.w.complete(st.main_model, hr_system(), prompt, 700, what=f"Makes up an applicant for {vac['role']}"))
                    spec = hr.sanitize_candidate(d, vac["role"])
                    if spec and any(spec["id"] == a["id"] or spec["name"].lower() == a["name"].lower() for a in have):
                        spec = None
                    if spec and first_name(spec["name"]).lower() in {first_name(a["name"]).lower() for a in have}:
                        spec = None
                else:
                    m = self._manager(vac)
                    if m is None:
                        return None
                    t = self.w.teams
                    avoid = {first_name(a["name"]).lower() for a in have}
                    d = parse_json(await self.w.complete(st.chatter_model, TEAM_SYSTEM, t.applicant_prompt(m, vac["role"], [f"{a['name']} ({a['role']})" for a in have]), 600,
                                                            what=f"Makes up an applicant for {vac['role']}"))
                    people = t.sanitize_people(d, m, 1, avoid)
                    spec = people[0] if people else None
                    if spec:
                        spec["salary"] = t.pay(m)
            except Exception:
                log.exception("Applicant generation failed")
                return None
            if spec:
                return spec
        return None

    async def step(self) -> bool:
        """Scheduler hook (work hours): let applications arrive, and present a shortlist when it is time."""
        w, st = self.w, self.s.settings
        did = False
        for vac in [v for v in self.all() if v["status"] == "open"]:
            now = w.now()
            if await self._orphaned(vac):
                did = True
                continue
            closed = False
            while vac["seen"] < len(vac["arrivals"]) and vac["arrivals"][vac["seen"]] <= now:
                vac["seen"] += 1
                spec = await self._applicant(vac)
                if (self.get(vac["id"]) or {}).get("status") != "open":  # the boss closed it while we were busy
                    closed = True
                    break
                if spec:
                    vac["applicants"].append(spec)
                    self._update(vac)
                    did = True
                else:
                    self._update(vac)
                if len(vac["applicants"]) >= max(1, st.vacancy_applicants):
                    break
            if closed:
                continue
            if await self._orphaned(vac):  # the supervisor left just now
                did = True
                continue
            if len(vac["applicants"]) >= max(1, st.vacancy_applicants) or (now >= vac["deadline"] and vac["seen"] >= len(vac["arrivals"])):
                if vac["kind"] == "team" and self.hr.lead.on:  # their supervisor chooses, you are not asked
                    if not w.absence((m := self._manager(vac)).id):
                        await self.hr.lead.choose(vac, m)
                    continue
                if w.absence(self.hr.agent.id) and now < vac["deadline"] + DAY:
                    continue  # HR is out: the shortlist waits for them (up to a day past the deadline)
                if vac["applicants"]:
                    await self.present(vac)
                else:
                    vac["status"] = "closed"
                    self._update(vac)
                    home = self.hr.dm()
                    if home:
                        w.tell(home, self.hr.agent, f"Nobody applied for the {vac['role']} job, so you closed the vacancy. It could be opened again with a different description.")
                did = True
        return did

    async def _orphaned(self, vac: dict) -> bool:
        """A team vacancy whose team no longer exists is closed instead of being presented."""
        if vac["kind"] != "team" or self._manager(vac):
            return False
        self.close(vac["id"])
        if (home := self.hr.dm()):
            self.w.tell(home, self.hr.agent, f"You closed the vacancy for {vac['role']}: that team no longer exists.")
        return True

    def again(self, vac: dict) -> None:
        """Nobody (or not enough) was found: a new round of applications."""
        for pid in vac["proposals"]:
            if (row := self.state.proposal(pid)) and row["status"] == "pending":
                self.state.decide_proposal(pid, "declined", self.w.now())
        now, length = self.w.now(), max(0.01, self.s.settings.vacancy_days) * DAY
        vac |= {"status": "open", "applicants": [], "proposals": [], "seen": 0, "deadline": now + length,
                "arrivals": sorted(now + self.w.rng.uniform(0.08, 0.8) * length for _ in range(max(1, self.s.settings.vacancy_applicants)))}
        self._update(vac)

    # --- the shortlist -----------------------------------------------------------------------------
    def _proposal_for(self, vac: dict, spec: dict) -> tuple[str, str, dict, str]:
        """(kind, summary, payload, facts line) for one applicant."""
        pay = f", asking {_money(spec['salary'])}/year" if spec.get("salary") else ""
        if vac["kind"] == "agent":
            up = self.s.agent(spec["reports_to"])
            summary = f"Hire {spec['name']} as {spec['role']} (reports to {up.name if up else 'you'}{pay.replace('asking ', '')}) [vacancy #{vac['id']}]"
            return "hire", summary, {**spec, "vacancy": vac["id"]}, f"{spec['name']}, {spec['role']}{pay}. {spec['personality']}"
        m = self._manager(vac)
        summary = f"Hire {spec['name']} as {spec['role']} on {m.name}'s team{pay.replace('asking ', '')} [vacancy #{vac['id']}]"
        payload = {"vacancy": vac["id"], "manager_id": m.id, "person": {k: spec[k] for k in ("id", "name", "role", "personality", "voice")}, "salary": spec.get("salary", 0)}
        return "teamhire", summary, payload, f"{spec['name']}, {spec['role']}{pay}. {spec['personality']}"

    def _row_for(self, vac: dict, spec: dict):
        """This applicant's proposal, if they have one already."""
        for pid in vac["proposals"]:
            if (row := self.state.proposal(pid)):
                p = json.loads(row["payload"])
                if (p.get("person") or p)["id"] == spec["id"]:
                    return row
        return None

    def invite(self, ref: str) -> int | None:
        """You want to talk to an applicant before the vacancy closes: they get their proposal now, and it stays open for others."""
        ref = " ".join(str(ref).lower().split())
        hits = [
            (v, spec) for v in self.all() if v["status"] == "open" for spec in v["applicants"]
            if ref and (ref == spec["name"].lower() or ref in spec["name"].lower().split()) and not self._row_for(v, spec)
        ]
        if len(hits) != 1:
            return None
        vac, spec = hits[0]
        kind, summary, payload, _ = self._proposal_for(vac, spec)
        pid = self.state.add_proposal(self.w.now(), kind, None, json.dumps(payload), summary)
        vac["proposals"].append(pid)
        self._update(vac)
        return pid

    async def present(self, vac: dict) -> None:
        hr, w = self.hr, self.w
        vac["status"] = "review"
        lines, notes = [], []
        early = []  # met before the vacancy closed
        for spec in vac["applicants"]:
            kind, summary, payload, line = self._proposal_for(vac, spec)
            if (row := self._row_for(vac, spec)):
                if row["status"] != "pending":
                    continue  # already turned down (or hired)
                pid, summary = row["id"], row["summary"]
                early.append(pid)
            else:
                pid = self.state.add_proposal(w.now(), kind, None, json.dumps(payload), summary)
                vac["proposals"].append(pid)
            lines.append(f"- {line}")
            notes.append(f"Proposal #{pid}: {summary}")
        if not lines:  # everyone who applied has been turned down already
            vac["status"] = "closed"
            self._update(vac)
            if (home := hr.dm()):
                w.tell(home, hr.agent, f"The vacancy for {vac['role']} has closed and nobody else applied.")
            return
        self._update(vac)
        n, want = len(lines), vac["count"] - vac["filled"]
        facts = (
            f"The vacancy for {self.describe(vac)} has closed. {n} applicant{'s' if n != 1 else ''}:\n" + "\n".join(lines)
            + f"\nThe boss may hire {'one of them' if want == 1 else f'up to {want} of them'}. Tell the boss in your own words who "
            "stands out and why, using only what is written above; do not invent facts about the applicants."
            + (" Say who you would like to interview before deciding, and ask if the boss wants to be there." if self.w.meetings.available else "")
        )
        ch = hr.dm()
        if not ch:
            return
        async with w.locks[ch.id]:
            said = None
            if not w.paused and not w.absence(hr.agent.id):
                said = await w.speak(hr.agent, ch, "hr_post", subject=facts)
            w.mail.proposals([p for p in vac["proposals"] if p not in early and self.state.proposal(p)["status"] == "pending"], f"Applicants for {self.describe(vac)}", (said or "The vacancy has closed.") + "\n\n" + "\n".join(lines))
            if said is None and not w.mail.open:
                await w.say(ch.id, hr.agent, "The applications are in:\n" + "\n".join(lines) + "\nWho should it be?")
            self.state.add_message(ch.id, "system", "HR", "system", f"Shortlist for vacancy #{vac['id']}: " + "; ".join(notes), False, ts=w.now())

    # --- decisions ---------------------------------------------------------------------------------
    def on_decision(self, payload: dict, approved: bool) -> str:
        """Called after a vacancy proposal was approved or declined. Returns an extra line for the outcome message."""
        vac = self.get(int(payload.get("vacancy", 0) or 0)) if payload.get("vacancy") else None
        if not vac or vac["status"] not in ("open", "review"):
            return ""
        out = ""
        if approved:
            vac["filled"] += 1
        pending = [p for p in vac["proposals"] if (row := self.state.proposal(p)) and row["status"] == "pending"]
        if vac["filled"] >= vac["count"]:
            for pid in pending:
                self.state.decide_proposal(pid, "declined", self.w.now())
            vac["status"] = "filled"
            out = f"\nVacancy #{vac['id']} is filled" + (f"; the other {len(pending)} applicant(s) were turned down." if pending else ".")
        elif not pending and vac["status"] == "review":  # still open: more may apply
            vac["status"] = "closed"
            out = f"\nVacancy #{vac['id']} is closed" + (f" with {vac['filled']} of {vac['count']} positions filled." if vac["filled"] else ": nobody was hired.")
        self._update(vac)
        return out

    def close(self, vid: int) -> str:
        vac = self.get(vid)
        if not vac or vac["status"] not in ("open", "review"):
            return f"There is no open vacancy #{vid}."
        for pid in vac["proposals"]:
            if (row := self.state.proposal(pid)) and row["status"] == "pending":
                self.state.decide_proposal(pid, "declined", self.w.now())
        vac["status"] = "closed"
        self._update(vac)
        return f"Vacancy {self.describe(vac)} closed; any applicants were turned down."

    # --- display ------------------------------------------------------------------------------------
    def text(self) -> str:
        items = self.open_ones()
        if not items:
            return "No open vacancies."
        out = []
        for v in items:
            state = "shortlist ready, waiting for your decision" if v["status"] == "review" else f"{len(v['applicants'])} applicant(s) so far, closes in {max(0, (v['deadline'] - self.w.now()) / 3600):.0f} h"
            names = ", ".join(a["name"] for a in v["applicants"] if not (row := self._row_for(v, a)) or row["status"] == "pending")
            out.append(f"- {self.describe(v)}: {state}" + (f" ({names})" if names else ""))
        return "\n".join(out)


def _money(v: float) -> str:
    return f"{v:,.0f}"


def hr_system() -> str:
    from .hr import HIRE_SYSTEM

    return HIRE_SYSTEM


def parse_json(raw: str):
    from .hr import parse_json as _p

    return _p(raw)
