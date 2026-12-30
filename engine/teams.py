"""Teams: the people *below* your supervisors.

A manager with `team_size: N` in the yaml leads a team of N people. With `team_agents` (the default) every one of them is a full
employee: invented a few at a time by the model, then an `Agent` in `scenario.agents` with `staff=True`, like anyone who was hired.
`teamsize:<id>` then only counts the ones who still have to be invented.

With `team_agents: false` they are lighter. A few of them (`team_named`) are real, named
characters with their own personality, invented once by the model and then kept in the database. The rest are
headcount: they exist in the prompts ("you manage 14 people") but have no face.

What it adds to the chat:
- **Huddles.** Now and then a manager and one to three of their people have a short exchange in a channel the
  manager is in: a problem, a question, a small win, banter. One cheap model call writes the whole scene, code
  checks it (only these people, short lines, a hard cap), then it is posted line by line like normal chat.
- **Follow-through.** If a manager answers you and names someone on their team ("I'll ask Lena"), that person
  may speak up a moment later.
- **You can talk to them.** `@lena` in a channel their manager is in: they answer, junior-sized, and the
  manager sometimes steps in.

Those lighter staff are plain `Agent` objects that are *not* in `scenario.agents`, so HR, relationships and polls ignore them.
They are never given stats, salaries or authority: they can talk, they cannot change the company.
Honesty rules as everywhere: the model proposes words, code decides who speaks, how much, and how often."""
from __future__ import annotations

import asyncio
import json
import logging
import re

from .scenario import PLAYER, Agent, Channel, compute_ranks
from .social import _json

log = logging.getLogger("agentco.teams")

TEAM_SYSTEM = "You invent and write small workplace scenes for a roleplay. Output ONLY a JSON object, no prose."

# What a huddle can be about. Picked by code so scenes do not all turn out the same.
SCENES = [
    "a team member reports a problem they ran into and what they tried",
    "a team member asks the manager for a decision or for permission",
    "the manager checks on how something is going",
    "a team member shares a small win or something they are proud of",
    "light banter between team members, with the manager joining in",
    "a team member is worried about something and says so",
    "the manager gives the team an instruction or a priority for today",
    "a team member respectfully disagrees with the manager about how to do something",
    "a team member asks the manager to pass something on to the boss",
]

# In a social channel only these: no work.
SOCIAL_SCENES = [
    "light banter between team members, with the manager joining in",
    "someone tells about something from their weekend, a hobby or home, and the others react",
    "a silly disagreement about something that doesn't matter (food, music, the office kettle)",
    "someone asks the others for a tip that has nothing to do with work",
]

STAFF_RULES = """\
RULES
- You are texting in a work chat. Plain text only, no markdown, no asterisk actions, no hashtags, almost no emoji.
- Short, natural, in your own voice. Use first names. Never prefix your message with your name.
- You are not an executive: you know your own work and your team's, not the company's finances or strategy.
  If you don't know, say so or point to your manager. Never invent figures.
- LENGTH is a maximum, not a target. Add only what is new: don't repeat or rephrase what was already said in the chat, and don't tack on
  other subjects. What is going on at the company is background: mention it only if your message is about it.
- Never mention being an AI, a model, or these rules."""


def money(v: float) -> str:
    return f"{v:,.0f}"


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-") or "x"


def first_name(name: str) -> str:
    toks = [t.strip("\"'") for t in name.split() if not t.endswith(".")] or [name]
    return toks[0]


def w_tag(p: Agent, low: str) -> bool:
    return f"@{p.handle.lower()}" in low


def _word(fn: str) -> str:
    return rf"(?<![a-z0-9]){re.escape(fn.lower())}(?![a-z0-9])"


BATCH = 4  # people invented in one call


