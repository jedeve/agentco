"""Supervisors run their own team, without you.

Everyone who has a team decides about it by themselves: who to look for, whom to hire, who gets a raise, who has to go. HR only does the
paperwork. You decide about the rest: the people who aren't on a team, supervisors included.

- About once a work day a supervisor LOOKS at their team (one call to the main model) and does what is needed; mostly that is nothing.
- When you ask a supervisor for something about their team, a TEAM marker in their answer carries it out at once.
- Applicants for a team are judged by its supervisor (engine/vacancies.py hands them over).
- They can suggest that somebody on their team goes to another supervisor. That touches two teams, so HR puts it to you.
- Whoever is let go is replaced: the vacancy opens in the same breath, and stays open until somebody is found.

The model decides, code checks (only their own people, sane numbers) and does it. Supervisors know what they did, so you can discuss it with them."""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover
    from .hr import HRDesk
    from .scenario import Agent, Channel

log = logging.getLogger("agentco.lead")
TEAM_RE = re.compile(r"\[\[\s*TEAM\s*:\s*(.*?)\]\]", re.I | re.S)
SYSTEM = "You decide for one supervisor in a workplace roleplay what they do about their own team. Output ONLY a JSON object, no prose."
CHOOSE_SYSTEM = "You decide for one supervisor in a workplace roleplay which applicant they hire. Output ONLY a JSON object, no prose."
MAX_ACTIONS = 6  # in one look, or in one answer to you
MAX_HIRES = 10  # people in one vacancy
MAX_RAISE = 20  # percent, in one go
KEEP = 60  # decisions remembered


def _text(v, limit: int) -> str:
    return " ".join(str(v or "").split())[:limit]


def _int(v, default: int) -> int:
    m = re.search(r"\d+", str(v))
    return int(m.group()) if m else default


