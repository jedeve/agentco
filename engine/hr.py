"""HR desk: hiring, firing, performance reviews, promotions, pay and work-life balance.

The split is the same as everywhere else in the engine: the model invents people and writes the words, code owns
the numbers, the rules and the state. Every consequential change (hire, fire, promotion, raise, another supervisor, perk, sending someone home to rest)
is a *proposal* that waits for you: `/approve <id>` or `/decline <id>`. Nothing happens to anyone before that.
Discord-free, so it is testable."""
from __future__ import annotations

import calendar
import json
import logging
import re
import statistics
from datetime import datetime, timedelta
from datetime import time as dtime
from typing import TYPE_CHECKING

from .lead import Lead
from .offers import Offers
from .records import below
from .vacancies import Vacancies
from .scenario import ID_RE, PLAYER, Agent, Channel, ScenarioError, compute_ranks
from .teams import first_name

if TYPE_CHECKING:  # pragma: no cover
    from .world import World

log = logging.getLogger("agentco.hr")

DAY = 86400
HR_MODES = {"relay", "hr_post", "welcome", "paytalk", "farewell", "news", "teamnews"}

# (weight, instruction) per mode, merged into World.LENGTHS
HR_LENGTHS = {
    "relay": [(1, "SHORT: up to two short sentences.")],
    "hr_post": [
        (45, "SHORT: up to two short sentences."),
        (45, "MEDIUM: up to three short sentences."),
        (10, "LONGER: up to four short sentences, because there is a lot to say."),
    ],
    "welcome": [
        (40, "MEDIUM: up to three short sentences."),
        (60, "LONGER: up to four short sentences."),
    ],
    "paytalk": [
        (40, "SHORT: up to two short sentences."),
        (60, "MEDIUM: up to three short sentences."),
    ],
    "farewell": [
        (50, "SHORT: up to two short sentences."),
        (50, "MEDIUM: up to three short sentences."),
    ],
    "teamnews": [
        (50, "SHORT: up to two short sentences."),
        (50, "MEDIUM: up to three short sentences."),
    ],
    "news": [
        (35, "TINY: 1-6 words, a reaction."),
        (50, "SHORT: one short sentence."),
        (15, "MEDIUM: up to two short sentences."),
    ],
}

HIRE_SYSTEM = "You invent one job candidate for a workplace roleplay. Output ONLY a JSON object, no prose."
REVIEW_SYSTEM = "You write a fair, specific performance review for a character in a workplace roleplay. Output ONLY a JSON object, no prose."
WELLBEING_SYSTEM = "You are an HR manager deciding whether the team needs a morale perk or someone needs time off. Output ONLY a JSON object, no prose."

ACTION_RE = re.compile(r"\[\[\s*HR\s*:\s*(.*?)\]\]", re.I | re.S)

ACTION_RULE = (
    "ACTIONS: you can act on the boss's request by ending your reply with one marker per action (at most 2), after your normal "
    "reply: [[HR: hire | what kind of person]] (opens a vacancy; applicants come later)  "
    "[[HR: teamhire | supervisor id | how many | what kind of people]] (people for a team; also a vacancy)  "
    "[[HR: teamcut | supervisor id | how many, or a team member's name | reason]]  [[HR: fire | person id | reason]]  [[HR: review | person id]]  "
    "[[HR: promote | person id | new role | raise percent or 0]]  [[HR: raise | person id | percent]]  "
    "[[HR: move | person id, or several with commas | id of their new supervisor, or player for the boss]] (they get another supervisor; their own team comes along. Give "
    "everybody who goes to the same supervisor in ONE marker. Anybody can get people, also somebody on a team: they then lead a team of their own and keep reporting to their own supervisor)  "
    "[[HR: interview | applicant's name or proposal number | when, like: tomorrow 10:00, in 20 minutes or now | with me or without me]] (someone who applied, also before the vacancy closes; "
    "\"with me\" if the boss wants to be there themselves)  "
    "[[HR: approve | proposal number]]  [[HR: decline | proposal number]]. "
    "Add a marker ONLY when the boss's LAST message clearly asks for that. A question, a doubt or a 'maybe we should' is not a request: "
    "talk it through instead. Nobody is hired on the spot: a hire request only opens a vacancy that applicants answer over the next "
    "days, then you bring a shortlist. Approving an applicant sends them the offer with the contract, so use it when the boss says to offer "
    "someone the job or send them a contract; it does not make them a colleague yet. approve/decline only when the boss clearly says yes or no to that specific waiting proposal "
    "(see PROPOSALS WAITING). hire/fire/review/promote/raise/move only prepare a proposal for the boss to confirm, so say you will "
    "prepare it, never that it is done. Never mention the marker."
)

HR_RULES = (
    "HR RULES\n"
    "- When the boss approves a promotion, the letter goes out by mail by itself, to them and to the boss. It holds the new role, the supervisor and the pay, nothing else. "
    "You can't send other letters, so never say that you did.\n"
    "- You prepare things; only the boss decides. Hiring, firing, promotions, raises, moves to another supervisor, perks and sending someone home to rest happen ONLY when the boss "
    "has said yes to it. (Vacation days people ask for are decided by their supervisor and whoever looks after days off; the boss decides only for the people who report to them directly.) Never say something has been done unless the boss agreed to it in the chat. Ask for that yes in ordinary words.\n"
    "- When the boss asks for one of these, you prepare a proposal; when they then say yes or no to it, it is carried out or dropped.\n"
    "- Nobody is hired out of thin air: every hire starts as a vacancy, applicants arrive over the following days, you present a "
    "shortlist, and the boss picks.\n"
    "- The boss's yes only sends that person the offer and the contract. They still have to accept and name their first day; you hear that "
    "from them later and then tell the boss. Until that first day they don't work here: they are in no channel and read nothing here, so "
    "don't welcome them, address them or say they joined, and never guess their answer or start date (see OFFERS OUT). You can't change a "
    "start date or withdraw an offer.\n"
    "- Use only the facts and numbers given to you (the roster, pay, reviews, proposals). Never invent a salary, rating or date.\n"
    "- Keep people's pay and reviews confidential: you discuss them with the boss, not in public channels."
)

PAY_BANDS = {3: 3, 4: 6, 5: 10}  # review rating -> suggested raise in percent


class HRError(Exception):
    """A proposal that can no longer be carried out (the person left, the roster is full...)."""