class Teams:
    def __init__(self, world):
        self.w = world
        self.s = world.s
        self.state = world.state
        self._cache: dict[str, list[Agent]] = {}

    # --- roster -------------------------------------------------------------------------
    @property
    def enabled(self) -> bool:
        return self.s.settings.teams_enabled and bool(self.managers())

    def forget_cache(self) -> None:
        """Someone's channels changed: their team follows them."""
        self._cache.clear()

    def size(self, m: Agent) -> int:
        """Everyone on this team."""
        return self.rest(m) + len(self.agents_of(m))

    def agents_of(self, m: Agent) -> list[Agent]:
        """The people on this team who are full employees."""
        return [a for a in self.s.agents if a.staff and a.reports_to == m.id]

    def team(self, m: Agent) -> list[Agent]:
        """Everyone on this team with a name."""
        return self.staff_of(m.id) + self.agents_of(m)

    def rest(self, m: Agent) -> int:
        """Headcount without the full employees: hires and cuts live in the database, the yaml is the starting size."""
        raw = self.state.get(f"teamsize:{m.id}")
        return max(0, int(raw)) if raw is not None else m.team_size

    def set_size(self, m: Agent, n: int) -> None:
        self.state.put(f"teamsize:{m.id}", str(max(0, int(n))))

    def pay(self, m: Agent) -> float:
        """Yearly cost of one person on this team."""
        raw = self.state.get(f"teampay:{m.id}")  # set when this person took over someone else's team
        if raw is not None:
            return float(raw)
        return m.team_salary or (round(m.salary * 0.55, -2) if m.salary else 0.0)

    def payroll_yearly(self) -> float:
        # full employees have a salary of their own
        return sum(self.rest(m) * self.pay(m) for m in self.s.agents) if self.s.settings.teams_enabled else 0.0

    def managers(self) -> list[Agent]:
        return [a for a in self.s.agents if self.size(a) > 0]

    def staff_of(self, manager_id: str) -> list[Agent]:
        if manager_id in self._cache:
            return self._cache[manager_id]
        raw = self.state.get(f"staff:{manager_id}")
        mgr = self.s.agent(manager_id)
        public = [c for c in (mgr.channels if mgr else []) if (ch := self.s.channel(c)) and self.allowed_in(ch)]
        out = [
            Agent(
                id=d["id"], name=d["name"], role=d["role"], personality=d["personality"], voice=d.get("voice", ""),
                reports_to=manager_id, channels=list(public), rank=(mgr.rank + 1) if mgr else 99,
            )
            for d in (json.loads(raw) if raw else [])
        ]
        self._cache[manager_id] = out
        return out

    def all_staff(self) -> list[Agent]:
        return [p for m in self.managers() for p in self.staff_of(m.id)]

    def unnamed(self, m: Agent) -> int:
        return max(0, self.rest(m) - len(self.staff_of(m.id)))

    def manager_of(self, staff: Agent) -> Agent | None:
        return self.s.agent(staff.reports_to)

    @staticmethod
    def allowed_in(ch: Channel) -> bool:
        return not ch.private and not ch.managers_only

    def in_channel(self, ch: Channel) -> list[Agent]:
        """Named staff who can be seen in this channel: their manager is a member and team members are let in."""
        if not self.allowed_in(ch):
            return []
        return [p for m in self.s.members(ch.id) if self.size(m) > 0 for p in self.staff_of(m.id)]

    def _taken_names(self) -> set[str]:
        taken = {t for a in self.s.agents for t in a.aliases()}
        taken |= {a.handle.lower() for a in self.s.agents}
        taken |= {first_name(p.name).lower() for p in self.all_staff()}
        taken |= self.w.hr.offers.names()  # people who have yet to start
        return taken

    # --- creating a team -------------------------------------------------------------------
    def generate_prompt(self, m: Agent, n: int) -> str:
        about = f"\nWhat the team does: {m.team_about}" if m.team_about else ""
        taken = ", ".join(sorted({first_name(a.name) for a in self.s.agents} | {first_name(p.name) for p in self.all_staff()}))
        return (
            f"Company: {self.s.company}. {self.s.tagline}\n{self.s.setting}\n\n"
            f"Manager: {m.name}, {m.role}. {m.personality}\n"
            f"Their team has {self.size(m)} people.{about}\n"
            f"Already known: {', '.join(f'{p.name} ({p.role})' for p in self.team(m)) or 'nobody yet'}\n\n"
            f"Invent {n} more of them. Make them a believable mix (different seniority, "
            f"temperament and background; not all eager, not all cynical) with roles that fit this department. They are "
            f"junior to the manager and should not feel like clones of the manager or each other.\n"
            f"First names already used in the company (do NOT reuse): {taken}\n\n"
            'Return {"people":[{"name":"First Last","role":"short job title","personality":"1-2 sentences: temperament, '
            'what they care about, one small human detail","voice":"how they write in chat, under 15 words"}]}'
        )

    def sanitize_people(self, d, m: Agent, n: int, avoid: set[str] | None = None) -> list[dict]:
        out, taken = [], self._taken_names() | (avoid or set())
        people = d.get("people", []) if isinstance(d, dict) else []
        for p in people if isinstance(people, list) else []:
            if not isinstance(p, dict):
                continue
            name = re.sub(r"\s+", " ", str(p.get("name", ""))).strip()[:40]
            role = re.sub(r"\s+", " ", str(p.get("role", ""))).strip()[:50]
            pers = re.sub(r"\s+", " ", str(p.get("personality", ""))).strip()[:300]
            voice = re.sub(r"\s+", " ", str(p.get("voice", ""))).strip()[:120]
            if not (name and role and pers) or not re.fullmatch(r"[^\W\d_][\w .'\"-]*", name):
                continue
            fn = first_name(name).lower()
            if len(fn) < 3 or fn in taken or fn == self.s.player_name.lower():
                continue
            taken.add(fn)
            out.append({"id": f"{m.id}-{slug(fn)}", "name": name, "role": role, "personality": pers, "voice": voice})
            if len(out) >= n:
                break
        return out

    async def ensure_team(self, m: Agent) -> bool:
        """Invent the named people of a team (once). Returns True if the team now exists."""
        if self.state.get(f"staff:{m.id}") is not None:
            return True
        n = min(self.s.settings.team_named, self.rest(m))
        if n <= 0:
            return False
        try:
            d = _json(await self.w.complete(self.s.settings.chatter_model, TEAM_SYSTEM, self.generate_prompt(m, n), 900, what="Makes up a team", who=m.name))
        except Exception:
            log.exception("Could not invent the team of %s", m.id)
            return False
        people = self.sanitize_people(d, m, n)
        if not people:
            log.warning("Team of %s: the model gave nothing usable, will retry later", m.id)
            return False
        self.state.put(f"staff:{m.id}", json.dumps(people))
        self._cache.pop(m.id, None)
        log.info("Team of %s: %s", m.id, ", ".join(p["name"] for p in people))
        return True

    # --- full employees ----------------------------------------------------------------------
    @property
    def full(self) -> bool:
        return self.s.settings.teams_enabled and self.s.settings.team_agents

    def enlist(self, m: Agent, spec: dict, since: float) -> Agent:
        """This person becomes a full employee on m's team. They keep the id (and so the face) they had."""
        from .hr import agent_spec

        aid, n = spec["id"], 2
        while self.state.person(aid) or self.s.agent(aid) or self.s.channel(f"dm-{aid}"):  # someone with this id left earlier
            aid, n = f"{spec['id']}{n}", n + 1
        a = Agent(aid, spec["name"], spec["role"], spec["personality"], reports_to=m.id, voice=spec.get("voice", ""), salary=self.pay(m), staff=True,
                  channels=[c for c in m.channels if (ch := self.s.channel(c)) and self.allowed_in(ch)])
        self.state.ensure_person(a.id, since, a.salary, spec=json.dumps(agent_spec(a)))
        self.s.agents.append(a)
        self.w.chans.joined(a)
        compute_ranks(self.s.agents)
        return a

    def adopt(self) -> None:
        """At start: named people from before `team_agents` become full employees."""
        if not self.full:
            return
        since = min((r["hired_ts"] for r in self.state.people()), default=self.w.now())  # they were here all along
        for m in list(self.s.agents):
            for spec in (known := self._named_specs(m)):
                self.enlist(m, spec, since)
            if known:
                left = max(0, self.rest(m) - len(known))
                self._save_named(m, [])
                self.set_size(m, left)

    async def grow(self, m: Agent) -> bool:
        """Invent the next few people of a team."""
        n = min(BATCH, self.rest(m))
        try:
            d = _json(await self.w.complete(self.s.settings.chatter_model, TEAM_SYSTEM, self.generate_prompt(m, n), 1200, what="Makes up a team", who=m.name))
        except Exception:
            log.exception("Could not invent the team of %s", m.id)
            return False
        people = self.sanitize_people(d, m, n)
        if not people or self.s.agent(m.id) is not m:
            return False
        since = min((r["hired_ts"] for r in self.state.people()), default=self.w.now())
        for spec in people[: self.rest(m)]:
            self.enlist(m, spec, since)
            self.set_size(m, self.rest(m) - 1)
        if self.w.roster_changed:
            await self.w.roster_changed()
        return True

    def _dismiss(self, a: Agent, reason: str) -> None:
        self.state.update_person(a.id, status="left", left_ts=self.w.now(), left_reason=reason)
        self.s.agents.remove(a)
        self.s.channels = [c for c in self.s.channels if c.agent != a.id]

    # --- hires and cuts (decided by the boss through HR) ---------------------------------------
    def _save_named(self, m: Agent, people: list[dict]) -> None:
        self.state.put(f"staff:{m.id}", json.dumps(people))
        self._cache.pop(m.id, None)

    def _named_specs(self, m: Agent) -> list[dict]:
        raw = self.state.get(f"staff:{m.id}")
        return json.loads(raw) if raw else []

    def add_person(self, m: Agent, person: dict) -> Agent | None:
        """Someone hired through a vacancy joins the team: headcount +1, and they are a named character. Returns them if they are a full employee."""
        if self.full:
            return self.enlist(m, person, self.w.now())
        self._save_named(m, self._named_specs(m) + [person])
        self.set_size(m, self.rest(m) + 1)
        return None

    def _leaving(self, m: Agent, count: int, who: Agent | None) -> list[Agent]:
        """Which full employees go when `count` people (or `who`) are cut."""
        agents = self.agents_of(m)
        return [who] if who in agents else agents[len(agents) - max(0, count - self.rest(m)):] if who is None else []

    def pay_of(self, m: Agent, count: int, who: Agent | None = None) -> float:
        """What the people who would be cut cost a year: full employees their own salary, the others the usual pay on this team."""
        out = self._leaving(m, count, who)
        return sum(a.salary for a in out) + max(0, count - len(out)) * self.pay(m)

    def remove_people(self, m: Agent, count: int, who: Agent | None = None) -> list[Agent]:
        """Cut `count` people (a named one if `who` is given). Anonymous headcount goes first; if that is not enough,
        the most recent named people go too. Returns the named people who left."""
        out = self._leaving(m, count, who)
        for a in out:
            self._dismiss(a, "cut from the team")
        if out:
            count -= len(out)
            if count <= 0:
                return out
        named = self._named_specs(m)
        gone: list[dict] = []
        if who is not None:
            gone = [d for d in named if d["id"] == who.id]
            count = 1
        else:
            over = count - self.unnamed(m)
            gone = named[len(named) - over:] if over > 0 else []
        left = [d["id"] for d in gone]
        gone_agents = [p for p in self.staff_of(m.id) if p.id in left]
        self._save_named(m, [d for d in named if d["id"] not in left])
        self.set_size(m, self.rest(m) - count)
        return gone_agents + out

    # --- when a supervisor is let go -----------------------------------------------------------
    def successor_for(self, m: Agent) -> Agent | None:
        """Who takes over the team: their own manager, otherwise their best-paid direct report. None if there is nobody."""
        up = self.s.agent(m.reports_to)
        return up or max((r for r in self.s.reports_of(m.id) if not r.hr and not r.staff), key=lambda r: r.salary, default=None)

    def hand_over(self, m: Agent, to: Agent) -> None:
        """Everyone on the team keeps their job and pay under the new manager (merging with a team they already have)."""
        mine, theirs = self.rest(m), self.rest(to)
        pay = (mine * self.pay(m) + theirs * self.pay(to)) / (mine + theirs)
        if self.state.get(f"staff:{m.id}") is not None:  # if nobody was named yet, they are invented later as usual
            self._save_named(to, self._named_specs(to) + self._named_specs(m))
        self.set_size(to, mine + theirs)
        self.state.put(f"teampay:{to.id}", str(pay))
        self.follow(m, to)
        self._drop(m)

    def follow(self, m: Agent, to: Agent) -> None:
        """Whoever still looks for m's team finds it with `to`."""
        self.state.put(f"team_to:{m.id}", to.id)

    def disband(self, m: Agent) -> None:
        self._drop(m)

    def _drop(self, m: Agent) -> None:
        self._save_named(m, [])
        self.set_size(m, 0)

    def lead(self, manager_id: str | None) -> Agent | None:
        """The supervisor with this id, or whoever took over their team since."""
        seen: set[str] = set()
        while manager_id and manager_id not in seen:
            if (a := self.s.agent(manager_id)):
                return a
            seen.add(manager_id)
            manager_id = self.state.get(f"team_to:{manager_id}")
        return None

    def find_named(self, m: Agent, text: str) -> Agent | None:
        low = (text or "").lower()
        hits = [p for p in self.team(m) if re.search(_word(first_name(p.name)), low) or p.name.lower() in low]
        return hits[0] if len(hits) == 1 else None

    def applicant_prompt(self, m: Agent, role: str, avoid: list[str]) -> str:
        about = f"What the team does: {m.team_about}\n" if m.team_about else ""
        return (
            f"Company: {self.s.company}. {self.s.tagline}\n{self.s.setting}\n\n"
            f"{m.name} ({m.role}) is hiring for their team: {role}.\n{about}"
            f"Current team: {', '.join(f'{p.name} ({p.role})' for p in self.team(m)) or 'not introduced yet'}\n"
            f"Other applicants so far (make this one clearly different): {', '.join(avoid) or 'none'}\n\n"
            "Invent ONE realistic applicant for this job: a believable background, a clear temperament, a small human detail. "
            "First names already used in the company must not be reused: "
            f"{', '.join(sorted({first_name(a.name) for a in self.s.agents} | {first_name(p.name) for p in self.all_staff()}))}.\n"
            'Return {"people":[{"name":"First Last","role":"job title","personality":"1-2 sentences","voice":"how they write, under 15 words"}]}'
        )

    # --- prompts ---------------------------------------------------------------------------
    def section(self, a: Agent) -> str:
        """System-prompt text for a manager: who is on their team (so they mention real people, not invented ones)."""
        if not self.s.settings.teams_enabled or self.size(a) <= 0:
            return ""
        staff = self.team(a)
        if not staff:
            return ""
        lines = "\n".join(f"- @{first_name(p.name)}: {p.name}, {p.role}. {p.personality}" for p in staff)
        rest = self.unnamed(a)
        return (
            f"YOUR TEAM (you manage {self.size(a)} people; together they cost {money(self.size(a) * self.pay(a) / 12)} a month)\n{lines}\n"
            + (f"The other {rest} are not named; refer to them only as 'the team', 'a couple of the guys' and so on.\n" if rest else "")
            + "You work with these people every day: mention them naturally when it fits ('I'll ask Lena', 'Sam found it'), "
            "hand them work, vouch for them or complain about them. Never invent other named team members."
            + (f"\n\n{own}" if (own := self.w.hr.lead.section(a)) else "")
        )

    def staff_system(self, p: Agent, social: bool = False) -> str:
        m = self.manager_of(p)
        mates = [first_name(x.name) for x in self.staff_of(p.reports_to) if x.id != p.id]
        parts = [
            f"You are {p.name}, {p.role} at {self.s.company}, on the team of {m.name} ({m.role}).",
            f"SETTING\n{self.s.setting}",
            f"YOUR PERSONALITY\n{p.personality}",
        ]
        if p.voice:
            parts.append(f"YOUR WRITING VOICE (subtle)\n{p.voice}")
        parts.append(
            f"WORK\nYour manager is {m.name} (@{m.handle}). Teammates you know: {', '.join(mates) or 'a few others'}. "
            f"The company founder is {self.s.player_name} ({self.s.player_title}); you rarely talk to them directly."
        )
        if not social and (ongoing := self.w.ongoing()):
            parts.append("WHAT IS GOING ON AT THE COMPANY (what everyone has heard)\n" + "\n".join(f"- {x}" for x in ongoing))
        parts.append(f"Local time is {self.w.local_now():%A %H:%M}.")
        parts.append(STAFF_RULES)
        return "\n\n".join(parts)

    @staticmethod
    def _person_line(a: Agent, tag: str) -> str:
        return f"[{a.id}] {a.name}, {a.role} ({tag}). {a.personality}" + (f" Writes: {a.voice}" if a.voice else "")

    def huddle_prompt(self, m: Agent, team: list[Agent], ch: Channel, scene: str) -> str:
        st = self.s.settings
        topic = f" - {ch.topic}" if ch.topic else ""
        mem = [] if ch.social else self.w.memory_lines(m.id)
        situation = "" if ch.social else f"Company state: {self.w.stats_line()}\nOngoing situations: {'; '.join(self.w.ongoing()) or 'none'}\n"
        about = (
            f"- {self.w.topic_rule(ch)}\n" if ch.social
            else "- Make it about their actual work and the situations above. Stay within what fits the channel topic.\n"
        )
        people = "\n".join([self._person_line(m, "the manager")] + [self._person_line(p, "team member") for p in team])
        return (
            f"Company: {self.s.company}. {self.s.tagline}\n{self.s.setting}\n"
            f"{situation}Local time: {self.w.local_now():%A %H:%M}.\n\n"
            f"Channel: #{ch.label}{topic}\nRecent messages there:\n{self.w.transcript(ch)}\n\n"
            + (f"The manager remembers: {'; '.join(mem)}\n\n" if mem else "")
            + f"PEOPLE IN THIS EXCHANGE (use their ids in \"who\")\n{people}\n\n"
            f"Write a short, realistic exchange in the channel between the manager and the team members above.\n"
            f"Kind of moment: {scene}.\n"
            f"- 2 to {st.team_max_lines} lines in total, each one short (a few words to two sentences), like real chat.\n"
            "- They talk to each other, not to the boss (the boss is not in this conversation; do not address or mention the boss "
            "unless a line is the manager saying they will pass something on).\n"
            + about
            + "- Team members know their own work, not the company's finances. No new figures, no decisions that would change the "
            "company (money, hiring, firing); at most someone says they will raise it.\n"
            "- Everyone keeps their own voice. Do not force jokes or catchphrases. Do not repeat the recent messages or each other: every line adds something.\n"
            'Return {"lines":[{"who":"<id>","text":"<message>"}]}. If nothing natural fits right now, return {"lines":[]}.'
        )

    # --- validation ------------------------------------------------------------------------
    def sanitize_lines(self, d, cast: list[Agent]) -> list[tuple[Agent, str]]:
        """cast[0] is the manager; the rest are team members."""
        by_id = {a.id: a for a in cast}
        out: list[tuple[Agent, str]] = []
        lines = d.get("lines", []) if isinstance(d, dict) else []
        for ln in lines if isinstance(lines, list) else []:
            if not isinstance(ln, dict) or ln.get("who") not in by_id:
                continue
            a = by_id[ln["who"]]
            text = re.sub(rf"^\**{re.escape(a.name)}\**\s*:\s*", "", str(ln.get("text", "")).strip(), flags=re.I)
            text = re.sub(rf"@{re.escape(self.s.player_name)}\b[,:]?\s*", "", text, flags=re.I).strip()
            if not text:
                continue
            out.append((a, self.w.trim(text)))
            if len(out) >= self.s.settings.team_max_lines:
                break
        if not any(a.id != cast[0].id for a, _ in out):  # a scene needs at least one team member talking
            return []
        return out

    # --- huddles ---------------------------------------------------------------------------
    def _huddle_options(self) -> list[tuple[Agent, Channel]]:
        cap = self.s.settings.max_agent_streak
        out = []
        for m in self.managers():
            if self.w.absence(m.id) or not self.team(m):
                continue
            for cid in m.channels:
                ch = self.s.channel(cid)
                if ch and self.allowed_in(ch) and self.state.agent_streak(ch.id) < cap and self.w._quiet.get(ch.id, 0) <= self.w.now() and not self.w.boss_waiting(ch):
                    out.append((m, ch))
        return out

    async def step(self) -> bool:
        """Scheduler hook (work hours). Builds missing teams first, then now and then stages a huddle."""
        st, w = self.s.settings, self.w
        if not self.enabled:
            return False
        for m in self.managers():
            if (self.rest(m) > 0 if self.full else self.state.get(f"staff:{m.id}") is None) and float(self.state.get(f"staffwait:{m.id}", "0")) <= w.now():
                if not await (self.grow(m) if self.full else self.ensure_team(m)):  # do not hammer the model if it keeps failing
                    self.state.put(f"staffwait:{m.id}", str(w.now() + 1800))
                return True
        if w.rng.random() >= st.team_chance:
            return False
        if w.now() - float(self.state.get("team_ts", "0")) < st.team_gap_minutes * 60:
            return False
        options = self._huddle_options()
        if not options:
            return False
        weights = [o[1].weight * (1 + 0.1 * min(self.size(o[0]), 20)) * w.warmth(o[1]) for o in options]
        m, ch = w.rng.choices(options, weights=weights)[0]
        return await self.huddle(m, ch)

    async def huddle(self, m: Agent, ch: Channel, scene: str | None = None) -> bool:
        w, st = self.w, self.s.settings
        staff = [p for p in self.team(m) if ch.id in p.channels and not w.absence(p.id) and not w.cal.in_meeting(p.id)]
        if not staff or w.cap_reached():
            return False
        team = w.rng.sample(staff, min(len(staff), w.rng.choice([1, 2, 2, 3])))
        scene = scene or w.rng.choice(SOCIAL_SCENES if ch.social else SCENES)
        async with w.locks[ch.id]:
            if w.boss_waiting(ch):  # the boss spoke while we waited for the channel: they get their answer first
                return False
            w.state.put("team_ts", str(w.now()))
            started = w.now()
            try:
                raw = await w.complete(st.chatter_model, TEAM_SYSTEM, self.huddle_prompt(m, team, ch, scene), 700, what="A team talks among themselves",
                                       who=", ".join(x.name for x in [m, *team]), place=f"#{ch.label}")
                d = _json(raw)
            except Exception:
                log.exception("Huddle of %s failed", m.id)
                return False
            lines = self.sanitize_lines(d, [m, *team])
            if not lines:
                w._quiet[ch.id] = w.now() + w.rng.uniform(*st.pass_backoff_minutes) * 60
                return False
            for i, (a, text) in enumerate(lines):
                if w.cap_reached() or w.paused:
                    break
                last_boss = w.state.last_message_by(ch.id, PLAYER)
                if last_boss is not None and last_boss > started:  # the boss walked in: the huddle breaks up
                    break
                line = asyncio.ensure_future(w.say(ch.id, a, text, waited=max(0.0, w.now() - started) if i == 0 else 0.0))
                w._interruptible[ch.id] = line
                try:
                    ref = await line
                except asyncio.CancelledError:
                    if asyncio.current_task().cancelling():  # we are being stopped ourselves
                        line.cancel()
                        raise
                    break  # the boss spoke while this was being typed: it is never posted
                finally:
                    w._interruptible.pop(ch.id, None)
                w.reactions.posted(ch, ref, w.state.add_message(ch.id, a.id, a.name, a.role, text, True, ts=w.now()), a.id)
                if i == 0:
                    w.state.call_shown(raw)
        return True

    # --- talking to the boss, and to their manager ----------------------------------------------
    def mentioned(self, ch: Channel, text: str) -> list[Agent]:
        """Staff addressed by first name or full name in this channel."""
        low = text.lower()
        return [p for p in self.in_channel(ch) if re.search(_word(first_name(p.name)), low) or p.name.lower() in low]

    def by_id(self, ch: Channel, pid: str | None) -> Agent | None:
        return next((p for p in self.in_channel(ch) if p.id == pid), None)

    async def staff_say(self, p: Agent, ch: Channel, task: str, must: bool, hint: str = "SHORT: one short sentence.", answers: int | None = None) -> str | None:
        w, st = self.w, self.s.settings
        if w.blocked():
            return None
        started = w.now()
        if ch.social:
            task += f"\n{w.topic_rule(ch, 'reply' if must else '')}"
        user = (
            f"Channel: #{ch.label}\n\nRecent messages:\n{w.transcript(ch)}\n\n{task}\nLENGTH: {hint}"
            + (" You must answer; do not reply PASS." if must else " If you have nothing real to add, reply exactly PASS.")
        )
        try:
            raw = await w.complete(st.main_model if must else st.chatter_model, self.staff_system(p, ch.social), user, st.max_tokens,
                                   what="Answers you" if must else "Joins in", who=p.name, place=f"#{ch.label}")
        except Exception:
            log.exception("LLM call failed for %s", p.id)
            return None
        from .world import is_pass

        text = w.clean(raw, p)
        text = w.trim(re.sub(rf"@{re.escape(self.s.player_name)}\b[,:]?\s*", "", text, flags=re.I).strip())
        if not text or is_pass(text) or (not must and w.echoes(ch, text)):
            return None
        ref = await w.say(ch.id, p, text, waited=max(0.0, w.now() - started), quote=w.quote(ch, p, answers))
        w.reactions.posted(ch, ref, w.state.add_message(ch.id, p.id, p.name, p.role, text, True, ts=w.now()), p.id)
        w.state.call_shown(raw)
        return text

    async def answer_boss(self, p: Agent, ch: Channel, boss_text: str, answers: int | None = None) -> bool:
        """The boss addressed a team member directly: they answer, and their manager may step in. `answers`: the id of that message in the history."""
        w = self.w
        m = self.manager_of(p)
        if self.s.settings.human_latency:
            await w.sleep(w.rng.uniform(2, 10))
        hint = w.rng.choices(
            ["TINY: 1-5 words.", "SHORT: one short sentence (under 15 words).", "MEDIUM: up to two short sentences."], weights=[25, 55, 20]
        )[0]
        task = (
            f"{self.s.player_name}, the company founder, just wrote in the channel and is talking to YOU: \"{boss_text}\". "
            f"Answer them directly, as someone who works for {m.name} and doesn't often get the founder's attention. "
            "You only know your own work; if it's beyond you, say so or point to your manager."
        )
        said = await self.staff_say(p, ch, task, True, hint, answers)
        if said and m and not w.absence(m.id) and w.rng.random() < self.s.settings.staff_manager_chance:
            await w.speak(m, ch, "react")
        return said is not None

    def after_manager_spoke(self, a: Agent, ch: Channel, text: str) -> None:
        """A manager named someone on their team: that person may speak up a moment later."""
        if not self.enabled or self.size(a) <= 0 or not self.allowed_in(ch) or self.w.paused:
            return
        low = text.lower()
        hits = [p for p in self.team(a) if ch.id in p.channels and re.search(_word(first_name(p.name)), low) and not (p.staff and w_tag(p, low))]  # an @handle is answered already
        if hits and self.w.rng.random() < self.s.settings.staff_chime_chance:
            self.w.schedule(self._chime(self.w.rng.choice(hits), a, ch, text))

    async def _chime(self, p: Agent, m: Agent, ch: Channel, said: str) -> None:
        w = self.w
        await w.sleep(w.rng.uniform(4, 25) if self.s.settings.human_latency else 0)
        if w.paused or w.absence(m.id) or w.absence(p.id):
            return
        if p.staff:
            async with w.locks[ch.id]:
                await w.speak(p, ch, "react")
            return
        task = f"{m.name}, your manager, just wrote in the channel: \"{said}\". They mentioned you. Respond the way you would to your manager."
        async with w.locks[ch.id]:
            await self.staff_say(p, ch, task, False)

    # --- display -------------------------------------------------------------------------
    def overview(self, m: Agent | None = None) -> str:
        if not self.enabled:
            return "Nobody has a team here."
        out = []
        for mgr in [m] if m else self.managers():
            if self.size(mgr) <= 0:
                out.append(f"**{mgr.name}** ({mgr.role}) has no team.")
                continue
            staff = self.team(mgr)
            out.append(f"**{mgr.name}** ({mgr.role}): team of {self.size(mgr)}, {money(self.size(mgr) * self.pay(mgr) / 12)} a month")
            out += [f"- {p.name}, {p.role}" for p in staff]
            if not staff:
                out.append("- (the team is still being put together)")
            elif self.unnamed(mgr):
                out.append(f"- ...and {self.unnamed(mgr)} others you have not met{' yet' if self.full else ''}")
        return "\n".join(out)