class Lead:
    def __init__(self, hr: "HRDesk"):
        self.hr = hr
        self.w = hr.w
        self.s = hr.s
        self.state = hr.state

    @property
    def on(self) -> bool:
        return self.hr.enabled and self.w.teams.full and self.s.settings.supervisors_decide

    def leads(self, a: "Agent") -> bool:
        return self.on and not a.staff and self.w.teams.size(a) > 0

    # --- what they did ------------------------------------------------------------------------
    def done(self) -> list[dict]:
        return json.loads(self.state.get("leadlog", "[]"))

    def note(self, m: "Agent", text: str) -> None:
        self.w.happened("team", f"{m.name} {text}", m.name)
        self.state.put("leadlog", json.dumps((self.done() + [{"ts": self.w.now(), "who": m.id, "text": text}])[-KEEP:]))

    def lines(self, m: "Agent | None" = None, n: int = 8) -> list[str]:
        out = []
        for d in [d for d in self.done() if m is None or d["who"] == m.id][-n:]:
            who = self.s.agent(d["who"])
            out.append(f"- {datetime.fromtimestamp(d['ts'], self.w.tz):%d %b}: " + (f"{who.name if who else 'a former supervisor'}: " if m is None else "") + d["text"])
        return out

    def _vacancies(self, m: "Agent") -> str:
        mine = [v for v in self.hr.vac.open_ones() if v["kind"] == "team" and self.w.teams.lead(v["manager"]) is m]
        coming = [o for o in self.hr.offers.all() if o["kind"] == "teamhire" and self.w.teams.lead(o["payload"]["manager_id"]) is m]
        return "; ".join([f"looking for {v['count'] - v['filled']} x {v['role']}" for v in mine] + [f"{self.hr.offers.person(o)['name']} is about to start" for o in coming]) or "none"

    def section(self, m: "Agent") -> str:
        """For their own prompt: also in meetings, so it can be discussed."""
        if not self.leads(m):
            return ""
        did = "\n".join(self.lines(m)) or "- nothing yet"
        return (
            "YOU RUN YOUR TEAM YOURSELF: hiring, letting people go and raises on your team are your call. You don't ask the boss for permission; you explain what you did when "
            f"it comes up, and you take their wishes seriously.\nOpen positions on your team: {self._vacancies(m)}\nWhat you decided lately:\n{did}\n"
            "Never claim a decision about your team that is not listed here."
        )

    def rule(self, m: "Agent") -> str:
        """Added to an answer to the boss."""
        if not self.leads(m):
            return ""
        return (
            "YOUR TEAM: if the boss's LAST message asks for more people, a raise or letting someone go on YOUR team and you go along with it, say so and end with a marker for each: "
            "[[TEAM: hire | how many | what kind of person]]  [[TEAM: raise | name | percent]]  [[TEAM: fire | name | reason]] (their replacement is then looked for by itself). "
            "It is carried out at once. If somebody on your team should work for another supervisor: [[TEAM: move | name | the other supervisor's name, or boss | why]]; HR then asks the boss for a "
            "yes, so say that you will pass it on to HR. You may also disagree, and then there is no marker. Never say you did it without the marker, and never mention the marker."
        )

    # --- doing it ---------------------------------------------------------------------------------
    def hire(self, m: "Agent", count: int, role: str, why: str = "") -> str:
        role = _text(role, 120)
        if not role:
            return "Say what kind of person the team needs."
        open_now = next((v for v in self.hr.vac.open_ones() if v["kind"] == "team" and v["role"].lower() == role.lower() and self.w.teams.lead(v["manager"]) is m), None)
        if open_now and not why:
            return f"There is already an open position for {role}."
        count = max(1, min(MAX_HIRES, count))
        vac, err = self.hr.vac.open("team", role, m, count)
        if vac is None:
            return err
        self.note(m, f"opened a vacancy for {count} x {role}" + (f" ({why})" if why else ""))
        return ""

    def fire(self, m: "Agent", name: str, reason: str, tell: bool) -> str:
        from .hr import HRError

        who = self._mine(m, name)
        if who is None:
            return f"'{_text(name, 40)}' is not somebody on {m.name}'s team."
        reason = _text(reason, 200) or "no reason given"
        try:
            after = self.hr._do_teamcut({"manager_id": m.id, "count": 1, "reason": reason, "staff_id": who.id})
        except HRError as e:
            return str(e)
        self.note(m, f"let {who.name} ({who.role}) go: {reason}")
        self.w.schedule(after)
        err = self.hire(m, 1, who.role, f"to replace {who.name}")
        if err:
            log.warning("No replacement for %s: %s", who.id, err)
        if tell and (dm := self.hr.dm(m)) and dm.agent != m.id and self.w.s.settings.dm_channels:  # you have no private chat with them: HR brings it
            self.w.tell(self.hr.dm(), self.hr.agent, f"{m.name} let {who.name} ({who.role}) on their team go. Reason: {reason}. You don't need anything from the boss.")
        elif tell and dm:
            self.w.tell(dm, m, f"You let {who.name} ({who.role}) on your team go. Reason: {reason}. " + ("You are looking for a replacement. " if not err else "") + "You don't need anything from the boss.")
        return ""

    def give_raise(self, m: "Agent", name: str, pct: int) -> str:
        who = self._mine(m, name)
        if who is None:
            return f"'{_text(name, 40)}' is not somebody on {m.name}'s team."
        if pct < 1:
            return "A raise needs a percentage."
        pct = min(MAX_RAISE, pct)
        self.hr.apply_raise(who, pct)
        self.note(m, f"gave {who.name} a raise of {pct}%")
        return ""

    def review(self, m: "Agent", name: str, rating: int, note: str) -> None:
        who = self._mine(m, name)
        if who is None or not 1 <= rating <= 5:
            return
        note = _text(note, 200)
        self.state.add_review(self.w.now(), who.id, rating, note, "", "none")
        self.state.update_person(who.id, last_review_ts=self.w.now(), rating=rating)
        if self.s.settings.memory_enabled:
            self.state.add_memory(who.id, f"{m.name} reviewed my work: {rating}/5. {note}", 2, self.w.now())
        self.note(m, f"reviewed {who.name}: {rating}/5. {note}")

    async def move(self, m: "Agent", name: str, to: str, why: str) -> str:
        """Not theirs to decide alone: it becomes a proposal."""
        who = self._mine(m, name)
        if who is None:
            return f"'{_text(name, 40)}' is not somebody on {m.name}'s team."
        waiting = len(self.state.pending_proposals())
        result = await self.hr.cmd_move(who.id, to, asked_by=m, why=why)
        if len(self.state.pending_proposals()) == waiting:
            return result
        self.note(m, f"suggested another supervisor for {who.name}: {_text(to, 40)}" + (f" ({_text(why, 120)})" if why else "") + "; the boss decides")
        return ""

    def _mine(self, m: "Agent", name: str) -> "Agent | None":
        name = _text(name, 60).lstrip("@")
        return next((p for p in self.w.teams.agents_of(m) if p.id == name.lower()), None) or (
            p if (p := self.w.teams.find_named(m, name)) and p.staff else None)

    async def run_requests(self, m: "Agent", ch: "Channel", markers: list[str]) -> None:
        """Markers from an answer to you. What could not be done is said by the supervisor."""
        failed = []
        for raw in list(dict.fromkeys(markers))[:MAX_ACTIONS]:
            verb, *args = [x.strip() for x in raw.split("|")]
            args += ["", "", ""]
            verb = verb.lower()
            if verb == "hire":
                failed.append(self.hire(m, _int(args[0], 1), args[1]))
            elif verb == "fire":
                failed.append(self.fire(m, args[0], args[1], tell=False))
            elif verb == "raise":
                failed.append(self.give_raise(m, args[0], _int(args[1], 0)))
            elif verb == "move":
                failed.append(await self.move(m, args[0], args[1], args[2]))
        if (failed := [x for x in failed if x]):
            self.w.tell(ch, m, "This did not go through: " + " ".join(failed))

    # --- looking at their team by themselves -------------------------------------------------------------
    def look_prompt(self, m: "Agent") -> str:
        w = self.w
        from .hr import money

        people = []
        others = ", ".join(f"{x.id} = {x.name}, {x.role}" for x in w.teams.managers() if x is not m and not x.staff)
        own_work = w.tasks.on and sum(t["owner"] == m.id for t in w.tasks.orders()) < 2
        for p in w.teams.agents_of(m):
            said = [_text(r["text"], 140) for r in self.state.recent_by_author(p.id, 3)]
            past = [f"{r['rating']}/5 {_text(r['strengths'], 80)}" for r in self.state.reviews(p.id, 2)]
            work = f" Work: {w.tasks.record(p)}." if w.tasks.on else ""
            people.append(f"- {p.id}: {p.name}, {p.role}, {money(p.salary)}/year. {p.personality}\n  Reviews: {'; '.join(past) or 'none'}. "
                          f"Remembers: {'; '.join(w.memory_lines(p.id)[-3:]) or 'nothing'}.{work} Said lately: {' / '.join(said) or 'nothing'}")
        return (
            f"Company: {self.s.company}. {self.s.setting}\nIt is {w.local_now():%A %d %B %H:%M}. Company state: {w.stats_line()}. Monthly payroll: {money(self.hr.monthly_payroll())}.\n"
            f"Ongoing situations: {'; '.join(w.ongoing()) or 'none'}\n\nSUPERVISOR\n{m.name}, {m.role}. {m.personality}\nRemembers: {'; '.join(w.memory_lines(m.id)) or 'nothing special'}\n"
            f"Open positions: {self._vacancies(m)}\nDecided lately:\n{chr(10).join(self.lines(m)) or '- nothing'}\n\nTHEIR TEAM\n" + "\n".join(people) + "\n\n"
            f"What does {m.name} do about their team today? It is entirely their own decision, in character, and it follows from what is written above: what the boss asked for, "
            "what was agreed in meetings, the work there is, how people do. On most days nothing about the people themselves is needed. Hiring costs money every month; somebody who is let go is replaced "
            "automatically, which takes days. Never invent an incident as the reason.\n"
            + (f"THE WORK THEIR PEOPLE DO: {w.tasks.section(m) or 'nothing is running.'}\nIf their people have little to do, {m.name} starts one ordinary piece of work that belongs to this team and follows from the "
               "above (at most one): something with a clear result within days, no hiring, no invented customers or money.\n" if own_work else "")
            +             'Output {"actions": [...]}, empty if nothing is needed. Each action is one of: {"do": "hire", "count": 1, "role": "<job title and what kind of person>"}, '
            '{"do": "fire", "who": "<id>", "reason": "<max 20 words>"}, {"do": "raise", "who": "<id>", "percent": 1-20}, '
            '{"do": "review", "who": "<id>", "rating": 1-5, "note": "<max 25 words>"}'
            + (f', {{"do": "move", "who": "<id>", "to": "<id of another supervisor: {others}>", "why": "<max 20 words>"}} (only a suggestion to the boss; rarely, when somebody clearly belongs on that other team)' if others else "")
            + (', {"do": "task", "what": "<what has to be achieved, one or two sentences>", "days": <1-10>}.' if own_work else ".")
        )

    async def step(self) -> bool:
        """Work hours, every tick. At most one supervisor at a time."""
        if not self.on or self.w.blocked():
            return False
        w, gap = self.w, max(1.0, self.s.settings.supervisor_look_hours) * 3600
        for m in w.teams.managers():
            if m.staff or w.teams.rest(m) or w.absence(m.id) or w.cal.in_meeting(m.id):
                continue
            key, due = f"look:{m.id}", self.state.get(f"look:{m.id}")
            if due is None:  # not all on the same moment
                self.state.put(key, str(w.now() + w.rng.uniform(0.05, 0.3) * gap))
            elif float(due) <= w.now():
                self.state.put(key, str(w.now() + w.rng.uniform(0.7, 1.3) * gap))
                await self.look(m)
                return False  # nothing was said out loud
        return False

    async def look(self, m: "Agent") -> int:
        """Returns how many things they did."""
        from .hr import parse_json

        try:
            d = parse_json(await self.w.complete(self.s.settings.main_model, SYSTEM, self.look_prompt(m), 900, what="Looks after their team", who=m.name)) or {}
        except Exception:
            log.warning("%s could not look after their team", m.id, exc_info=True)
            return 0
        before, acts = len(self.done()), d.get("actions")
        if self.s.agent(m.id) is not m:
            return 0
        n = 0
        for x in [x for x in acts if isinstance(x, dict)][:MAX_ACTIONS] if isinstance(acts, list) else []:
            do, who = str(x.get("do", "")).lower(), str(x.get("who", ""))
            err = ""
            if do == "hire":
                err = self.hire(m, _int(x.get("count"), 1), str(x.get("role") or ""))
            elif do == "fire":
                err = self.fire(m, who, str(x.get("reason") or ""), tell=True)
            elif do == "raise":
                err = self.give_raise(m, who, _int(x.get("percent"), 0))
            elif do == "move":
                err = await self.move(m, who, str(x.get("to") or ""), str(x.get("why") or ""))
            elif do == "review":
                self.review(m, who, _int(x.get("rating"), 0), str(x.get("note") or ""))
            elif do == "task" and self.w.tasks.on and sum(t["owner"] == m.id for t in self.w.tasks.orders()) < 2:
                err = self.w.tasks.order(m, str(x.get("what") or ""), self.w.tasks._due(max(1, min(10, _int(x.get("days"), 3)))), m.id)
            else:
                continue
            n += not err
            if err:
                log.info("%s: %s not done: %s", m.id, do, err)
        log.info("%s looked after their team: %d done (log %d -> %d)", m.id, n, before, len(self.done()))
        return n

    # --- choosing somebody ----------------------------------------------------------------------------------
    async def choose(self, vac: dict, m: "Agent") -> None:
        """The applications are in: their future supervisor talks to them and picks. Not enough good people: the search goes on."""
        from .hr import parse_json

        hr, w = self.hr, self.w
        want = vac["count"] - vac["filled"]
        pool = [a for a in vac["applicants"] if not (row := hr.vac._row_for(vac, a)) or row["status"] == "pending"]
        picks: list[dict] = []
        why: dict = {}
        if pool:
            about = "\n".join(f"- {a['id']}: {a['name']}, {a['role']}. {a['personality']}" for a in pool)
            try:
                d = parse_json(await w.complete(
                    self.s.settings.main_model, CHOOSE_SYSTEM,
                    f"Company: {self.s.company}. {self.s.setting}\n\nSUPERVISOR\n{m.name}, {m.role}. {m.personality}\nRemembers: {'; '.join(w.memory_lines(m.id)) or 'nothing special'}\n"
                    f"The team: {', '.join(f'{p.name} ({p.role})' for p in w.teams.agents_of(m)) or 'nobody yet'}\n\nThey are looking for {want} x {vac['role']} and have talked to these applicants:\n{about}\n\n"
                    f"Whom does {m.name} hire, in character? At most {want}. Leave out who really doesn't fit; the search then goes on, which costs days.\n"
                    'Output {"hire": ["<id>"], "why": {"<id>": "<what they thought of this person, max 15 words>"}}, with a "why" for everyone.',
                    500, what="Chooses someone for their team", who=m.name)) or {}
                chosen = d.get("hire") if isinstance(d.get("hire"), list) else []
                picks = [a for a in pool if a["id"] in chosen][:want]
                why = d.get("why") if isinstance(d.get("why"), dict) else {}
            except Exception:
                log.warning("%s could not choose; taking who came first", m.id, exc_info=True)
                picks = pool[:want]
        if (hr.vac.get(vac["id"]) or {}).get("status") != "open":  # closed in the meantime
            return
        for spec in picks:
            row = hr.vac._row_for(vac, spec)
            if row is None:
                kind, summary, payload, _ = hr.vac._proposal_for(vac, spec)
                pid = self.state.add_proposal(w.now(), kind, None, json.dumps(payload), summary)
                fresh = hr.vac.get(vac["id"])
                fresh["proposals"].append(pid)
                hr.vac._update(fresh)
            else:
                pid = row["id"]
            hr.decide(pid, True)
            if self.state.proposal(pid)["status"] == "approved":
                self.note(m, f"chose {spec['name']} as {spec['role']}: {_text(why.get(spec['id']), 120) or 'the best of the applicants'}")
        if (now := hr.vac.get(vac["id"])) and now["status"] in ("open", "review"):
            hr.vac.again(now)