def _and(names: list[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def one_move(actions: list[str]) -> list[str]:
    """Several people to the same supervisor is one decision, also when it was written as a marker for each."""
    out, to = [], {}
    for raw in actions:
        verb, *args = [x.strip() for x in raw.split("|")]
        if verb.lower() == "move" and len(args) > 1:
            if (key := args[1].lower().lstrip("@")) in to:
                out[to[key]][1] += f", {args[0]}"
                continue
            to[key] = len(out)
        out.append([verb, *args])
    return [" | ".join(x) for x in out]


def agent_spec(a: Agent) -> dict:
    return {
        "id": a.id, "name": a.name, "role": a.role, "personality": a.personality, "reports_to": a.reports_to,
        "channels": [c for c in a.channels if not c.startswith("dm-")], "voice": a.voice, "quirks": a.quirks,
        "salary": a.salary, "avatar": a.avatar, "staff": a.staff,
    }


def agent_from_spec(d: dict) -> Agent:
    return Agent(
        id=d["id"], name=d["name"], role=d["role"], personality=d["personality"], reports_to=d.get("reports_to") or PLAYER,
        channels=list(d.get("channels") or []), avatar=d.get("avatar"), voice=d.get("voice", ""),
        quirks=list(d.get("quirks") or []), salary=float(d.get("salary") or 0), staff=bool(d.get("staff")),
    )


def parse_json(raw: str) -> dict | None:
    start, end = raw.find("{"), raw.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        d = json.loads(raw[start : end + 1])
    except ValueError:
        return None
    return d if isinstance(d, dict) else None


def money(v: float) -> str:
    return f"{v:,.0f}"


class HRDesk:
    def __init__(self, world: "World"):
        self.w = world
        self.s = world.s
        self.state = world.state
        self.vac = Vacancies(self)
        self.offers = Offers(self)
        self.lead = Lead(self)

    # --- who is HR ------------------------------------------------------
    @property
    def agent(self) -> Agent | None:
        return next((a for a in self.s.agents if a.hr), None)

    @property
    def enabled(self) -> bool:
        return self.agent is not None

    def find(self, text: str) -> Agent | None:
        """An agent by exact id, otherwise by a name or role the text mentions (only if it is unambiguous)."""
        text = (text or "").strip().lower()
        if (a := self.s.agent(text)):
            return a
        hits = self.w.mentioned(self.s.agents, text)
        return hits[0] if len(hits) == 1 else None

    def dm(self, a: Agent | None = None) -> Channel | None:
        """The private channel with this person (default HR). Without DMs it falls back to a private back-channel,
        and only as a last resort to a public one: pay and reviews must not land in front of the whole company."""
        a = a or self.agent
        dm = self.s.channel(f"dm-{a.id}") if a else None
        if dm:
            return dm
        private = [c for c in self.s.channels if c.private and not c.agent and self.s.members(c.id)]
        return (private[0] if private else None) or self.announce_channel()

    def announce_channel(self) -> Channel | None:
        """Where company-wide people news is shared: the public channel HR is in that has the most people."""
        hr = self.agent
        public = [c for c in self.s.channels if not c.private and self.s.members(c.id)]
        mine = [c for c in public if hr and c.id in hr.channels]
        pool = mine or public
        return max(pool, key=lambda c: len(self.s.members(c.id)), default=None)

    # --- roster: applying what the database says on top of the yaml --------
    def sync_roster(self) -> None:
        """Called once at start. The yaml is the starting roster; hires, firings, promotions and raises live in the
        database, so a restart keeps them."""
        now = self.w.now()
        for a in self.s.agents:
            self.state.ensure_person(a.id, now, a.salary)
        for r in self.state.people():
            a = self.s.agent(r["id"])
            if r["status"] == "left":
                if a:
                    self.s.agents.remove(a)
                self.s.channels = [c for c in self.s.channels if c.agent != r["id"]]
                continue
            if a is None and r["spec"]:
                a = agent_from_spec(json.loads(r["spec"]))
                self.s.agents.append(a)
            if a is None:
                continue
            if r["role"]:
                a.role = r["role"]
            if r["reports_to"]:
                a.reports_to = r["reports_to"]
            if r["last_raise_ts"] is None:  # never raised: the yaml (or the hire's offer) is still the truth
                if abs(a.salary - r["salary"]) > 1e-9:
                    self.state.update_person(a.id, salary=a.salary)
            else:
                a.salary = r["salary"]
        ids = {a.id for a in self.s.agents}
        for a in self.s.agents:
            if a.reports_to != PLAYER and a.reports_to not in ids:
                a.reports_to = PLAYER
        compute_ranks(self.s.agents)

    # --- facts ----------------------------------------------------------
    def tenure_days(self, aid: str) -> int:
        r = self.state.person(aid)
        return int((self.w.now() - r["hired_ts"]) / DAY) if r else 0

    def monthly_payroll(self) -> float:
        """Everyone on the payroll: the named characters and the people on their teams."""
        return (sum(a.salary for a in self.s.agents) + self.w.teams.payroll_yearly()) / 12

    def _age(self, ts: float | None, never: str = "never") -> str:
        from .world import fmt_dur

        return never if ts is None else f"{fmt_dur(self.w.now() - ts)} ago"

    def person_line(self, a: Agent) -> str:
        r = self.state.person(a.id)
        rating = f"{r['rating']}/5 ({self._age(r['last_review_ts'])})" if r and r["rating"] else "not reviewed yet"
        raised = self._age(r["last_raise_ts"], "no raise yet") if r else "?"
        up = self.s.agent(a.reports_to)
        return (
            f"{a.name} ({a.role}; reports to {up.name if up else 'the boss'}): salary {money(a.salary)}/year, "
            f"{self.tenure_days(a.id)} days here, review {rating}, last raise: {raised}"
        )

    def prompt_section(self, a: Agent) -> str:
        """Extra system-prompt text: everyone knows their own pay, a supervisor that of everybody below them; HR knows the whole roster."""
        r = self.state.person(a.id)
        out = []
        if r and (a.salary > 0 or r["rating"]):
            bits = []
            if a.salary > 0:
                bits.append(f"Your salary is {money(a.salary)} per year; last raise: {self._age(r['last_raise_ts'], 'none since you joined')}.")
            if r["rating"]:
                bits.append(f"Your latest performance review gave you {r['rating']}/5.")
            out.append("YOUR PAY AND REVIEWS (private; mention only when it is relevant)\n" + " ".join(bits))
        if not a.hr and (team := [m for m in self.s.agents if m.id != a.id and m.salary > 0 and below(self.w, a.id, m.id)]):
            out.append("PAY OF THE PEOPLE BELOW YOU (confidential, exact; only for the boss, HR and the supervisors above them, never where others can read it)\n"
                       + "; ".join(f"{m.name} {money(m.salary)}" for m in team) + " (per year)")
        if a.hr:
            roster = "\n".join(f"- {self.person_line(m)}" for m in self.s.agents if m.id != a.id)
            pending = "\n".join(f"- #{p['id']}: {p['summary']}" for p in self.state.pending_proposals()) or "- none"
            pay = f" Monthly payroll: {money(self.monthly_payroll())}." if self.s.settings.payroll_stat else ""
            teams = self.w.teams
            tl = "\n".join(
                f"- {m.name}'s team: {teams.size(m)} people at {money(teams.pay(m))}/year each; id {m.id}" for m in teams.managers()
            ) if self.s.settings.teams_enabled else ""
            roster += ("\nTEAMS BELOW THEM (headcount is part of the payroll)\n" + tl) if tl else ""
            roster += f"\nVACANCIES\n{self.vac.text()}\nOFFERS OUT (not colleagues yet)\n{self.offers.text() or '- none'}"
            if self.lead.on:
                roster += ("\nWHAT SUPERVISORS DECIDED ABOUT THEIR OWN TEAMS (they don't need the boss for that: hiring, raises and letting people go on a team is up to its supervisor, "
                           "and you only do the paperwork. The rules below are about everyone else)\n" + ("\n".join(self.lead.lines()) or "- nothing yet"))
            out.append(f"THE ROSTER (confidential, exact)\n{roster}\n{pay}\nPROPOSALS WAITING FOR THE BOSS\n{pending}\n\n{HR_RULES}")
        return "\n\n".join(out)

    def task_text(self, a: Agent, mode: str, subject: str | None) -> str:
        from .world import MUST

        if mode == "relay":
            return (
                f"Let the boss (or the channel) know the following, the way you would mention it to a colleague. Use only these facts, "
                f"keep every name, day and time exact, and leave out list numbers and commands:\n{subject}{MUST}"
            )
        if mode == "hr_post":
            return (
                f"{'You are the HR person' if a.hr else 'You look after this in the company'}. Tell the right people the following in your own words, using ONLY the facts here "
                f"(no new numbers, names or reasons):\n{subject}\nBe professional but human and stay in character.{MUST}"
            )
        if mode == "welcome":
            return (
                f"It is your first day at {self.s.company} and HR just announced you. Introduce yourself to the team in your own voice: "
                f"your name, your role, a little about your background and what you'll be working on ({subject}). "
                f"Say it the way a real new colleague would, a bit nervous or confident as suits you, not like a CV. "
                f"Don't invent employers or credentials beyond what your personality suggests.{MUST}"
            )
        if mode == "paytalk":
            return (
                f"You want to talk to the boss about your pay. Facts: {subject}\nRaise it privately and in character (hopeful, "
                f"awkward, blunt, or businesslike, whatever fits you). Don't demand a number.{MUST}"
            )
        if mode == "farewell":
            return (
                f"The boss has decided to let you go. {subject}\nWrite your last private message to the boss, in character "
                f"(dignified, bitter, stunned, relieved...). No threats.{MUST}"
            )
        if mode == "teamnews":
            return f"Something happened on your team. Tell the channel in your own words, using ONLY these facts (no new names or numbers): {subject}{MUST}"
        if mode == "news":
            return f"News about you, privately from HR/the boss: {subject}\nReact in your own voice.{MUST}"
        raise KeyError(mode)

    # --- money ----------------------------------------------------------
    async def payroll_step(self) -> None:
        """Once a month the salaries leave the payroll stat. Silent; the Changes ledger shows it. The very first month
        only the days that are left are paid, so a company that starts on the 28th does not pay two months in a week."""
        stat = self.s.settings.payroll_stat
        if not stat:
            return
        t = self.w.local_now()
        key = f"payroll:{t:%Y-%m}"
        if self.state.get(key) is not None:
            return
        first = not self.state.has_prefix("payroll:")
        self.state.put(key, "1")
        days = calendar.monthrange(t.year, t.month)[1]
        share = (days - t.day + 1) / days if first else 1.0
        total = round(self.monthly_payroll() * share)
        if total > 0:
            self.w.apply_effects({stat: -total}, f"Payroll for {t:%B %Y}" + (" (from today)" if share < 1 else ""))

    def _pay_stat(self) -> str | None:
        stat = self.s.settings.payroll_stat
        return stat if stat in self.state.stats() else None

    # --- proposals --------------------------------------------------------
    def pending_for(self, kind: str, agent_id: str | None) -> dict | None:
        return next((p for p in self.state.pending_proposals() if p["kind"] == kind and p["agent_id"] == agent_id), None)

    async def propose(self, kind: str, agent_id: str | None, payload: dict, summary: str, facts: str, auto: bool = False, who: Agent | None = None) -> int | None:
        """File a proposal and have HR (or `who`) present it in their private channel with you. Autonomous ones respect max_pending."""
        if auto and len(self.state.pending_proposals()) >= self.s.settings.max_pending:
            return None
        pid = self.state.add_proposal(self.w.now(), kind, agent_id, json.dumps(payload), summary)
        who = who or self.agent
        self.w.happened("people", f"{who.name if who else 'HR'} asks for your decision: {summary}", who.name if who else "", facts)
        self.w.schedule(self._present(pid, summary, facts, who))
        return pid

    async def _present(self, pid: int, summary: str, facts: str, who: Agent | None = None) -> None:
        hr = who or self.agent
        ch = self.dm(hr)
        if not (hr and ch):
            return
        async with self.w.locks[ch.id]:
            said = None
            if not self.w.paused:
                said = await self.w.speak(hr, ch, "hr_post", subject=(
                    f"{facts}\nIt needs the boss's decision: ask in your own words whether to go ahead, as you would in any chat "
                    "(no proposal numbers, no commands)."))
            self.w.mail.proposals([pid], summary, said or "", hr)
            if said is None:  # HR can't talk right now: don't let the question get lost
                await self.w.say(ch.id, hr, f"{summary}. Shall I go ahead?")
            self.state.add_message(ch.id, "system", "HR", "system", f"Proposal #{pid} ({summary}) is waiting for the boss's decision.", False, ts=self.w.now())

    def resolve_pending(self, pid: int | None) -> tuple[int | None, str]:
        """Which proposal does /approve mean? The given one, or the only one waiting."""
        pending = self.state.pending_proposals()
        if pid is not None:
            return pid, ""
        if not pending:
            return None, "Nothing is waiting for a decision."
        if len(pending) > 1:
            return None, "Several proposals are waiting, say which:\n" + "\n".join(f"#{p['id']}: {p['summary']}" for p in pending)
        return pending[0]["id"], ""

    def decide(self, pid: int, approve: bool) -> str:
        """Carry out or drop a proposal. State changes happen right now; the talking (announcements, reactions) is scheduled."""
        row = self.state.proposal(pid)
        if row is None:
            return f"There is no proposal #{pid}."
        if row["status"] != "pending":
            return f"Proposal #{pid} was already {row['status']}."
        p = json.loads(row["payload"])
        if not approve:
            self.state.decide_proposal(pid, "declined", self.w.now())
            if (coro := self._declined(row["kind"], p)):
                self.w.schedule(coro)
            return f"Declined #{pid}: {row['summary']}" + self.vac.on_decision(p, False)
        try:
            after = getattr(self, f"_do_{row['kind']}")(p)
        except HRError as e:
            self.state.decide_proposal(pid, "declined", self.w.now())
            return f"Could not carry out #{pid}, so it was dropped: {e}" + self.vac.on_decision(p, False)
        self.state.decide_proposal(pid, "approved", self.w.now())
        if after:
            self.w.schedule(after)
        sent = ""
        if row["kind"] in ("hire", "teamhire"):
            sent = f"\nThe offer and contract are on their way to {(p.get('person') or p)['name']}. They have not accepted yet; HR tells you when they do and when they start."
        return f"Approved #{pid}: {row['summary']}" + sent + self.vac.on_decision(p, True)

    # --- carrying out approved proposals ------------------------------------
    def _person(self, p: dict) -> Agent:
        a = self.s.agent(p.get("agent_id", ""))
        if a is None:
            raise HRError("that person no longer works here")
        return a

    def _do_hire(self, p: dict) -> None:
        """Your yes: the offer goes out. They join on their first day (engine/offers.py)."""
        self._id_free(p)
        if any(self.offers.person(o)["id"] == p["id"] for o in self.offers.all()):
            raise HRError(f"there is already an offer out to someone with the id '{p['id']}'")
        if self.headcount() + self.offers.count() >= self.s.settings.max_staff:
            raise HRError(f"the company is at its limit of {self.s.settings.max_staff} people")
        self.offers.send("hire", p)

    def headcount(self) -> int:
        """Everyone except the people on a team, who have a limit of their own."""
        return sum(not a.staff for a in self.s.agents)

    def _id_free(self, p: dict) -> None:
        if self.s.agent(p["id"]) or self.state.person(p["id"]):
            raise HRError(f"the id '{p['id']}' is already taken")

    def _join_hire(self, p: dict):
        """Their first day: from now on they are a colleague."""
        self._id_free(p)
        a = agent_from_spec(p)
        if not self.s.agent(a.reports_to):  # their manager left in the meantime
            a.reports_to = PLAYER
        a.channels = [c for c in a.channels if (ch := self.s.channel(c)) and not ch.private]
        self.state.ensure_person(a.id, self.w.now(), a.salary, spec=json.dumps(agent_spec(a)))
        self.s.agents.append(a)
        self.w.chans.joined(a)
        try:
            compute_ranks(self.s.agents)
        except ScenarioError as e:  # cannot happen for a new leaf, but never leave the roster broken
            self.s.agents.remove(a)
            raise HRError(str(e))
        if self.s.settings.memory_enabled:
            self.state.add_memory("*", f"{a.name} joined as {a.role}.", 2, self.w.now())
            if p.get("interview"):
                self.state.add_memory(a.id, f"My job interview here, as the notes put it: {p['interview']}", 3, self.w.now())
        up = self.s.agent(a.reports_to)
        facts = f"{a.name} has joined today as {a.role}, reporting to {up.name if up else 'the boss'}. Welcome them to the team."
        intro = f"you are the new {a.role} and report to {up.name if up else 'the boss'}"
        return self._after_hire(a, facts, intro)

    async def _after_hire(self, a: Agent, facts: str, intro: str) -> None:
        if self.w.roster_changed:
            await self.w.roster_changed()
        ch = self.announce_channel()
        if ch and ch.id in a.channels:
            await self._moment(ch, facts, person=a, person_mode="welcome", person_subject=intro, reactors=2, chance=0.85)

    def _do_fire(self, p: dict):
        a = self._person(p)
        if a.hr:
            raise HRError("HR cannot be let go")
        reason = str(p.get("reason") or "no reason given")
        dm = self.s.channel(f"dm-{a.id}")
        stat = self._pay_stat()
        severance = self._fire_severance(a)
        teams = self.w.teams
        if self._team_size(a):
            if (to := teams.successor_for(a)):
                teams.hand_over(a, to)
            else:
                teams.disband(a)
        to = teams.successor_for(a)
        if to and teams.agents_of(a):
            teams.follow(a, to)
        for r in self.s.reports_of(a.id):  # their team goes to whoever takes it over, the others move up to their manager
            r.reports_to = to.id if r.staff and to else a.reports_to
            fields = {"reports_to": r.reports_to}
            if r.staff and r.reports_to == PLAYER:  # directly below you: from now on HR and you look after them
                r.staff = False
                fields["spec"] = json.dumps(agent_spec(r))
            self.state.update_person(r.id, **fields)
        self.state.update_person(a.id, status="left", left_ts=self.w.now(), left_reason=reason)
        self.w.happened("people", f"{a.name} ({a.role}) was let go: {reason}", a.name)
        self.s.agents.remove(a)
        self.s.channels = [c for c in self.s.channels if c.agent != a.id]
        compute_ranks(self.s.agents)
        effects: dict[str, float] = {}
        if stat and severance:
            effects[stat] = -severance
        morale = self.s.settings.morale_stat
        if morale in self.state.stats():
            effects.update(self.w.clamp_effects({morale: -3}))
        if effects:
            self.w.apply_effects(effects, f"{a.name} was let go (severance and fallout)")
        if self.s.settings.memory_enabled:
            self.state.add_memory("*", f"{a.name} ({a.role}) was let go. Reason: {reason}", 3, self.w.now())
        return self._after_fire(a, reason, dm)

    def _team_size(self, a: Agent) -> int:
        """Without the full employees on it: those keep their job when their supervisor goes."""
        return self.w.teams.rest(a) if self.s.settings.teams_enabled else 0

    def _fire_severance(self, a: Agent) -> int:
        """Their own severance, plus their team's when nobody can take the team over."""
        if not self._pay_stat():
            return 0
        t, yearly = self.w.teams, a.salary
        if (n := self._team_size(a)) and not t.successor_for(a):
            yearly += n * t.pay(a)
        return round(yearly / 12 * self.s.settings.severance_months)

    def _team_fate(self, a: Agent) -> str:
        """What letting this person go means for the people on their team ("" if they have none)."""
        n, full = self._team_size(a), len(self.w.teams.agents_of(a))
        if not n + full:
            return ""
        to = self.w.teams.successor_for(a)
        if to or not n:
            return f"their team of {n + full} moves to {to.name if to else 'you'}"
        return f"their team of {n} goes too, because nobody can take it over"

    async def _after_fire(self, a: Agent, reason: str, dm: Channel | None) -> None:
        if dm and not self.w.paused:
            async with self.w.locks[dm.id]:
                await self.w.speak(a, dm, "farewell", subject=f"The reason given: {reason}")
        ch = self.announce_channel()
        if ch:
            await self._moment(ch, f"{a.name} ({a.role}) has left the company as of today. Keep it short and respectful; do not discuss why.")

    def _do_promote(self, p: dict):
        a = self._person(p)
        old_role, old_boss, old_salary = a.role, a.reports_to, a.salary
        a.role = p["new_role"]
        boss = p.get("new_reports_to")
        if boss and (boss == PLAYER or (self.s.agent(boss) and boss != a.id)):
            a.reports_to = boss
        try:
            compute_ranks(self.s.agents)
        except ScenarioError:
            a.role, a.reports_to = old_role, old_boss
            compute_ranks(self.s.agents)
            raise HRError("that change would create a reporting loop")
        pct = float(p.get("raise_pct") or 0)
        if pct > 0:
            a.salary = round(a.salary * (1 + pct / 100))
            self.state.update_person(a.id, salary=a.salary, last_raise_ts=self.w.now())
        self.state.update_person(a.id, role=a.role, reports_to=a.reports_to)
        if self.s.settings.memory_enabled:
            self.state.add_memory(a.id, f"Promoted from {old_role} to {a.role}." + (f" Salary now {money(a.salary)}." if pct > 0 else ""), 3, self.w.now())
        pay = f" Their pay goes from {money(old_salary)} to {money(a.salary)} a year (private)." if pct > 0 else ""
        self.w.happened("people", f"{a.name} was promoted from {old_role} to {a.role}", a.name)
        facts = f"{a.name} has been promoted from {old_role} to {a.role}. Congratulate them publicly (do not mention pay)."
        self._letter(a, old_role, f"Your pay goes from {money(old_salary)} to {money(a.salary)} a year." if pct > 0 else "Your pay stays the same for now.")
        return self._after_promote(a, facts, f"You have been promoted to {a.role}.{pay}")

    def _letter(self, a: Agent, old_role: str, pay: str) -> None:
        """The promotion in writing, to them and to you. By code, so it is really sent and says only what you approved."""
        if not (self.agent and self.w.mail.open):
            return
        boss = self.s.agent(a.reports_to)
        self.w.mail.deliver(
            self.agent, f"Promotion: {a.name}, {a.role}",
            f"Dear {a.name},\n\nThis confirms your promotion from {old_role} to {a.role}, as of today. You report to {boss.name if boss else self.s.player_name}. {pay}\n\n"
            f"Congratulations,\n{self.agent.name}\n{self.agent.role}", to=[a.id])

    async def _after_promote(self, a: Agent, facts: str, private: str) -> None:
        ch = self.announce_channel()
        if ch:
            await self._moment(ch, facts, person=a if ch.id in a.channels else None, person_mode="react")
        await self._news(a, private)

    def _move_problem(self, a: Agent, to: Agent | None, count: int = 1) -> str:
        """Why this person can't get this supervisor (None: you), or ""."""
        st, up = self.s.settings, to
        if to is a:
            return f"{a.name} can't be their own supervisor"
        if a.reports_to == (to.id if to else PLAYER):
            return f"{a.name} already reports to {to.name if to else 'you'}"
        while up:
            if up is a:
                return f"{to.name} works under {a.name}, so that would create a reporting loop; give {to.name} another supervisor first"
            up = self.s.agent(up.reports_to)
        if to and to.staff and self.headcount() + self.offers.count() >= st.max_staff:  # they become a supervisor, who doesn't count as part of a team
            return f"{to.name} would become a supervisor, and the company is at its limit of {st.max_staff} people outside the teams"
        if a.staff and to and self.w.teams.size(to) + self.offers.count(to) + count > st.max_team_size:
            return f"{to.name}'s team is at its limit of {st.max_team_size} people"
        if a.staff and not to and self.headcount() + self.offers.count() + count > st.max_staff:  # they no longer count as part of a team
            return f"the company is at its limit of {st.max_staff} people outside the teams"
        return ""

    def _movers(self, p: dict) -> list[str]:
        return [p["agent_id"], *p.get("others", [])]

    def _do_move(self, p: dict):
        """Another supervisor, for one person or several. People who work for them come along, because they still report to them."""
        to = self.s.agent(p["to"])
        if to is None and p["to"] != PLAYER:
            raise HRError("the new supervisor no longer works here")
        people = [a for i in self._movers(p) if (a := self.s.agent(i))]
        if not people:
            raise HRError("that person no longer works here")
        people = [a for a in people if a.reports_to != p["to"]] or people
        for a in people:
            if (why := self._move_problem(a, to, len(people))):
                raise HRError(why)
        was = self._bosses(people)
        up = self.s.agent(to.reports_to) if to and to.staff else None
        if up:  # somebody on a team gets people of their own: a supervisor from now on, still below their own
            to.staff = False
            self.state.put(f"teampay:{to.id}", str(self.w.teams.pay(up)))
            self.state.update_person(to.id, spec=json.dumps(agent_spec(to)))
            if self.s.settings.memory_enabled:
                self.state.add_memory(to.id, f"I lead a team of my own now. I still report to {up.name}.", 3, self.w.now())
        for a in people:
            self._move_one(a, to)
        compute_ranks(self.s.agents)
        self.w.teams.forget_cache()
        now, names = to.name if to else "the boss", _and([f"{a.name} ({a.role})" for a in people])
        own = f" {to.name} leads a team of their own now and still reports to {up.name}." if up else ""
        one = len(people) == 1
        self.w.happened("people", f"{names} now {'reports' if one else 'report'} to {now} instead of {was}.{own}", _and([a.name for a in people]))
        return self._after_move(people, to, f"{names} {'reports' if one else 'report'} to {now} from today, and no longer to {was}. Their {'job stays' if one else 'jobs stay'} the same.{own}",
                                f"From today you report to {now}, and no longer to {was}. Your job and pay stay the same.")

    def _bosses(self, people: list[Agent]) -> str:
        return _and(list(dict.fromkeys(up.name if (up := self.s.agent(a.reports_to)) else "the boss" for a in people)))

    def _move_one(self, a: Agent, to: Agent | None) -> None:
        old = self.s.agent(a.reports_to)
        a.reports_to = to.id if to else PLAYER
        fields = {"reports_to": a.reports_to}
        if a.staff:
            if to:
                self.w.chans.moved(a, old, to)
            else:
                a.staff = False  # directly below you: from now on HR and you look after them
            fields["spec"] = json.dumps(agent_spec(a))
        self.state.update_person(a.id, **fields)
        was, now = old.name if old else "the boss", to.name if to else "the boss"
        if self.s.settings.memory_enabled:
            self.state.add_memory(a.id, f"I report to {now} now, no longer to {was}.", 3, self.w.now())
            if old and old is not to:
                self.state.add_memory(old.id, f"{a.name} ({a.role}) no longer works for me but for {now}.", 2, self.w.now())
            if to:
                self.state.add_memory(to.id, f"{a.name} ({a.role}) works for me now; before that for {was}.", 2, self.w.now())

    async def _after_move(self, people: list[Agent], to: Agent | None, facts: str, private: str) -> None:
        if self.w.roster_changed:
            await self.w.roster_changed()
        a = people[0] if len(people) == 1 else to
        if (ch := self.announce_channel()):
            await self._moment(ch, facts, person=a if a and ch.id in a.channels and not a.hr else None)
        if len(people) == 1:
            await self._news(people[0], private)

    def _do_raise(self, p: dict):
        a = self._person(p)
        old, new = self.apply_raise(a, float(p["pct"]))
        self.w.happened("people", f"{a.name} got a raise: {money(old)} to {money(new)} a year", a.name)
        return self._news(a, f"Your raise was approved: salary goes from {money(old)} to {money(new)} a year.")

    def apply_raise(self, a: Agent, pct: float) -> tuple[float, float]:
        old = a.salary
        new = round(old * (1 + pct / 100))
        a.salary = new
        self.state.update_person(a.id, salary=new, last_raise_ts=self.w.now())
        if self.s.settings.memory_enabled:
            self.state.add_memory(a.id, f"Got a raise: salary {money(old)} to {money(new)} a year.", 2, self.w.now())
        return old, new

    def _do_timeoff(self, p: dict):
        a = self._person(p)
        if self.w.absence(a.id):
            raise HRError(f"{a.name} is already out")
        days = max(1, min(3, int(p["days"])))
        t = self.w.local_now()
        end = datetime.combine(t.date() + timedelta(days=days), dtime(0), self.w.tz)
        self.state.put(f"absent:{a.id}", json.dumps({"reason": "leave", "since": self.w.now(), "until": end.timestamp(), "days": days}))
        self.w.leave.note()
        self.w.happened("people", f"{a.name} was sent home to rest for {days} day{'s' if days != 1 else ''}", a.name)
        morale = self.s.settings.morale_stat
        if morale in self.state.stats():
            self.w.apply_effects(self.w.clamp_effects({morale: 2}), f"{a.name} was sent home to rest")
        if self.s.settings.memory_enabled:
            self.state.add_memory(a.id, f"HR sent me home for {days} day{'s' if days != 1 else ''} to rest.", 2, self.w.now())
        ch = self.announce_channel()
        facts = f"{a.name} is taking {days} day{'s' if days != 1 else ''} off to recharge. Say who is covering only if the chat says so."
        return self._moment(ch, facts) if ch else None

    def _do_vacation(self, p: dict):
        a, e = self._person(p), self.w.leave.get(p["leave_id"])
        if e is None or e["status"] != "you":
            raise HRError("that request is no longer open")
        self.w.leave.approve(e, PLAYER)
        return self._news(a, f"Your time off is approved: {self.w.leave.span(e)}.")

    def _do_perk(self, p: dict):
        stat, cost = self._pay_stat(), float(p.get("cost") or 0)
        effects: dict[str, float] = {}
        if cost > 0:
            if not stat:
                raise HRError("there is no budget stat to pay for it")
            if self.state.stats().get(stat, 0) < cost:
                raise HRError("there is not enough money for it")
            effects[stat] = -round(cost)
        morale = self.s.settings.morale_stat
        if morale in self.state.stats():
            effects.update(self.w.clamp_effects({morale: float(p.get("morale") or 0)}))
        if effects:
            self.w.apply_effects(effects, f"Perk: {p['title']}")
        if self.s.settings.memory_enabled:
            self.state.add_memory("*", f"HR arranged: {p['title']}.", 2, self.w.now())
        ch = self.announce_channel()
        facts = f"The boss approved a perk for everyone: {p['title']}. {p.get('description', '')}".strip()
        return self._moment(ch, facts) if ch else None

    def _declined(self, kind: str, p: dict):
        if kind == "vacation":
            e, a = self.w.leave.get(p["leave_id"]), self.s.agent(p["agent_id"])
            if e and a and e["status"] == "you":
                self.w.leave.decline(e, self.s.player_name, "not in this period")
                return self._news(a, f"Your request for time off ({self.w.leave.span(e)}) was not approved.")
            return None
        if kind == "move" and (m := self.s.agent(p.get("asked_by") or "")) and (a := self.s.agent(p["agent_id"])) and self.s.settings.memory_enabled:
            self.state.add_memory(m.id, f"The boss said no to my idea to give {a.name} another supervisor.", 2, self.w.now())
        if kind in ("raise", "promote") and (a := self.s.agent(p.get("agent_id", ""))):
            what = "a raise" if kind == "raise" else f"a promotion to {p['new_role']}"
            return self._news(a, f"Your request for {what} was not approved this time.")
        return None

    # --- talking ------------------------------------------------------------------
    async def _news(self, a: Agent, subject: str) -> None:
        dm = self.dm(a)
        if dm and dm.agent == a.id and not self.w.paused:
            async with self.w.locks[dm.id]:
                await self.w.speak(a, dm, "news", subject=subject)

    async def _moment(self, ch: Channel, facts: str, person: Agent | None = None, person_mode: str = "react",
                      person_subject: str | None = None, reactors: int = 1, chance: float = 0.6) -> None:
        """HR tells the channel, the person involved answers, and sometimes colleagues chime in (a new hire gets welcomed)."""
        hr = self.agent
        if not (hr and ch) or self.w.paused:
            return
        async with self.w.locks[ch.id]:
            if not self.w.absence(hr.id):
                await self.w.speak(hr, ch, "hr_post", subject=facts)
        if person_mode == "welcome":
            await self.w.settle_in()
        async with self.w.locks[ch.id]:
            if person and not self.w.absence(person.id):
                await self.w.speak(person, ch, person_mode, subject=person_subject)
            others = [m for m in self.w.present(self.s.members(ch.id)) if m.id not in (hr.id, person.id if person else "")]
            self.w.rng.shuffle(others)
            for i, other in enumerate(others[:reactors]):
                if self.w.rng.random() < (chance if i == 0 else chance / 2):
                    await self.w.speak(other, ch, "react")

    # --- hiring ---------------------------------------------------------------------
    def _alias_clash(self, cand: Agent) -> bool:
        mine = {x for x in cand.aliases() if x != cand.role.lower() and x != "hr"}
        return any(mine & set(o.aliases()) for o in self.s.agents)

    def sanitize_candidate(self, d, role_hint: str) -> dict | None:
        """Everything the model invents about a candidate is checked: real channels and managers only, a unique
        id and name, and a salary in line with what the company already pays."""
        if not isinstance(d, dict):
            return None
        name = " ".join(str(d.get("name", "")).split())[:40]
        role = " ".join(str(d.get("role", "") or role_hint).split())[:60]
        personality = " ".join(str(d.get("personality", "")).split())[:700]
        if len(name) < 3 or any(ch.isdigit() for ch in name) or not role or len(personality) < 40:
            return None
        cid = re.sub(r"[^a-z0-9]", "", str(d.get("id") or name.split()[0]).lower())[:20]
        if not cid or not ID_RE.match(cid) or cid in (PLAYER, "hr") or self.state.person(cid) or self.s.channel(f"dm-{cid}"):
            return None
        if any(o.name.lower() == name.lower() for o in self.s.agents) or first_name(name).lower() in self.offers.names():
            return None
        if any(self.offers.person(o)["id"] == cid for o in self.offers.all()):
            return None
        boss = str(d.get("reports_to") or PLAYER)
        if boss != PLAYER and not self.s.agent(boss):
            boss = PLAYER
        ann = self.announce_channel()
        chans = [c for c in (d.get("channels") or []) if isinstance(c, str) and (x := self.s.channel(c)) and not x.private]
        if ann and ann.id not in chans:
            chans.append(ann.id)
        if not chans:
            return None
        paid = [a.salary for a in self.s.agents if a.salary > 0]
        salary = 0.0
        if paid:
            mid = statistics.median(paid)
            try:
                salary = max(mid * 0.5, min(mid * 2, float(d.get("salary") or mid)))
            except (TypeError, ValueError):
                salary = mid
            salary = round(salary, -2) if salary >= 1000 else round(salary)
        quirks = [" ".join(str(q).split())[:120] for q in (d.get("quirks") or [])[:3] if str(q).strip()] if isinstance(d.get("quirks"), list) else []
        spec = {
            "id": cid, "name": name, "role": role, "personality": personality, "reports_to": boss, "channels": chans[:5],
            "voice": " ".join(str(d.get("voice", "")).split())[:200], "quirks": quirks, "salary": salary, "avatar": None,
        }
        if self._alias_clash(agent_from_spec(spec)):
            return None
        return spec

    def hire_prompt(self, role_text: str) -> str:
        people = "\n".join(f"- {a.id}: {a.name}, {a.role}, reports to {a.reports_to}, pays {money(a.salary)}" for a in self.s.agents)
        chans = "\n".join(f"- {c.id}: {c.topic}" for c in self.s.channels if not c.private and self.s.members(c.id))
        return (
            f"Company: {self.s.company}. {self.s.tagline}\n{self.s.setting}\n\nCurrent people:\n{people}\n\nPublic channels:\n{chans}\n\n"
            f"The boss wants to hire: {role_text}\n\n"
            "Invent ONE realistic candidate who fits. Give them a personality with a clear goal that could conflict with someone "
            "already here (people who only agree are boring), a subtle writing voice and 1-2 small quirks. "
            "A first name that nobody here has. Output ONLY JSON: "
            '{"id": "<first name, lowercase letters only>", "name": "<full name>", "role": "<job title>", '
            '"personality": "<3-4 sentences>", "voice": "<one sentence on how they write>", "quirks": ["...", "..."], '
            '"reports_to": "<an existing person id above, or player>", "channels": ["<2-3 public channel ids above>"], '
            '"salary": <yearly salary in line with the current pay>}'
        )

    async def cmd_hire(self, role_text: str) -> str:
        """Open a vacancy for a new colleague. Applicants arrive over the next days; nobody is hired directly."""
        role_text = " ".join(role_text.split())[:200]
        if not self.enabled:
            return "There is no HR person in this company."
        if not role_text:
            return "Say what kind of person you want to hire."
        vac, err = self.vac.open("agent", role_text)
        if vac is None:
            return err
        self._remember_vacancy(vac)
        return f"HR is opening a vacancy: {self.vac.describe(vac)}. Applications come in over the next days; you will get a shortlist in #{self.dm().id}."

    async def cmd_teamhire(self, manager: str, count: int, role_text: str) -> str:
        """Open a vacancy for people on a supervisor's team."""
        if not self.enabled:
            return "There is no HR person in this company."
        if not self.s.settings.teams_enabled:
            return "Teams are switched off in this company."
        m, err = self._check(manager)
        if not m:
            return err
        count = max(1, min(10, int(count)))
        role_text = " ".join(role_text.split())[:200]
        if not role_text:
            return "Say what kind of people the team needs."
        vac, err = self.vac.open("team", role_text, m, count)
        if vac is None:
            return err
        self._remember_vacancy(vac)
        if self.lead.on:
            self.lead.note(m, f"a vacancy for {count} x {role_text} was opened at the boss's request")
            return f"HR is opening a vacancy: {self.vac.describe(vac)}. {m.name} chooses who is hired."
        return f"HR is opening a vacancy: {self.vac.describe(vac)}. You will get a shortlist in #{self.dm().id}."

    def _remember_vacancy(self, vac: dict) -> None:
        home = self.dm()
        if home:
            self.state.add_message(home.id, "system", "HR", "system", f"Vacancy {self.vac.describe(vac)} was opened.", False, ts=self.w.now())

    def _do_teamhire(self, p: dict) -> None:
        """Your yes: the offer goes out. They join the team on their first day (engine/offers.py)."""
        m = self._team_for(p)
        if self.w.teams.size(m) + self.offers.count(m) >= self.s.settings.max_team_size:
            raise HRError(f"{m.name}'s team is at its limit of {self.s.settings.max_team_size} people")
        if any(self.offers.person(o)["id"] == p["person"]["id"] for o in self.offers.all()):
            raise HRError("that person already has an offer")
        self.offers.send("teamhire", p)

    def _team_for(self, p: dict) -> Agent:
        """The supervisor they will work for, if this person can still join that team."""
        m = self.w.teams.lead(p["manager_id"])  # they, or whoever took over their team
        if m is None:
            raise HRError("that supervisor no longer works here")
        if any(d["id"] == p["person"]["id"] for d in self.w.teams._named_specs(m)):
            raise HRError("that person is already on the team")
        return m

    def _join_teamhire(self, p: dict):
        m, person = self._team_for(p), dict(p["person"])
        if (a := self.w.teams.add_person(m, person)):
            person["id"] = a.id
        if self.s.settings.memory_enabled:
            self.state.add_memory(m.id, f"{person['name']} joined my team as {person['role']}.", 2, self.w.now())
        return self._after_teamhire(m, person)

    async def _after_teamhire(self, m: Agent, person: dict) -> None:
        if self.w.roster_changed:
            await self.w.roster_changed()
        ch = next((c for c in (self.s.channel(x) for x in m.channels) if c and not c.private), None)
        if not ch or self.w.paused:
            return
        new = next((p for p in self.w.teams.team(m) if p.id == person["id"]), None)
        async with self.w.locks[ch.id]:
            if not self.w.absence(m.id):
                await self.w.speak(m, ch, "teamnews", subject=f"{person['name']} ({person['role']}) has just joined your team. Introduce them to the channel in your own words.")
        if new:
            await self.w.settle_in()
            async with self.w.locks[ch.id]:
                if new.staff:
                    await self.w.speak(new, ch, "welcome", subject=f"you are the new {new.role} on {m.name}'s team")
                    return
                await self.w.teams.staff_say(new, ch, f"You just joined {m.name}'s team as {person['role']} and {m.name} introduced you. Say hello.", False, "SHORT: one short sentence.")

    async def cmd_teamcut(self, manager: str, who: str, reason: str) -> str:
        """Propose letting people go from a team: a number, or a named team member."""
        if not self.enabled:
            return "There is no HR person in this company."
        m, err = self._check(manager)
        if not m:
            return err
        t = self.w.teams
        size = t.size(m)
        if size <= 0:
            return f"{m.name} has no team."
        named = t.find_named(m, who)
        digits = re.search(r"\d+", who or "")
        count = 1 if named else (int(digits.group()) if digits else 0)
        if count < 1:
            return "Say how many people, or which team member."
        count = min(count, size)
        if self.pending_for("teamcut", m.id):
            return f"Already waiting: #{self.pending_for('teamcut', m.id)['id']}."
        reason = " ".join((reason or "no reason given").split())[:200]
        yearly = t.pay_of(m, count, named)
        sev = round(yearly / 12 * self.s.settings.severance_months) if self._pay_stat() else 0
        saving = yearly / 12
        what = f"{named.name} ({named.role})" if named else f"{count} {'person' if count == 1 else 'people'}"
        summary = f"Let {what} go from {m.name}'s team, saves {money(saving)}/month" + (f", severance {money(sev)}" if sev else "")
        facts = (
            f"The boss wants to let {what} go from {m.name}'s team ({size} people). Reason: {reason}. "
            f"That saves {money(saving)} a month" + (f" and costs {money(sev)} in severance" if sev else "") + ". "
            + ("Anonymous team members go first; named ones only if there are not enough." if not named else "")
            + " Add your honest HR view in one sentence (fairness, risk, the team)."
        )
        payload = {"manager_id": m.id, "count": count, "reason": reason, "staff_id": named.id if named else None}
        pid = await self.propose("teamcut", m.id, payload, summary, facts)
        return f"Proposal #{pid} is with HR: {summary}. Say yes to go ahead (or `/approve {pid}`)."

    def _do_teamcut(self, p: dict):
        m = self.w.teams.lead(p["manager_id"])  # they, or whoever took over their team
        if m is None:
            raise HRError("that supervisor no longer works here")
        t = self.w.teams
        count = min(int(p["count"]), t.size(m))
        if count < 1:
            raise HRError("the team has nobody left to let go")
        who = next((x for x in t.team(m) if x.id == p.get("staff_id")), None)
        if p.get("staff_id") and who is None:
            raise HRError("that person is no longer on the team")
        stat = self._pay_stat()
        sev = round(t.pay_of(m, count, who) / 12 * self.s.settings.severance_months) if stat else 0
        gone = t.remove_people(m, count, who)
        effects: dict[str, float] = {}
        if stat and sev:
            effects[stat] = -sev
        morale = self.s.settings.morale_stat
        if morale in self.state.stats():
            effects.update(self.w.clamp_effects({morale: -1 if count == 1 else -2 if count <= 3 else -4}))
        if effects:
            self.w.apply_effects(effects, f"{count} let go from {m.name}'s team (severance and fallout)")
        names = ", ".join(x.name for x in gone)
        if self.s.settings.memory_enabled:
            self.state.add_memory("*", f"{count} {'person was' if count == 1 else 'people were'} let go from {m.name}'s team" + (f" ({names})" if names else "") + ".", 3, self.w.now())
        return self._after_teamcut(m, count, names)

    async def _after_teamcut(self, m: Agent, count: int, names: str) -> None:
        ch = next((c for c in (self.s.channel(x) for x in m.channels) if c and not c.private), None)
        if ch and not self.w.paused and not self.w.absence(m.id):
            facts = (
                f"{count} {'person has' if count == 1 else 'people have'} been let go from your team" + (f" ({names})" if names else "")
                + ". Say something short and human to the channel; do not discuss why."
            )
            async with self.w.locks[ch.id]:
                await self.w.speak(m, ch, "teamnews", subject=facts)

    # --- the boss's own requests ----------------------------------------------------
    def _check(self, person: str) -> tuple[Agent | None, str]:
        if not self.enabled:
            return None, "There is no HR person in this company."
        a = self.find(person)
        if a is None:
            return None, f"I don't know who '{person}' is."
        return a, ""

    async def cmd_fire(self, person: str, reason: str) -> str:
        a, err = self._check(person)
        if not a:
            return err
        if a.hr:
            return "HR cannot be let go."
        if (old := self.pending_for("fire", a.id)):
            return f"Already waiting: #{old['id']}."
        reason = " ".join((reason or "no reason given").split())[:200]
        sev, fate = self._fire_severance(a), self._team_fate(a)
        summary = f"Let {a.name} ({a.role}) go" + (f", severance {money(sev)}" if sev else "") + (f"; {fate}" if fate else "")
        facts = (
            f"The boss wants to let {a.name} ({a.role}) go. Reason: {reason}. {self.person_line(a)}."
            + (f" Severance would be {money(sev)}." if sev else "")
            + (f" If they go, {fate}." if fate else "")
            + " Add your honest HR view in one sentence (fairness, risk, the team)."
        )
        pid = await self.propose("fire", a.id, {"agent_id": a.id, "reason": reason}, summary, facts)
        return f"Proposal #{pid} is with HR: {summary}. Say yes to go ahead (or `/approve {pid}`)."

    async def cmd_promote(self, person: str, new_role: str, raise_pct: int = 0) -> str:
        a, err = self._check(person)
        if not a:
            return err
        new_role = " ".join(new_role.split())[:60]
        if not new_role or new_role.lower() == a.role.lower():
            return "Give a new role that differs from the current one."
        if (old := self.pending_for("promote", a.id)):
            return f"Already waiting: #{old['id']}."
        pct = max(0, min(50, int(raise_pct)))
        summary = f"Promote {a.name} from {a.role} to {new_role}" + (f" with a {pct}% raise" if pct else "")
        facts = f"The boss wants to promote {a.name}: {self.person_line(a)}. New role: {new_role}" + (f", with a {pct}% raise." if pct else ".")
        pid = await self.propose("promote", a.id, {"agent_id": a.id, "new_role": new_role, "raise_pct": pct}, summary, facts)
        return f"Proposal #{pid}: {summary}. Say yes to confirm (or `/approve {pid}`)."

    async def cmd_raise(self, person: str, pct: int) -> str:
        a, err = self._check(person)
        if not a:
            return err
        if a.salary <= 0:
            return f"{a.name} has no salary on record."
        if (old := self.pending_for("raise", a.id)):
            return f"Already waiting: #{old['id']}."
        pct = max(1, min(50, int(pct)))
        new = round(a.salary * (1 + pct / 100))
        summary = f"Raise for {a.name}: {money(a.salary)} to {money(new)} a year (+{pct}%)"
        facts = f"The boss wants to give {a.name} a raise. {self.person_line(a)}. New salary would be {money(new)} (+{pct}%)."
        pid = await self.propose("raise", a.id, {"agent_id": a.id, "pct": pct}, summary, facts)
        return f"Proposal #{pid}: {summary}. Say yes to confirm (or `/approve {pid}`)."

    async def cmd_move(self, person: str, supervisor: str, asked_by: Agent | None = None, why: str = "") -> str:
        """Propose another supervisor for someone, or for several people at once ("mei, hana and joel"). `asked_by`: it is that supervisor's idea, not yours."""
        people: list[Agent] = []
        for name in [x for x in re.split(r"\s*(?:,|;|&|\band\b)\s*", person) if x] or [person]:
            a, err = self._check(name.lstrip("@"))
            if not a:
                return err
            if a not in people:
                people.append(a)
        low = " ".join((supervisor or "").split()).lower().lstrip("@")
        if not low:
            return "Say who the new supervisor is."
        to = None
        if low not in (PLAYER, "me", "myself", "boss", "the boss", self.s.player_name.lower()):
            to, err = self._check(low)
            if not to:
                return err
        target = to.id if to else PLAYER
        people = [a for a in people if a.reports_to != target] or people[:1]  # who is there already needs nothing
        for a in people:
            if (problem := self._move_problem(a, to, len(people))):
                return f"That can't be done: {problem}."
        waiting = {i: r["id"] for r in self.state.pending_proposals() if r["kind"] == "move" for i in self._movers(json.loads(r["payload"]))}
        people = [a for a in people if a.id not in waiting] or people
        if (old := waiting.get(people[0].id)):
            return f"Already waiting: #{old}."
        one, new = len(people) == 1, to.name if to else "you"
        names, was = _and([f"{a.name} ({a.role})" for a in people]), self._bosses(people)
        below = sum(len(self.s.reports_of(a.id)) for a in people)
        summary = f"{names} {'reports' if one else 'report'} to {new} instead of {was.replace('the boss', 'you')}"
        facts = (
            f"{asked_by.name if asked_by else 'The boss'} wants {names} to report to {to.name if to else 'the boss'} instead of {was}."
            + (f" Why: {why}." if (why := " ".join(why.split())[:200].rstrip(".")) else "")
            + (f" The {below} {'person' if below == 1 else 'people'} who report to {'them' if not one else people[0].name} come along." if below else "")
            + (f" {to.name} then leads a team of their own and still reports to {up.name}." if to and to.staff and (up := self.s.agent(to.reports_to)) else "")
            + " Role and pay stay the same."
        )
        payload = {"agent_id": people[0].id, "others": [a.id for a in people[1:]], "to": target, "asked_by": asked_by.id if asked_by else None}
        pid = await self.propose("move", people[0].id, payload, summary, facts, auto=asked_by is not None)
        if pid is None:
            return "Too much is waiting for the boss's decision already."
        return f"Proposal #{pid}: {summary}. Say yes to confirm (or `/approve {pid}`)."

    # --- performance reviews --------------------------------------------------------
    def review_prompt(self, a: Agent) -> str:
        said = [r["text"] for r in self.state.recent_by_author(a.id, 12)]
        past = [f"{r['rating']}/5 ({r['recommendation']})" for r in self.state.reviews(a.id, 3)]
        return (
            f"Company: {self.s.company}. {self.s.setting}\nCompany state: {self.w.stats_line()}\n"
            f"Ongoing situations: {self.w.ongoing() or 'none'}\n\n"
            f"Person: {self.person_line(a)}\nPersonality: {a.personality}\n"
            f"Their memories: {self.w.memory_lines(a.id) or 'none'}\nPast reviews: {past or 'none'}\n"
            f"Things they said recently: {said or 'nothing recorded'}\n\n"
            "Write a fair review based only on the above. Output ONLY JSON: "
            '{"rating": <1-5, most people are 3 or 4>, "strengths": "<max 25 words>", "improve": "<max 25 words>", '
            '"recommendation": "none|warn|raise|promote|fire", "new_role": "<only for promote>", "reason": "<max 20 words, why>"}'
        )

    def sanitize_review(self, d, a: Agent) -> dict | None:
        """The model proposes, the rules decide: a fire needs two low reviews in a row, a promotion needs a 4 or 5,
        a raise needs at least a 3."""
        if not isinstance(d, dict):
            return None
        try:
            rating = max(1, min(5, int(d.get("rating"))))
        except (TypeError, ValueError):
            return None
        rec = str(d.get("recommendation", "none")).strip().lower()
        prev = self.state.reviews(a.id, 1)
        new_role = " ".join(str(d.get("new_role", "")).split())[:60]
        if rec == "fire" and not (rating <= 1 and prev and prev[0]["rating"] <= 2):
            rec = "warn" if rating <= 2 else "none"
        if rec == "promote" and (rating < 4 or not new_role or new_role.lower() == a.role.lower()):
            rec = "raise" if rating >= 3 else "none"
        if rec == "raise" and rating < 3:
            rec = "none"
        if rec not in ("none", "warn", "raise", "promote", "fire"):
            rec = "none"
        return {
            "rating": rating, "rec": rec, "new_role": new_role,
            "strengths": " ".join(str(d.get("strengths", "")).split())[:200] or "no specifics",
            "improve": " ".join(str(d.get("improve", "")).split())[:200] or "no specifics",
            "reason": " ".join(str(d.get("reason", "")).split())[:160],
        }

    async def cmd_review(self, person: str) -> str:
        a, err = self._check(person)
        if not a:
            return err
        if a.hr:
            return "HR does not review themselves. Review someone else."
        if (why := self.w.blocked()):
            return why
        self.w.schedule(self.run_review(a))
        return f"HR is reviewing {a.name}. The result will appear in #{self.dm().id}."

    async def run_review(self, a: Agent, auto: bool = False) -> bool:
        if self.w.blocked():
            return False
        try:
            raw = await self.w.complete(self.s.settings.main_model, REVIEW_SYSTEM, self.review_prompt(a), 500, what=f"HR reviews {a.name}")
        except Exception:
            log.exception("Review failed for %s", a.id)
            return False
        rv = self.sanitize_review(parse_json(raw), a)
        hr, ch = self.agent, self.dm()
        if not (rv and hr and ch):
            return False
        self.state.add_review(self.w.now(), a.id, rv["rating"], rv["strengths"], rv["improve"], rv["rec"])
        self.state.update_person(a.id, last_review_ts=self.w.now(), rating=rv["rating"])
        if self.s.settings.memory_enabled:
            self.state.add_memory(a.id, f"HR review: {rv['rating']}/5. Strengths: {rv['strengths']} To improve: {rv['improve']}" + (" HR gave me a formal warning." if rv["rec"] == "warn" else ""), 2, self.w.now())
        what = {"none": "no changes", "warn": "a formal warning", "raise": "a raise", "promote": "a promotion", "fire": "letting them go"}[rv["rec"]]
        facts = (
            f"Performance review of {a.name} ({a.role}): {rv['rating']} out of 5. Strengths: {rv['strengths']} To improve: {rv['improve']} "
            f"Your recommendation: {what}." + (f" Why: {rv['reason']}" if rv["reason"] else "")
        )
        async with self.w.locks[ch.id]:
            if not self.w.paused:
                said = await self.w.speak(hr, ch, "hr_post", subject=facts)
            else:
                said = None
            if self.w.mail.open:  # the review itself goes on paper, like in any office
                self.w.mail.deliver(hr, f"Review: {a.name}", facts.replace(" Your recommendation:", " My recommendation:"))
            elif said is None:
                await self.w.say(ch.id, hr, f"I reviewed {a.name}: {rv['rating']}/5. My recommendation is {what}.")
            self.state.add_message(ch.id, "system", "HR", "system", f"Review of {a.name}: {rv['rating']}/5, recommends {what}.", False, ts=self.w.now())
        rec = rv["rec"]
        if rec == "raise" and not self.pending_for("raise", a.id) and a.salary > 0:
            pct = PAY_BANDS[rv["rating"]]
            await self.cmd_raise_auto(a, pct, f"{a.name} earned a raise in their review ({rv['rating']}/5)", auto)
        elif rec == "promote" and not self.pending_for("promote", a.id):
            summary = f"Promote {a.name} from {a.role} to {rv['new_role']} with a {PAY_BANDS[rv['rating']]}% raise"
            payload = {"agent_id": a.id, "new_role": rv["new_role"], "raise_pct": PAY_BANDS[rv["rating"]] if a.salary > 0 else 0}
            await self.propose("promote", a.id, payload, summary, f"Following the review, you recommend promoting {a.name} to {rv['new_role']}. {rv['reason']}", auto=auto)
        elif rec == "fire" and not self.pending_for("fire", a.id) and not a.hr:
            fate = self._team_fate(a)
            summary = f"Let {a.name} ({a.role}) go after two poor reviews" + (f"; {fate}" if fate else "")
            await self.propose("fire", a.id, {"agent_id": a.id, "reason": f"Two poor reviews in a row. {rv['reason']}".strip()}, summary, f"After a second poor review you recommend letting {a.name} go. {rv['reason']}", auto=auto)
        return True

    async def cmd_raise_auto(self, a: Agent, pct: int, why: str, auto: bool) -> int | None:
        new = round(a.salary * (1 + pct / 100))
        summary = f"Raise for {a.name}: {money(a.salary)} to {money(new)} a year (+{pct}%)"
        return await self.propose("raise", a.id, {"agent_id": a.id, "pct": pct}, summary, f"{why}. Suggested raise: {pct}%, from {money(a.salary)} to {money(new)} a year.", auto=auto)

    # --- pay talks --------------------------------------------------------------------
    async def pay_talk(self, a: Agent) -> bool:
        """The person brings up their pay in their private channel; HR files a raise proposal for you."""
        dm = self.dm(a)
        own = bool(dm) and dm.agent == a.id
        if a.salary <= 0 or not own and not self.s.settings.dm_channels:
            return False
        r = self.state.person(a.id)
        rating = r["rating"] or 3
        facts = f"You have been here {self.tenure_days(a.id)} days, last raise: {self._age(r['last_raise_ts'], 'never')}, latest review: {rating}/5."
        said = None
        if own:
            async with self.w.locks[dm.id]:
                said = await self.w.speak(a, dm, "paytalk", subject=facts)
        self.state.put(f"paytalk:{a.id}", str(self.w.now()))
        if own and said is None:
            return False
        pct = PAY_BANDS.get(rating, 3)
        await self.cmd_raise_auto(a, pct, f"{a.name} raised the subject of their pay {'themselves' if own else 'with HR'}. {self.person_line(a)}", True)
        return True

    # --- work-life balance --------------------------------------------------------------
    def _load(self) -> dict[str, int]:
        return self.state.messages_by_author_since(self.w.now() - DAY)

    def wellbeing_prompt(self) -> str:
        load = self._load()
        stats = self.state.stats()
        people = "\n".join(
            f"- {a.id}: {a.name}, {a.role}; messages in the last 24h: {load.get(a.id, 0)}; "
            f"{'currently out' if self.w.absence(a.id) else 'working'}; days here: {self.tenure_days(a.id)}"
            for a in self.s.agents if not a.hr and not (a.staff and self.lead.on)
        )
        return (
            f"Company: {self.s.company}. {self.s.setting}\nCompany state: {self.w.stats_line()}\nOngoing situations: {self.w.ongoing() or 'none'}\n"
            f"People:\n{people}\n\nThe boss's money for perks is the stat '{self.s.settings.payroll_stat or 'none'}' (now {stats.get(self.s.settings.payroll_stat, 0):,.0f}).\n\n"
            "Decide whether the team needs a morale perk (a team lunch, a quiet-hours rule, a no-meeting day, a small offsite), whether ONE person "
            "looks overloaded and should take 1-3 days off, or neither. Prefer 'none' unless there is a real reason. "
            'Output ONLY JSON: {"action": "perk|timeoff|none", "title": "<perk, max 8 words>", "description": "<one sentence>", '
            '"cost": <small number, 0 if free>, "morale": <1-5>, "person": "<person id for timeoff>", "days": <1-3>, "why": "<one sentence>"}'
        )

    def sanitize_wellbeing(self, d) -> tuple[str, dict, str] | None:
        """(kind, payload, summary) or None. Perks are cheap (at most 2% of the budget) and timeoff is for real people."""
        if not isinstance(d, dict):
            return None
        action = str(d.get("action", "none")).lower()
        why = " ".join(str(d.get("why", "")).split())[:200]
        if action == "perk":
            title = " ".join(str(d.get("title", "")).split())[:80]
            if not title:
                return None
            stat = self._pay_stat()
            try:
                cost = max(0.0, float(d.get("cost") or 0))
                morale = max(1.0, min(5.0, float(d.get("morale") or 2)))
            except (TypeError, ValueError):
                return None
            cap = max(self.state.stats().get(stat, 0) * 0.02, 0) if stat else 0
            cost = round(min(cost, cap)) if stat else 0
            payload = {"title": title, "description": " ".join(str(d.get("description", "")).split())[:200], "cost": cost, "morale": morale, "why": why}
            return "perk", payload, f"Perk: {title}" + (f" (costs {money(cost)})" if cost else " (free)")
        if action == "timeoff":
            a = self.s.agent(str(d.get("person", "")))
            if not a or a.hr or self.w.absence(a.id):
                return None
            try:
                days = max(1, min(3, int(d.get("days") or 1)))
            except (TypeError, ValueError):
                days = 1
            return "timeoff", {"agent_id": a.id, "days": days, "why": why}, f"Send {a.name} home to rest for {days} day{'s' if days != 1 else ''}"
        return None

    async def wellbeing_check(self) -> bool:
        """Once a day at most: HR looks at the load and mood, and may suggest a perk or time off."""
        key, now = "wellbeing_ts", self.w.now()
        if now - float(self.state.get(key, "0")) < DAY:
            return False
        stat = self.s.settings.morale_stat
        lim = self.s.stat_limits.get(stat)
        low = stat in self.state.stats() and lim and (self.state.stats()[stat] - lim[0]) / max(lim[1] - lim[0], 1) < 0.5
        if self.w.rng.random() >= (0.7 if low else 0.25):
            return False
        self.state.put(key, str(now))
        try:
            raw = await self.w.complete(self.s.settings.main_model, WELLBEING_SYSTEM, self.wellbeing_prompt(), 500, what="HR checks how everyone is doing")
        except Exception:
            log.exception("Wellbeing check failed")
            return False
        res = self.sanitize_wellbeing(parse_json(raw))
        if not res:
            return False
        kind, payload, summary = res
        who = self.s.agent(payload.get("agent_id", ""))
        facts = f"{summary}. Why: {payload.get('why') or 'general wellbeing'}." + (f" {payload.get('description', '')}" if kind == "perk" else "")
        if who and self.pending_for("timeoff", who.id):
            return False
        return await self.propose(kind, who.id if who else None, payload, summary, facts, auto=True) is not None

    # --- the scheduler hook ------------------------------------------------------------------
    async def step(self) -> bool:
        """Called every work-hours tick. Pays salaries once a month; now and then HR starts something on their own:
        a review that is due, a pay talk, a wellbeing suggestion."""
        if not self.enabled:
            return False
        await self.payroll_step()
        if await self.offers.step():
            return True
        if await self.vac.step():
            return True
        await self.lead.step()
        st, hr = self.s.settings, self.agent
        if self.w.absence(hr.id) or self.w.now() - float(self.state.get("hr_ts", "0")) < st.hr_gap_minutes * 60:
            return False
        if self.w.rng.random() >= st.hr_chance or len(self.state.pending_proposals()) >= st.max_pending:
            return False
        for action in (self._due_review, self._due_paytalk, self.wellbeing_check):
            if await action():
                self.state.put("hr_ts", str(self.w.now()))
                return True
        return False

    async def _due_review(self) -> bool:
        st, now = self.s.settings, self.w.now()
        due = []
        for a in self.s.agents:
            if a.staff:  # their supervisor's business; the boss can still ask for one
                continue
            r = self.state.person(a.id)
            base = (r["last_review_ts"] or r["hired_ts"]) if r else now
            if not a.hr and not self.w.absence(a.id) and now - base >= st.review_interval_days * DAY:
                due.append((base, a))
        if not due:
            return False
        return await self.run_review(min(due, key=lambda x: x[0])[1], auto=True)

    async def _due_paytalk(self) -> bool:
        st, now = self.s.settings, self.w.now()
        ready = []
        for a in self.s.agents:
            r = self.state.person(a.id)
            if a.hr or a.staff or a.salary <= 0 or not r or self.w.absence(a.id) or self.pending_for("raise", a.id):
                continue
            if (r["rating"] or 3) < 3:
                continue
            base = r["last_raise_ts"] or r["hired_ts"]
            asked = float(self.state.get(f"paytalk:{a.id}", "0"))
            if now - base >= st.raise_interval_days * DAY and now - asked >= st.raise_interval_days * DAY:
                ready.append(a)
        if not ready:
            return False
        return await self.pay_talk(self.w.rng.choice(ready))

    # --- /hr overview ------------------------------------------------------------------------
    def dashboard_text(self) -> str:
        if not self.enabled:
            return "There is no HR person in this company."
        lines = [f"**People at {self.s.company}** ({self.headcount()} of max {self.s.settings.max_staff}, not counting teams)"]
        if self.s.settings.payroll_stat:
            lines.append(f"Payroll: {money(self.monthly_payroll())} a month ({self.s.settings.payroll_stat})")
        teams = self.w.teams
        if teams.enabled:
            lines.append(f"Teams below them: {sum(teams.size(m) for m in teams.managers())} people, {money((teams.payroll_yearly() + sum(a.salary for a in self.s.agents if a.staff)) / 12)} a month (see /team)")
        for a in [a for a in self.s.agents if not a.staff]:
            r = self.state.person(a.id)
            rating = f"{r['rating']}/5" if r and r["rating"] else "-"
            out = " (out)" if self.w.absence(a.id) else ""
            lines.append(f"- {a.name}, {a.role}{out}: {money(a.salary) if a.salary else '-'}/yr, {self.tenure_days(a.id)}d, review {rating}")
        lines += ["", "**Vacancies**", self.vac.text()]
        if (out := self.offers.text()):
            lines += ["", "**Offers out**", out]
        if (did := self.lead.lines(n=5)):
            lines += ["", "**What supervisors decided**", *did]
        pend = self.state.pending_proposals()
        lines += ["", "**Waiting for you**"] + ([f"- #{p['id']}: {p['summary']}" for p in pend] if pend else ["- nothing"])
        return "\n".join(lines)[:1990]

    # --- acting on what the boss says in normal chat -------------------------------------------
    async def run_actions(self, ch: Channel, actions: list[str], waiting: set[int] | None = None, by_mail: bool = False) -> list[str]:
        """Markers HR wrote at the end of a reply to the boss. Everything goes through the same checked code as the slash
        commands, and the outcome is stated by code (not by the model) in HR's private channel. `waiting`: the proposals that
        were open when HR wrote the reply. Only those can be decided, so nothing is prepared and approved in one breath.
        `by_mail`: the boss wrote by mail; what went wrong is returned for HR's answer instead of being said in the chat."""
        hr, home = self.agent, self.dm()
        if not (hr and home):
            return []
        problems: list[str] = []
        went_wrong: list[str] = []
        if waiting is None:
            waiting = {p["id"] for p in self.state.pending_proposals()}
        seen: set[str] = set()
        for raw in one_move(actions)[:2]:
            key = " ".join(raw.split()).lower()
            if key in seen:
                continue
            seen.add(key)
            last = max((p["id"] for p in self.state.pending_proposals()), default=0)
            result = await self._one_action(ch, [x.strip() for x in raw.split("|")], waiting, by_mail)
            if result:
                # A prepared or settled matter is talked about by people; only what went wrong still needs saying.
                smooth = result.startswith(("✅", "❌")) or any(p["id"] > last for p in self.state.pending_proposals())
                if by_mail:
                    if not smooth or "Could not carry out" in result:
                        problems.append(result.removeprefix("✅ ").removeprefix("❌ "))
                elif not smooth and result not in went_wrong:
                    went_wrong.append(result)
                self.state.add_message(home.id, "system", "HR", "system", result, False, ts=self.w.now())
        if went_wrong:
            self.w.tell(home, hr, " ".join(went_wrong))  # said once
        return problems

    async def _one_action(self, ch: Channel, parts: list[str], waiting: set[int], by_mail: bool = False) -> str:
        verb, args = parts[0].lower(), parts[1:] + [""] * 4
        if verb == "hire":
            return await self.cmd_hire(args[0])
        if verb == "teamhire":
            m = re.search(r"\d+", args[1])
            return await self.cmd_teamhire(args[0], int(m.group()) if m else 1, args[2])
        if verb == "teamcut":
            return await self.cmd_teamcut(args[0], args[1], " | ".join(x for x in parts[3:] if x))
        if verb == "fire":
            return await self.cmd_fire(args[0], " | ".join(x for x in parts[2:] if x))
        if verb == "review":
            return await self.cmd_review(args[0])
        if verb == "promote":
            m = re.search(r"\d+", args[2])
            return await self.cmd_promote(args[0], args[1], int(m.group()) if m else 0)
        if verb == "raise":
            m = re.search(r"\d+", args[1])
            return await self.cmd_raise(args[0], int(m.group())) if m else "I need a percentage for the raise."
        if verb == "move":
            return await self.cmd_move(args[0], args[1])
        if verb == "interview":
            return self.w.meetings.book_interview(args[0], args[1], join="without" not in args[2].lower())
        if verb in ("approve", "decline"):
            if not by_mail and ch.agent != (self.agent.id if self.agent else None):
                return f"Decisions are made in #{self.dm().id} (or with /approve and /decline), so I'm sure which proposal you mean."
            m = re.search(r"\d+", args[0])
            pid, err = self.resolve_pending(int(m.group()) if m else None)
            if pid is None:
                return err
            row = self.state.proposal(pid)
            if row and row["status"] == "pending" and pid not in waiting:
                return f"Proposal #{pid} has only just been prepared. Have a look and then say yes or no."
            return ("✅ " if verb == "approve" else "❌ ") + self.decide(pid, verb == "approve")
        return ""
