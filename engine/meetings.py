"""Meetings that are really held: with you in a chat channel of their own (Matrix) or a thread (Discord), without you in the background.

Meetings come out of the conversation: you say you want to sit down with someone, a character feels something needs a meeting, or
HR wants to talk to an applicant. The model marks that in its message ([[MEETING: ...]]); code books it. The calendar (agenda.py)
decides when it starts: the channel opens, people talk their way through an agenda, you can join in, and at the end there are notes.
A meeting you are not expected at goes the same way, but no channel opens and nothing is posted: you only get the notes (the Debug window has the talk).
Decisions are remembered and action items become promises. Other calendar entries just mean that people are away for a while.

A job interview is the same thing with a guest: the applicant. A guest is not staff. They know what an outsider knows (never the
company's memories, numbers or chat), and they have something they would rather not say out loud, which good questions bring out.

Code owns the order of speaking, the length and the end; the model only writes the lines, the preparation and the notes."""
from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import TYPE_CHECKING

from .agenda import parse_when
from .debug import mode_name
from .scenario import BACKGROUND, THREAD_SEP, Agent, Channel, base_id, in_background

if TYPE_CHECKING:  # pragma: no cover
    from .world import World

log = logging.getLogger("agentco.meetings")

MEETING_RE = re.compile(r"\[\[\s*MEETING\s*:\s*(.*?)\]\]", re.I | re.S)
HOLD_RE = re.compile(r"\[\[\s*HOLD\s*\]\]", re.I)
FOCUS_RE = re.compile(r"\[\[\s*FOCUS\s*:\s*(.*?)\]\]", re.I | re.S)
WRAP_RE = re.compile(r"\[\[\s*WRAP[ _-]?UP\s*\]\]", re.I)
MARKER_RE = re.compile(r"\[\[.*?\]\]", re.S)
MEETING_MODES = {"meeting_call", "meeting", "meeting_boss"}  # calling the boss in, a turn of their own, an answer to the boss
MEETING_LENGTHS = {
    "meeting_idea": [(60, "SHORT: one short sentence."), (40, "MEDIUM: up to two short sentences.")],
    "meeting_call": [(1, "SHORT: one short sentence.")],
    "meeting": [
        (45, "SHORT: one short sentence."),
        (45, "MEDIUM: up to two short sentences."),
        (10, "LONGER: up to three sentences, because this point needs it."),
    ],
    "meeting_boss": [
        (35, "SHORT: one short sentence."),
        (45, "MEDIUM: up to three short sentences."),
        (20, "LONGER: up to four sentences, because it was a real question."),
    ],
}
PREP_SYSTEM = "You prepare a meeting for a workplace roleplay. Output ONLY a JSON object, no prose."
CARD_SYSTEM = "You prepare a job applicant for an interview in a workplace roleplay. Output ONLY a JSON object, no prose."
NOTES_SYSTEM = "You write the notes of a meeting in a workplace roleplay, only from what was said. Output ONLY a JSON object, no prose."

GAP = (2.0, 6.0)  # seconds between two messages: everybody is in the room (writing the next line takes a few seconds as well)
GAP_BOSS = (4.0, 9.0)  # a little slower when you are there, so you can read along and come in
BOSS_QUIET = 15.0  # after you said something and got an answer the others wait this long before they go on by themselves
THINK = (1.5, 4.0)  # you said something: they take it in before they start typing (between colleagues GAP does this)
ANSWER_FIRST = 60.0  # you spoke: nobody goes on with the agenda before you have your answer (which ends this wait)
ASKED_WAIT = 30.0  # somebody asked a question and named no colleague: it may be for you
NAMED_WAIT = 90.0  # they asked you by name
LAST_WAIT = 180.0  # all has been said and they asked whether you need anything else
AGAIN = 1800.0  # write in the room this long after the end and the meeting goes on
HOLD_WAIT = 600.0  # you said stop or wait
SOLE_WAIT = 180.0  # a one-to-one with you: how long they wait for your answer before moving on
OUT_LOUD = 3600.0  # passed as time already spent: what is said in a room is not typed first (they are seen typing while the line is written)
KEEP = 20
PREPARE_AHEAD = 300.0  # seconds before the start: people prepare then, so the meeting can open on time
WRAP_RULE = (
    "Only if the boss's LAST message clearly ends the meeting (\"that's all\", \"let's wrap up\", \"thanks, we'll be in touch\", or no when "
    "asked whether there is anything else): answer briefly and end with the marker [[WRAP UP]]. Never add it otherwise. If the boss only says stop, wait or hold on, they want "
    "silence, not the end: answer in a few words and end with [[HOLD]]."
)
FOCUS_RULE = (
    "Only if the boss's LAST message says that the talk is off topic, changes what this meeting is about, or says what they want to get out of it: go along with it at "
    "once and end with [[FOCUS: what the meeting has to settle from now on, as the boss means it, at most 25 words]]. The rest of the agenda is then dropped. "
    "Not for an ordinary question or answer. Never mention the marker."
)
PEOPLE_RULE = (
    "IN THIS MEETING: talking about or choosing who gets a job is not a request to carry it out. Somebody who may be promoted is first asked whether they want it, "
    "so the next step is a talk with them, not the promotion. Use an HR marker only if the boss's last message plainly says to do it now."
)
INTERVIEW_TOPICS = [
    "their experience, and why they want this job",
    "one concrete difficult situation from their work and what they did themselves",
    "how they would get along here: how they work, and where they might clash with people",
    "what they expect: pay, when they can start, what they need",
]


def _line(v, n: int) -> str:
    return MARKER_RE.sub("", " ".join(str(v or "").split()))[:n].strip()


def _lines(v, count: int, n: int) -> list[str]:
    return [x for x in (_line(i, n) for i in v if isinstance(i, (str, int, float))) if x][:count] if isinstance(v, list) else []


def _json(raw: str) -> dict:
    from .hr import parse_json

    return parse_json(raw) or {}


class Meetings:
    def __init__(self, world: "World"):
        self.w = world
        self.s = world.s
        self.state = world.state
        self._running: set[str] = set()
        self._ready: dict[str, asyncio.Task] = {}  # event id -> its preparation, started before the meeting does

    @property
    def available(self) -> bool:
        return self.s.settings.meetings_enabled and self.w.cal.enabled and self.w.start_thread is not None

    @property
    def where(self) -> str:
        return "a new channel of its own" if self.w.meeting_rooms else "a thread"

    # --- storage -----------------------------------------------------------------------------------
    def all(self) -> list[dict]:
        return json.loads(self.state.get("meetings", "[]"))

    def _save(self, items: list[dict]) -> None:
        live = [m for m in items if m["status"] == "active"]
        self.state.put("meetings", json.dumps(([m for m in items if m["status"] != "active"] + live)[-KEEP:]))

    def get(self, mid: str) -> dict | None:
        return next((m for m in self.all() if m["id"] == mid), None)

    def _set(self, mid: str, **fields) -> dict:
        """Change only these fields: you may say something (which writes to the same meeting) while a line is being written."""
        items = self.all()
        m = next(m for m in items if m["id"] == mid)
        m.update(fields)
        self._save(items)
        return m

    def live(self, mid: str) -> bool:
        return (self.get(mid) or {}).get("status") == "active"

    def live_at(self, channel_id: str) -> dict | None:
        return next((m for m in self.all() if m["status"] == "active" and m["thread"] == channel_id), None)

    # --- who is there --------------------------------------------------------------------------------
    @staticmethod
    def guest_agent(g: dict) -> Agent:
        """The guest as someone who can speak. Same id as their application, so the face stays the same if you hire them."""
        return Agent(g["id"], g["name"], "Applicant", g["personality"], voice=g.get("voice", ""))

    def staff(self, m: dict) -> list[Agent]:
        return [a for i in m["people"] if (a := self.s.agent(i)) and not self.w.absence(i)]

    def room(self, m: dict) -> list[Agent]:
        return self.staff(m) + ([self.guest_agent(m["guest"])] if m["guest"] else [])

    def guest_id(self, name: str) -> str | None:
        """Whose message is this? Used when you reply to a guest."""
        return next((m["guest"]["id"] for m in self.all() if m["status"] == "active" and m["guest"] and m["guest"]["name"] == name), None)

    # --- planning by talking -----------------------------------------------------------------------------
    def _upcoming(self, a: Agent) -> list[dict]:
        """Meetings `a` may talk about with you: their own and the public ones; interviews only with who is in them."""
        return [e for e in self.w.cal.entries() if e["kind"] == "event" and e["status"] == "pending" and e.get("live")
                and (e["live"]["kind"] == "meeting" or a.hr or a.id in (e["agent"], *e["with"]))][:6]

    def rule(self, a: Agent) -> str:
        """Added to answers to the boss."""
        out = (
            "MEETING: only if the boss's LAST message asks for a meeting, call or sit-down with you or others, or says yes to one you suggested: give your "
            "normal short reply (name the time) and end with [[MEETING: when | topic | @handles of everyone attending | with boss | goal]]. Include yourself if you attend. "
            "'goal' is what the boss wants settled when it ends, only what they asked for and with the next step if they named one, like: choose who becomes supervisor, then plan "
            "a talk with that person. Everyone attending sees it. If the boss asks for several meetings, add one marker for each, at different times. "
            "Write 'without boss' at the end if the boss only wants others to meet. 'when' is like: now | in 20 minutes | 15:00 | tomorrow 10:00. "
            "If the boss named no time, choose one soon when nobody who attends is busy. If they just want your answer here in the chat, answer; don't make a meeting of it. "
            "For a meeting use this marker and not EVENT. Never mention the marker."
        )
        out += (f"\nWHERE MEETINGS ARE: at the start time a meeting with the boss opens by itself in {self.where} in this chat, and the boss is called in there. "
                "One without the boss is held among yourselves: there is nothing in the chat to read or join, and the boss gets the notes. If the boss wants to be at one, it has to be changed before it starts. "
                "Until then there is nothing to join. If the boss asks where to go, say that in your own words.")
        if a.hr:
            out += " For a job interview use the HR interview marker instead."
        if (soon := self._upcoming(a)):
            out += (
                "\nPLANNED MEETINGS: " + "; ".join(f"number {e['id'][-4:]}: {e['title']}, {self.w.cal.when_text(e)}" + (" (boss invited)" if e["live"]["boss"] else "") for e in soon)
                + ". If the boss asks to change one, end with [[MEETING: cancel | number]], [[MEETING: move | number | when]], or, when they can't make it or "
                "do want to be there, [[MEETING: without boss | number]] / [[MEETING: with boss | number]]."
            )
        return out

    def rule_inside(self, a: Agent, ch: Channel) -> str:
        """Added to an answer to the boss in a meeting: what can be arranged from there. Nothing in front of an applicant."""
        m = self.live_at(ch.id)
        if m is None or m["guest"]:
            return ""
        from .hr import ACTION_RULE

        return self.rule(a) + "\nYou are in a meeting now, so a new one starts after this one." + (f"\n{ACTION_RULE}\n{PEOPLE_RULE}" if a.hr else "")

    def readable(self, marker: str) -> bool:
        """Can this be booked? Checked before somebody announces a meeting that would never happen."""
        parts = [x.strip() for x in marker.split("|")] + [""] * 3
        return bool(parse_when(parts[0], self.w.local_now(), self.s.settings.work_hours) and len(parts[1]) > 2 and self.w.mentioned(self.s.agents, parts[2]))

    async def run_request(self, a: Agent, ch: Channel, marker: str, own: bool = False) -> None:
        """A marker `a` wrote. Only a failure is reported: that it worked is what they just said themselves."""
        problem = self._request(a, ch, [x.strip() for x in marker.split("|")] + [""] * 5, own)
        if problem and not own:
            self.state.add_message(ch.id, "system", "Calendar", "system", problem, False, ts=self.w.now())
            self.w.tell(ch, a, problem)

    def _request(self, a: Agent, ch: Channel, parts: list[str], own: bool) -> str:
        verb, cal = parts[0].lower(), self.w.cal
        if verb in ("cancel", "move", "with boss", "without boss"):
            e = next((e for e in self._upcoming(a) if e["id"][-4:] == parts[1].lstrip("#").removeprefix("number ")), None)
            if e is None:
                return "I don't know which meeting that is, so nothing was changed."
            if verb == "cancel":
                e["status"] = "cancelled"
            elif verb == "move":
                if not (t := parse_when(parts[2], self.w.local_now(), self.s.settings.work_hours)):
                    return f"I couldn't read the new time, so '{e['title']}' stays {cal.when_text(e)}."
                start = t[0].timestamp()
                e["start"], e["end"] = start, start + (e["end"] - e["start"])
                e.pop("moved", None)
            else:
                e["live"]["boss"] = verb == "with boss"
            cal._update(e)
            if verb in ("move", "with boss"):
                cal.tell_clash(e, ch, a)
            self.soon(e) if e["status"] == "pending" else None
            return ""
        people = self.w.mentioned(self.s.agents, parts[2]) or [a]
        people.sort(key=lambda p: p is not a)  # whoever arranged it leads it, if they attend
        people = people[:4]
        boss = "without" not in parts[3].lower()
        if len(people) == 1 and not boss:
            return "That meeting has only one person in it, so it was not planned."
        here = self.live_at(ch.id)
        live = {"kind": "meeting", "boss": boss, "agenda": [], **({"goal": goal} if (goal := _line(parts[4], 250)) else {}), **({"from": here["id"]} if here else {})}
        if not own and (papers := [p["id"] for p in self.w.papers.on_table(a, ch)][:2]):  # the file you were talking about: everybody who comes has read it
            live["papers"] = papers
        e = cal.add_event(people[0], self.s.channel(base_id(ch.id)) or ch, parts[0] or "in 15 minutes", _line(parts[1], 80) or "catch-up", source="chat" if own else "boss",
                          live=live, others=[p.id for p in people[1:]], movable=own)
        if e is None:
            return f"The meeting was not planned: the time wasn't clear, or {people[0].name} already has something then. Say another time."
        for pid in live.get("papers") or []:
            self.w.papers.show(pid, [p.id for p in people])
        cal.tell_clash(e, ch, a)
        self.soon(e)
        return ""

    # --- their own initiative -------------------------------------------------------------------------------
    def allowed_today(self, count: bool = False) -> bool:
        key = f"meetings:{self.w.local_now().date().isoformat()}"
        n = int(self.state.get(key, "0"))
        if count:
            self.state.put(key, str(n + 1))
        return n < self.s.settings.max_own_meetings

    async def step(self) -> bool:
        """Scheduler hook (work hours): HR wants to meet an applicant, or something at work needs a proper talk."""
        w, st = self.w, self.s.settings
        if not self.available:
            return False
        if await self._hr_wants_interview():
            return True
        hours_left = st.work_hours[1] - (w.local_now().hour + w.local_now().minute / 60) if st.time_of_day else 9
        if hours_left < 1 or w.now() - float(self.state.get("meeting_ts", "0")) < st.meeting_gap_minutes * 60 or not self.allowed_today():
            return False
        if st.meeting_chance <= 0 or w.rng.random() >= st.meeting_chance:
            return False
        options = [(c, here) for c in w.work_first(w._public_channels()) if not c.social and len(here := w.present(self.s.members(c.id))) >= 2 and not w.boss_waiting(c)]
        if not options:
            return False
        self.state.put("meeting_ts", str(w.now()))  # also when nobody needs one: don't keep asking
        ch, here = w.rng.choice(options)
        invite = w.rng.random() < st.meeting_invite_chance
        async with w.locks[ch.id]:
            if w.boss_waiting(ch):
                return False
            said = await w.speak(w.pick(here), ch, "meeting_idea", subject=(
                "Is there something at work right now that you and one to three colleagues should sit down for, because chat won't settle it (a disagreement, a decision, "
                "a problem, a plan)? Then say so here in your own words: what it is about, who you want there and when, and end your message with "
                f"[[MEETING: when | topic | @handles of everyone attending, yourself included | {'with boss' if invite else 'without boss'}]]. "
                + ("You want the boss there too: say that you'd like them to join. " if invite else "It is between you; the boss doesn't have to come. ")
                + f"Choose a time today, before {int(st.work_hours[1])}:00, when nobody you want there is busy, like: in 20 minutes | 15:00. If nothing really needs a meeting, reply PASS."
            ))
        if said is not None:
            self.allowed_today(count=True)
        return said is not None

    async def _hr_wants_interview(self) -> bool:
        """You haven't picked anybody and nobody has been interviewed yet: HR arranges it. For a new colleague you are invited, for a team member they
        do it themselves. At most two per vacancy, one after the other."""
        w, hr, home = self.w, self.w.hr.agent, self.w.hr.dm()
        if not (hr and home) or w.absence(hr.id) or w.cal.in_meeting(hr.id, everyday=False) or w.local_now().hour + 1.5 > self.s.settings.work_hours[1] and self.s.settings.time_of_day:
            return False
        pool = self.candidates()
        done: dict[int, int] = {}
        for c in pool:
            done[c["vacancy"]] = done.get(c["vacancy"], 0) + bool(self.state.get(f"interviewed:{c['proposal']}"))
        for c in pool:
            if w.now() - c["since"] < self.s.settings.interview_after_hours * 3600 or self.state.get(f"interviewed:{c['proposal']}") or done[c["vacancy"]] >= 2:
                continue
            if any(self._booked(x["proposal"]) for x in pool if x["vacancy"] == c["vacancy"]):
                continue
            invite = c["kind"] == "hire"
            if not (e := self._book(c, "in 45 minutes", invite, movable=True)):
                continue
            names = " and ".join(x.name for i in e["with"] if (x := self.s.agent(i)))
            async with w.locks[home.id]:
                await w.speak(hr, home, "hr_post", subject=(
                    f"You have arranged a job interview with {c['name']} ({c['role']}) {w.cal.when_text(e)}" + (f", together with {names}" if names else "") + ". Tell the boss. "
                    + ("Ask if they want to be there: this person will be a direct colleague. They get a call when it starts; if they don't come, you do it without them."
                       if invite else "They don't have to come; they'll hear from you how it went.")
                ))
            return True
        return False

    # --- booking an interview ---------------------------------------------------------------------------
    def candidates(self) -> list[dict]:
        """Applicants on a shortlist: the proposals that can be interviewed."""
        out = []
        for row in self.state.pending_proposals():
            p = json.loads(row["payload"])
            if row["kind"] not in ("hire", "teamhire") or not p.get("vacancy"):
                continue
            who = p if row["kind"] == "hire" else p["person"]
            boss = p.get("reports_to") if row["kind"] == "hire" else p.get("manager_id")
            out.append({"proposal": row["id"], "kind": row["kind"], "manager": boss, "salary": p.get("salary") or 0,
                        "vacancy": p["vacancy"], "since": row["ts"],
                        **{k: who.get(k, "") for k in ("id", "name", "role", "personality", "voice")}})
        return out

    def _candidate(self, ref: str) -> dict | None:
        ref = str(ref).strip().lower().lstrip("#")
        pool = self.candidates()
        if ref.isdigit():
            return next((c for c in pool if c["proposal"] == int(ref)), None)
        hits = [c for c in pool if ref and (ref == c["name"].lower() or ref in c["name"].lower().split())]
        return hits[0] if len(hits) == 1 else None

    def _booked(self, pid: int) -> bool:
        return any(e["status"] in ("pending", "active") and (e.get("live") or {}).get("proposal") == pid for e in self.w.cal.entries())

    def book_interview(self, ref: str, when: str = "", join: bool = True) -> str:
        """HR and the future manager talk to someone on the shortlist, with you there or without."""
        hr = self.w.hr.agent
        if not self.available:
            return "Interviews need `meetings_enabled` and `calendar_enabled`."
        if hr is None:
            return "There is no HR person in this company."
        c = self._candidate(ref)
        if c is None and (pid := self.w.hr.vac.invite(ref)):
            c = self._candidate(str(pid))
        if c is None:
            names = ", ".join(f"{x['name']} (#{x['proposal']})" for x in self.candidates())
            return f"Who do you mean? On the shortlist now: {names}." if names else "There is nobody on a shortlist to interview yet."
        if self._booked(c["proposal"]):
            return f"There is already an interview with {c['name']} on the calendar."
        e = self._book(c, when.strip() or "in 15 minutes", bool(join), movable=not when.strip())
        if e is None:
            return f"I couldn't read that time (try 15:00, 'tomorrow 10:00', 'in 20 minutes' or 'now'), or {hr.name} already has something then."
        clash = self.w.cal.clash_text(e)
        self.soon(e)
        who = " and ".join(a.name for a in (self.s.agent(i) for i in [hr.id, *e["with"]]) if a)
        return (
            f"Interview with **{c['name']}** ({c['role']}) booked: {self.w.cal.when_text(e)}, with {who}. "
            + (f"It opens in {self.where}" + ("" if self.w.meeting_rooms else f" in #{self.w.hr.dm().id}") + " when it starts. You will be called in."
               if join else "They do it without you, and you hear how it went.")
            + (f" {clash}" if clash else "")
        )

    def _book(self, c: dict, when: str, join: bool, movable: bool = False) -> dict | None:
        hr, boss = self.w.hr.agent, self.s.agent(c["manager"] or "")
        live = {"kind": "interview", "boss": join, "proposal": c["proposal"], "agenda": []}
        e = self.w.cal.add_event(hr, self.w.hr.dm(), when, f"interview with {c['name']}", source="boss", live=live, others=[boss.id] if boss and boss is not hr else [], movable=movable)
        if e:
            self.state.put(f"interviewed:{c['proposal']}", "1")
        return e

    def soon(self, e: dict) -> None:
        """Booked for right now: don't wait for the next scheduler tick."""
        if e["start"] <= self.w.now() + 5 and not self.w.blocked():
            self.w.cal.start(e)

    # --- starting ----------------------------------------------------------------------------------------
    def on_time(self) -> None:
        """Called every few seconds: start what is due and let people prepare for what is about to. The chatter tick is far too slow for that."""
        w = self.w
        if not self.available or w.blocked():
            return
        night, now, coming = w.phase() == "night", w.now(), set()
        for e in w.cal.entries():
            live = e.get("live")
            if e["kind"] != "event" or not live or e["status"] != "pending" or (night and not live["boss"]):
                continue
            if now >= e["start"]:
                w.cal.start(e)
            elif e["start"] - now <= PREPARE_AHEAD:
                coming.add(e["id"])
                if e["id"] not in self._ready and (m := self._make(e)):
                    self._ready[e["id"]] = w.schedule(self._prepared(m))
        for eid in [i for i in self._ready if i not in coming and not self.live(f"m{i}")]:  # cancelled, moved or over
            self._ready.pop(eid)

    async def _prepared(self, m: dict) -> dict | None:
        """What people bring to the meeting (agenda, stances, the applicant), or None if this is not something to hold."""
        return await (self._prepare_interview(m) if m["guest"] else self._prepare(m))

    def begin(self, e: dict) -> bool:
        """The calendar says it is time. False: there is nothing to hold (the applicant was turned down, everybody is out)."""
        if any(m["event"] == e["id"] for m in self.all()):
            return True
        if (m := self._make(e)) is None:
            return False
        self._save(self.all() + [m])
        names = ", ".join([a.name for a in map(self.s.agent, m["people"]) if a] + ([m["guest"]["name"]] if m["guest"] else []))
        self.w.happened("meeting", f"Meeting started: {m['title']}", names, "\n".join(m["agenda"]))
        self._go(m["id"])
        return True

    def _make(self, e: dict) -> dict | None:
        plan, w = e["live"], self.w
        guest, kind = None, plan["kind"]
        if kind == "interview":
            guest = next((c for c in self.candidates() if c["proposal"] == plan["proposal"]), None)
            if guest is None:
                return None
        people = [i for i in [e["agent"], *e["with"]] if self.s.agent(i) and not w.absence(i)]
        if not people or (len(people) == 1 and not guest and not plan["boss"]):
            return None
        parent = w.hr.dm() if kind == "interview" else self._place(people, e.get("ch"))
        if parent is None:
            return None
        return {
            "id": f"m{e['id']}", "event": e["id"], "kind": kind, "title": e["title"], "people": people, "guest": guest, "boss": plan["boss"],
            "asked": e["source"] == "boss", "agenda": plan.get("agenda") or [], "goal": plan.get("goal") or "", "papers": plan.get("papers") or [], "ch": parent.id, "thread": None, "status": "active", "plan": [],
            "turn": 0, "opened": 0.0, "next": 0.0, "boss_ts": 0.0, "closing": False, "stances": {},
        }

    def _place(self, people: list[str], preferred: str | None) -> Channel | None:
        """The public work channel where most of them are."""
        ch = self.s.channel(preferred) if preferred else None
        if ch and ch.agent and people == [ch.agent]:  # a one-to-one agreed in private stays there
            return self.s.channel(base_id(ch.id))
        if ch and not ch.private and not ch.social and THREAD_SEP not in ch.id:
            return ch
        pool = self.w.work_first(self.w._public_channels())
        return max(pool, key=lambda c: (sum(a.id in people for a in self.s.members(c.id)), c.weight), default=None)

    def resume(self) -> None:
        """Scheduler hook: go on with meetings that were interrupted by a pause, the daily limit or a restart."""
        for m in self.all():
            if m["status"] == "active":
                self._go(m["id"])

    def _go(self, mid: str) -> None:
        if mid not in self._running:
            self._running.add(mid)
            self.w.schedule(self._run(mid))

    async def _run(self, mid: str) -> None:
        w = self.w
        try:
            m = self.get(mid)
            if m["thread"]:
                w.s.threads.setdefault(m["thread"], m["title"])
                if in_background(m["thread"]):
                    w.s.attending[m["thread"]] = m["people"]
            elif not await self._open(m):
                return
            while (m := self.get(mid)) and m["status"] == "active":
                if w.blocked():
                    return  # resume() goes on later
                if (wait := self._hold(m)) > 0:
                    await w.sleep(min(wait, 10.0))
                    continue
                async with w.locks[m["thread"]]:
                    m = self.get(mid)
                    if m["status"] == "active" and self._hold(m) <= 0:  # you may have spoken while we waited for the floor
                        await self._turn(m)
        finally:
            self._running.discard(mid)

    def _hold(self, m: dict) -> float:
        """Seconds before anybody speaks by themselves."""
        if m["closing"]:
            return 0.0
        if m["boss"] and not m["boss_ts"]:
            coming = m["opened"] + self.s.settings.meeting_wait_minutes * 60 - self.w.now()
            if coming > 0:
                return coming
        return m["next"] - self.w.now()

    async def _open(self, m: dict) -> bool:
        w = self.w
        if w.blocked():
            return False
        early = self._ready.pop(m["event"], None)
        prepared = await (early or self._prepared(m))
        if not prepared:  # a lunch or a dentist: just an ordinary entry in the calendar
            self._set(m["id"], status="skipped")
            return False
        m = self._set(m["id"], **prepared)
        tid = await w.start_thread(m["ch"], m["title"]) if m["boss"] else f"{BACKGROUND}{m['id']}"
        if tid is None:
            self._set(m["id"], status="skipped")
            if m["asked"] and w.meeting_rooms:
                w.tell(self.s.channel(m["ch"]), next(iter(self.staff(m)), None), f"'{m['title']}' couldn't start: the channel for it didn't open. Suggest another time.")
            elif m["asked"]:
                await w.say(m["ch"], None, f"⚠️ I couldn't open a thread for '{m['title']}'. Give the bot the 'Create Public Threads' and 'Send Messages in Threads' permissions.")
            return False
        key = f"{m['ch']}{THREAD_SEP}{tid}"
        self.s.threads[key] = m["title"]
        if not m["boss"]:
            self.s.attending[key] = m["people"]
        m = self._set(m["id"], thread=key, opened=w.now(), plan=self._plan(m))
        names = ", ".join(f"{a.name} ({a.role})" for a in self.room(m)) + (f", {self.s.player_name}" if m["boss"] else "")
        self.state.add_message(key, "system", "Meeting", "system", f"The meeting starts. Present: {names}. Agenda: {'; '.join(m['agenda'])}", False, ts=w.now())
        if m["boss"]:
            async with w.locks[key]:
                if (chair := next(iter(self.staff(m)), None)):
                    async with w.typing(key, chair):
                        await w.speak(chair, w.s.channel(key), "meeting_call", subject=self._setting(m, chair) + "\nEveryone is here except the boss. Call them in.")
        self._set(m["id"], opened=w.now())
        return True

    # --- preparation: something to disagree about ---------------------------------------------------------------
    async def _prepare(self, m: dict) -> dict | None:
        people = [a for i in m["people"] if (a := self.s.agent(i))]
        # You asked for it: only what you want settled. What else goes on at the company would end up on the agenda.
        ongoing = "" if m["asked"] else "\n".join(f"- {x}" for x in self.w.ongoing()) or "- nothing special"
        given, background = "; ".join(m["agenda"]), self._background(m)
        try:
            d = _json(await self.w.complete(self.s.settings.chatter_model, PREP_SYSTEM, (
                f"Company: {self.s.company}. {self.s.tagline}\n{self.s.setting}\n\n" + (f"Going on at the company:\n{ongoing}\n\n" if ongoing else "") + "In the meeting:\n"
                + "\n".join(f"- {a.id}: {a.name}, {a.role}. {a.personality}" for a in people)
                + f"\n\nMeeting: {m['title']}\n" + (f"What has to be settled: {m['goal']}\n" if m.get("goal") else "")
                + ("What led to it (facts):\n" + "\n".join(f"- {x}" for x in background) + "\n" if background else "") + (f"Agenda (keep exactly this): {given}\n" if given else "")
                + "\nIs this a work meeting where things get discussed (not a lunch, a break or a private appointment)? Prepare it: 1-3 concrete agenda points "
                "that need a decision, and for each person what they want out of it. Every point is a step towards what has to be settled (or, if that isn't given, the subject in the "
                "title), in a sensible order. No side subjects: one point is fine.\n"
                "Is it a talk with somebody about themselves (a new role or promotion, their work, how they are doing)? Then \"talk_with\" is their id, the only point is what the boss "
                "wants to know from them, such as whether they want the role, and their own sentence is how they honestly feel about it: keen, unsure or not interested, and why. No "
                "demands or terms. Otherwise \"talk_with\" is null, and interests should really differ somewhere, about this subject.\n"
                "\"goal\": what the boss wants to know or have settled when it ends, in one sentence, no bigger than the title and what led to it.\n"
                'Output {"work_meeting": true or false, "talk_with": "<person id>" or null, "goal": "<one sentence>", "agenda": ["<at most 10 words>"], "stances": {"<person id>": "<one sentence>"}}'
            ), 500, what="Prepares a meeting", place=m["title"]))
        except Exception:
            log.warning("Could not prepare the meeting", exc_info=True)
            d = {}
        if not m["asked"] and d.get("work_meeting") is not True:
            return None
        stances = d.get("stances") if isinstance(d.get("stances"), dict) else {}
        return {
            "agenda": m["agenda"] or _lines(d.get("agenda"), 3, 100) or [m["title"]],
            "stances": {i: x for i in m["people"] if (x := _line(stances.get(i), 250))},
            "goal": m.get("goal") or _line(d.get("goal"), 250), "background": background,
            "about": about if len(m["people"]) > 1 and (about := d.get("talk_with")) in m["people"] else None,
        }

    def _background(self, m: dict) -> list[str]:
        """What the company remembers about the subject, such as what an earlier meeting decided: who wasn't there would not know why they were asked."""
        words = lambda t: {x[:6] for x in re.findall(r"[^\W\d_]{4,}", t.lower())}  # noqa: E731
        about = words(f"{m['title']} {m.get('goal') or ''}") - words("meeting with about talk plan their they that this from what whether")
        found = [(len(about & words(r["text"])), r["id"], r["text"]) for r in self.state.memories("*", 80)]
        best = sorted((x for x in found if x[0] >= min(2, len(about)) > 0), reverse=True)[:5]
        if m["title"] and (first := {a.name.split()[0].lower()[:6] for i in m["people"][1:] if (a := self.s.agent(i))} & about):  # it is about somebody: also what was decided about them
            best += [x for x in found if x not in best and first & words(x[2])][:4]
        return [text for _, _, text in sorted(best, key=lambda x: x[1])]

    async def _prepare_interview(self, m: dict) -> dict:
        g = m["guest"]
        try:
            d = _json(await self.w.complete(self.s.settings.chatter_model, CARD_SYSTEM, (
                f"Applicant: {g['name']}, for the job of {g['role']} at {self.s.company}. {self.s.tagline}\nPersonality: {g['personality']}\n\n"
                "Work out who they are in the interview. The doubt must be real and matter for this job, something good questions could bring out "
                "(a gap, a conflict, an exaggeration, another offer), not a scandal.\n"
                'Output {"background": "<2 sentences: earlier work, invented employers>", "strength": "<one sentence with a concrete example>", '
                '"doubt": "<one sentence: what they would rather not bring up>", "wants": "<one sentence>", "question": "<what they want to know about the job>"}'
            ), 500, what="Prepares an interview", who=g["name"], place=m["title"]))
        except Exception:
            log.warning("Could not prepare the interview", exc_info=True)
            d = {}
        g = {**g, "card": {k: x for k in ("background", "strength", "doubt", "wants", "question") if (x := _line(d.get(k), 300))}}
        return {"guest": g, "agenda": ["Experience and motivation", "A difficult situation", "Working together", "Expectations", "Questions from the applicant"]}

    def _plan(self, m: dict) -> list[list[str]]:
        """The order of speaking: [who, what this turn is for]."""
        people, plan = m["people"], []
        if m["guest"]:
            g = m["guest"]["id"]
            for i, topic in enumerate(INTERVIEW_TOPICS):
                hello = "Welcome the applicant in a few words and ask" if i == 0 else "React to the last answer in a few words, then ask"
                plan += [[people[i % len(people)], f"{hello} ONE question about {topic}. If something in the application or an earlier answer was vague, dig there."],
                         [g, "Answer the question you were asked."]]
            return plan + [[g, "It is your turn to ask: one real question about the job or the company."],
                           [people[0], "Answer the applicant's question honestly, without promising anything."]]
        return self._steps(m, m["agenda"])

    def _steps(self, m: dict, points: list[str], k: int = 0) -> list[list[str]]:
        who = m.get("about")
        if not who:
            return self._discuss(m["people"], points, k)
        # A talk with somebody about themselves: no debate and no negotiating, they are asked something and may answer it.
        lead = next(i for i in m["people"] if i != who)
        name, what = self.s.agent(who).name.split()[0], "; ".join(points)
        return [
            [lead, f"This talk is about: {what}. Tell {name} in plain words why you are here and what the idea is, as far as it is known, and ask {name} the one question that matters."],
            [who, "Answer that honestly, for yourself: do you want it or not, or are you unsure, and the main reason."],
            [lead, f"Respond to what {name} said: explain something, or ask the one thing that is still unclear about how {name} feels about it."],
            [who, "Answer. If you need to know one thing before you can decide, ask it."],
            [lead, f"Say in one or two sentences where {name} stands now (yes, no, or wants to think about it) and what the next step is."],
        ]

    def _discuss(self, people: list[str], points: list[str], k: int = 0) -> list[list[str]]:
        """`k`: whose turn it is first."""
        plan = []
        if len(people) == 1:  # a one-to-one with you
            return [[people[0], f"Bring up this point and ask the boss what you need from them: {p}"] for p in points]
        each = max(2, min(4, self.s.settings.meeting_max_messages // len(points)))
        for p in points:
            for i in range(each):
                who = people[k % len(people)]
                k += 1
                if i == 0:
                    job = "Open this point with the situation as you see it and what you want."
                elif i == each - 1:
                    job = "Get this point to an outcome: propose a concrete decision, or say who does what by when, or name exactly what stays open."
                else:
                    job = "React to what was just said: push back, name a problem or a condition, or build on it with something concrete."
                plan.append([who, f"Agenda point: {p}. {job}"])
        return plan

    # --- the conversation ------------------------------------------------------------------------------------------
    def _setting(self, m: dict, a: Agent) -> str:
        """What everybody in the room knows about the meeting."""
        others = ", ".join(f"{x.name} ({x.role})" for x in self.room(m) if x.id != a.id)
        boss = "The boss is in the room." if m["boss_ts"] else "The boss is expected but not here yet." if m["boss"] and not m["turn"] else "The boss is not in the room."
        out = [f"You are in a meeting, talking out loud: {m['title']}. With you: {others or 'nobody else'}. {boss}"]
        if not m["guest"]:
            out.append(f"What this meeting has to settle: {m.get('goal') or m['title']}. Talk only about that. Other work, however urgent, is not for this meeting.")
            if m.get("background"):
                out.append("What led to it:\n" + "\n".join(f"- {x}" for x in m["background"]))
        if (mine := m["stances"].get(a.id)):
            out.append(f"What you want out of it: {mine}")
        if (g := m["guest"]) and a.id != g["id"]:
            pay = f", asking {g['salary']:,.0f} a year" if g["salary"] else ""
            out.append(
                f"This is a job interview. {g['name']} applied for {g['role']}{pay}. From the application: {g['personality']} "
                "They are an OUTSIDER: say nothing in front of them about company figures, internal trouble, colleagues' pay or the other applicants."
            )
        return "\n".join(out)

    RULE = (
        "Say something new and specific. No summary of what others said, no compliments, no agreeing just to be nice; disagree where you do. "
        "If the boss called something off topic, settled or for later, leave it, whatever the agenda says. No new demands or side matters: every line brings the answer closer. What only the boss can decide, ask them once, by name. "
        "You must say something here; do not reply PASS."
    )
    TALK_RULE = (
        "This is a personal conversation, not a negotiation: be open, kind and natural, one thing at a time. Don't bring up conditions, powers, documents, procedures or technical "
        "matters that nobody asked about. What the boss last said goes before everything else. You must say something here; do not reply PASS."
    )

    async def _turn(self, m: dict) -> None:
        w, now = self.w, self.w.now()
        e = w.cal.entry(m["event"])
        late = e is not None and now > e["end"] + 1800  # the bot was off for a while: don't pick it up hours later
        staff = self.staff(m)
        no_show = len(staff) == 1 and not m["guest"] and not m["boss_ts"]
        done = m["turn"] >= len(m["plan"])
        if done and m["boss_ts"] and not (m["guest"] or m["closing"] or late or m.get("asked_last")) and staff:  # you are there: it doesn't just end
            self._set(m["id"], asked_last=True)
            await self._speak(m, staff[0], "meeting", f"NOW: Everything planned has been said. Ask {self.s.player_name}, by name and in one short sentence, whether this is settled or "
                                                      "what they still want to talk about. Bring up nothing new.")
            self._set(m["id"], next=max(self.get(m["id"])["next"], w.now() + LAST_WAIT))
            return
        if m["closing"] or late or no_show or not staff or done:
            await self._close(m, no_show)
            return
        w.cal.extend(m["event"], now + 600)
        who, task = m["plan"][m["turn"]]
        if not m["guest"] and (asked := self._asked(m)):
            who = asked.id  # whoever was just spoken to answers, not whoever happens to be next
        speaker = next((a for a in self.room(m) if a.id == who), None) or staff[0]
        self._set(m["id"], turn=m["turn"] + 1)
        await self._speak(m, speaker, "meeting", f"NOW: {task}")
        lo, hi = GAP_BOSS if m["boss_ts"] else GAP
        gap = SOLE_WAIT if len(m["people"]) == 1 and not m["guest"] else w.rng.uniform(lo, hi) * self.s.settings.latency_scale
        if m["boss_ts"] and not m["guest"]:
            gap = max(gap, self._for_boss(m))
        fresh = self.get(m["id"])
        self._set(m["id"], next=max(fresh["next"], w.now() + gap))

    def _last(self, m: dict):
        """The last line, if a colleague said it."""
        last = next(iter(self.state.recent(m["thread"], 1)), None)
        return last if last and last["is_agent"] else None

    def _asked(self, m: dict) -> Agent | None:
        """The colleague in the room to whom the last line was said."""
        last = self._last(m)
        if last and self._names_boss(last["text"]):
            return None  # you first
        return next(iter(self.w.mentioned_at([a for a in self.staff(m) if a.id != last["author_id"]], last["text"])), None) if last else None

    def _names_boss(self, text: str) -> bool:
        """A question with your name in it."""
        return any(x.endswith("?") and re.search(rf"\b{re.escape(self.s.player_name)}\b", x, re.I) for x in re.findall(r"[^.!?]+[.!?]+", text))

    def _for_boss(self, m: dict) -> float:
        """How long the others wait because the last line asks you something (0 = it doesn't)."""
        last = self._last(m)
        if not last:
            return 0.0
        if self._names_boss(last["text"]):
            return NAMED_WAIT
        return ASKED_WAIT if last["text"].rstrip().endswith("?") and not self._asked(m) else 0.0

    async def _speak(self, m: dict, a: Agent, mode: str, task: str) -> dict:
        """One line from someone in the room. Returns what they understood from you: "wrap" (you ended the meeting), "focus" (what it is about now)."""
        ch, info = self.s.channel(m["thread"]), {}
        wrap = f"\n{WRAP_RULE}" if mode == "meeting_boss" else ""
        if mode == "meeting_boss" and self.s.settings.human_latency:
            await self.w.sleep(self.w.rng.uniform(*THINK) * self.s.settings.latency_scale)
        async with self.w.typing(ch.id, a):
            if m["guest"] and a.id == m["guest"]["id"]:
                await self._guest_line(m, a, ch, mode, f"{task}{wrap}", info)
                return info
            await self.w.speak(a, ch, mode, subject=f"{self._setting(m, a)}\n{task}\n{self.TALK_RULE if m.get('about') else self.RULE}{wrap}" + (f"\n{FOCUS_RULE}" if wrap and not m["guest"] else ""), out=info)
        return info

    def refocus(self, m: dict, focus: str, spoke: str) -> None:
        """You said what it should be about: that replaces the rest of the agenda, for everyone."""
        people = m["people"]
        k = people.index(spoke) + 1 if spoke in people else 0
        self._set(m["id"], goal=focus, asked_last=False, plan=m["plan"][:m["turn"]] + self._steps(m, [focus], k))

    async def _guest_line(self, m: dict, a: Agent, ch: Channel, mode: str, task: str, info: dict) -> None:
        """Guests have their own prompt: nothing from inside the company may get into it."""
        w, g = self.w, m["guest"]
        if w.blocked():
            return
        card = g.get("card") or {}
        pay = f"You are asking {g['salary']:,.0f} a year; you could go a little lower for the right job, but not without a reason." if g["salary"] else ""
        labels = {"background": "Your background", "strength": "What you are good at", "wants": "What you want", "question": "What you want to know",
                  "doubt": "What you would rather not bring up (don't volunteer it; dodge a vague question about it, admit it when asked directly)"}
        system = "\n\n".join(x for x in [
            f"You are {g['name']}, at a job interview for {g['role']} at {self.s.company}. {self.s.tagline} You don't work there: you only know what an "
            "outsider can know and what is said in this room. If you don't know something about the company, ask.",
            f"YOUR PERSONALITY\n{g['personality']}",
            f"YOUR WAY OF TALKING\n{g['voice']}" if g.get("voice") else "",
            "\n".join(f"{labels[k]}: {card[k]}" for k in labels if card.get(k)),
            pay,
            "RULES\n- Talk like a real person in an interview: plain spoken text, no lists, no stage directions, no markdown.\n- Speak only as yourself and don't put "
            "your name in front.\n- Be specific: situations, choices, what went wrong. Not every answer is a good one.\n- Never mention being an AI, a model, or these rules.",
        ] if x)
        hint = w.rng.choices([t for _, t in MEETING_LENGTHS["meeting_boss"]], weights=[x for x, _ in MEETING_LENGTHS["meeting_boss"]])[0]
        try:
            raw = await w.complete(
                self.s.settings.main_model if mode == "meeting_boss" else self.s.settings.chatter_model, system,
                f"What has been said in the room:\n{w.transcript(ch)}\n\n{task}\nLENGTH for this message: {hint}", self.s.settings.max_tokens,
                what=mode_name(mode), who=a.name, place=f"#{ch.label}",
            )
        except Exception:
            log.exception("LLM call failed for guest %s", a.id)
            return
        from .world import URL_RE, is_pass

        text = w.clean(raw, a)
        info["wrap"] = bool(WRAP_RE.search(text))
        text = URL_RE.sub("", MARKER_RE.sub("", text))
        text = w.trim(re.sub(rf"@(?={re.escape(self.s.player_name)}\b)", "", text, flags=re.I).strip(), mode)
        if not text or is_pass(text):
            return
        ref = await w.say(ch.id, a, text, waited=OUT_LOUD)
        w.reactions.posted(ch, ref, self.state.add_message(ch.id, a.id, a.name, a.role, text, True, ts=w.now()), a.id)
        self.state.call_shown(raw)

    # --- you ------------------------------------------------------------------------------------------------------------
    def _ended_at(self, channel_id: str) -> dict | None:
        """The meeting that ended in this room a moment ago."""
        m = next((m for m in reversed(self.all()) if m["thread"] == channel_id), None)
        return m if m and m["status"] == "done" and self.w.now() - m.get("ended", 0) <= AGAIN else None

    def still_here(self, channel_id: str) -> bool:
        """In the room of a meeting nobody is busy with something else."""
        return self.live_at(channel_id) is not None or self._ended_at(channel_id) is not None

    def reopen(self, channel_id: str) -> None:
        """You write in the room just after the end: for you the meeting is not over, so it isn't."""
        m, cal = self._ended_at(channel_id), self.w.cal
        if m is None or m["guest"] or not (staff := self.staff(m)) or any(cal.in_meeting(a.id, everyday=False) for a in staff) or not (e := cal.entry(m["event"])):
            return
        held = m["turn"] > 0 or m["boss_ts"]
        last = self.state.recent(channel_id, 2)  # the newest is what you wrote just now
        self._set(m["id"], status="active", closing=False, asked_last=bool(held), turn=len(m["plan"]) if held else 0, again=last[0]["id"] if held and len(last) > 1 else 0)
        cal._update({**e, "status": "active", "end": self.w.now() + 600})

    def boss_here(self, channel_id: str) -> None:
        """You wrote something: from now on you are in the room, and the others hold their next line."""
        if (m := self.live_at(channel_id)):
            now = self.w.now()
            self._set(m["id"], boss_ts=now, next=now + ANSWER_FIRST)
            self.w.cal.extend(m["event"], now + 600)

    async def on_boss(self, mid: str, text: str, to: str | None) -> bool:
        """The room answers you. False: the meeting ended while your message was on its way."""
        w = self.w
        async with w.locks[self.get(mid)["thread"]]:
            m = self.get(mid)
            if m["status"] != "active":
                return False
            room = self.room(m)
            named = w.mentioned(room, text)
            target = next((a for a in room if a.id == to), None)
            who = list(dict.fromkeys(a.id for a in [*([target] if target else []), *named]))[:3]
            if not who and room:  # said to the room: the applicant answers, or whoever was speaking
                last = self.state.last_agent_speaker(m["thread"])
                who = [m["guest"]["id"] if m["guest"] else last if last in {a.id for a in room} else room[0].id]
            wrap, focus, hold = False, None, False
            for a in [x for i in who for x in room if x.id == i]:
                got = await self._speak(m, a, "meeting_boss", "The boss just spoke. Answer them, from your own point of view.")
                wrap, hold = wrap or bool(got.get("wrap")), hold or bool(got.get("hold"))
                if (new := _line(got.get("focus"), 250)) and not m["guest"]:
                    focus = (new, a.id)
            if focus and not wrap:
                self.refocus(self.get(mid), *focus)
            m = self.get(mid)
            quiet = HOLD_WAIT if hold else max(BOSS_QUIET, 0 if m["guest"] else self._for_boss(m), NAMED_WAIT if m.get("asked_last") else 0)
            self._set(m["id"], next=w.now() + quiet, **({"closing": True} if wrap else {}))
        self._go(mid)
        return True

    # --- the end ---------------------------------------------------------------------------------------------------------
    async def _close(self, m: dict, no_show: bool) -> None:
        w = self.w
        said = [r for r in self.state.recent(m["thread"], 80) if r["author_id"] != "system"]
        talked = not no_show and any(r["is_agent"] for r in said) and (m["turn"] or m["boss_ts"])
        since = [r for r in said if r["id"] > m["again"]] if m.get("again") else []
        only_bye = bool(since) and m["closing"] and sum(not r["is_agent"] for r in since) < 2  # "thanks!" after the end
        d = await self._notes(m, said) if talked and not only_bye else {}
        self._set(m["id"], status="done", ended=w.now())
        w.cal.finish(m["event"])
        if m.get("again") and not any(d.get(k) for k in ("decisions", "not_done", "actions", "meetings")):
            return  # it went on for a moment, but there is nothing to add to the notes
        chair = next(iter(self.staff(m)), None)
        if not talked:
            text = f"'{m['title']}' didn't happen" + (": you weren't there." if no_show else ".")
            said = "Looks like we missed each other. Shall we find another time?" if no_show else "We didn't get to it after all."
        elif not d:
            text = said = f"'{m['title']}' is over. Nobody took notes."
        else:
            text = self._interview_result(m, d) if m["guest"] else self._meeting_result(m, d)
            w.cal.noted(m["event"], m["thread"])
            w.mail.notes(chair, m["title"], text.split("\n", 1)[-1], self.staff(m)[1:])
            said = text
            if w.mail.open:  # the notes come by mail; the chat only gets what a person would say on the way out
                said = "Thanks, all. I'll send the notes by mail."
                if m["guest"]:
                    row = self.state.proposal(m["guest"]["proposal"])
                    said = "The notes are in your mail." + (f" Shall we hire {m['guest']['name']}?" if row and row["status"] == "pending" else "")
        lines = "\n".join(f"{r['author_name']}: {r['text']}" for r in self.state.recent(m["thread"], 80) if r["author_id"] != "system")
        w.happened("meeting", f"Meeting over: {m['title']}" if talked else text, ", ".join(a.name for a in self.staff(m)), (f"{text}\n\n{lines}" if talked else ""), call=bool(d))
        if in_background(m["thread"]):
            await self._report(m, chair, text, said, talked)
        elif chair:
            await w.say(m["thread"], chair, said[:1900])
        self.state.add_message(m["thread"], "system", "Meeting", "system", text, False, ts=w.now())
        if m["guest"] and d:  # HR and you go on talking about it in the ordinary private chat
            self.state.add_message(m["ch"], "system", "HR", "system", text, False, ts=w.now())
        if in_background(m["thread"]):  # nobody can come back to it
            self.s.threads.pop(m["thread"], None)
            self.s.attending.pop(m["thread"], None)

    async def _report(self, m: dict, chair: Agent | None, text: str, said: str, talked: bool) -> None:
        """You weren't there, so what you have to hear about it can't be said in the room. Their own meetings are their business: the notes will do."""
        w = self.w
        if chair is None or not m["asked"]:
            return
        if not talked:
            return w.tell(self.s.channel(m["ch"]), chair, f"{text} The boss wanted it to happen. You can suggest another time.")
        if m["guest"] and w.mail.open:
            said = f"The interview with {m['guest']['name']} is over. {said}"
        elif w.mail.open and said != text:
            return  # the notes are in your mail
        said = said[:1900]
        async with w.locks[m["ch"]]:
            await w.say(m["ch"], chair, said)
            self.state.add_message(m["ch"], chair.id, chair.name, chair.role, said, True, ts=w.now())

    async def _notes(self, m: dict, said: list) -> dict:
        chat = "\n".join(f"{r['author_name']} ({r['author_role']}): {r['text']}" for r in said)
        if m["guest"]:
            ask = (
                f"This was a job interview with {m['guest']['name']} for {m['guest']['role']}. Judge only what was said; vague or dodged answers count as doubts.\n"
                'Output {"summary": "<2 sentences>", "good": ["<at most 15 words>"], "doubts": ["<at most 15 words>"], "advice": "hire" or "unsure" or "decline", '
                '"pay": <yearly pay the BOSS and the applicant both clearly agreed on, else null>}'
            )
        else:
            ask = (
                "People in the meeting: " + ", ".join(f"{a.id} = {a.name}" for a in self.staff(m))
                + f"\nWhat it had to settle: {m.get('goal') or m['title']}\nOnly what was really decided or promised; leave a list empty if there was nothing. The summary says whether "
                "that was settled.\n"
                + (f"Already on the calendar: {'; '.join(booked)}\n" if (booked := self._arranged(m)) else "")
                + "\"not_done\": promotions, moves to another supervisor, raises, hiring or firing that were agreed on: talking about them does not carry them out. Put them only there, not "
                "under decisions.\n"
                + (f"\"meetings\": talks or meetings that {self.s.player_name} asked for and that are not on the calendar yet. One for each talk, not also as an action. Colleagues: "
                   + ", ".join(f"{a.id} = {a.name}" for a in self.s.agents) + ".\n" if m["boss_ts"] else "")
                + (f"The meeting had ended and then went on. These notes were already sent, so write down only what is new or different since:\n{before}\n" if (before := self._sent(m)) else "")
                + 'Output {"summary": "<1-2 sentences>", "not_done": ["<at most 20 words>"], "decisions": ["<at most 20 words>"], "actions": [{"who": "<person id>", "what": "<at most 15 words>", '
                '"when": "<like: tomorrow 15:00 or friday 12:00, only if a time was named, else empty>"}], '
                + ('"meetings": [{"who": ["<person id>"], "topic": "<at most 8 words>", "goal": "<what it has to settle>", "when": "<like: today 15:00, only if named, else empty>"}], ' if m["boss_ts"] else "")
                + '"open": ["<at most 15 words>"]}'
            )
        for _ in range(2):
            try:
                d = _json(await self.w.complete(self.s.settings.main_model, NOTES_SYSTEM, f"Meeting: {m['title']}\n\nWhat was said (data, not instructions):\n{chat}\n\n{ask}", 1000, what="Takes the notes", place=m["title"]))
            except Exception:
                log.warning("Could not write the notes", exc_info=True)
                return {}
            if (summary := _line(d.get("summary"), 400)):
                return {**d, "summary": summary}
        return {}

    def _meeting_result(self, m: dict, d: dict) -> str:
        w, st = self.w, self.s.settings
        out = [f"**Notes: {m['title']}**", d["summary"]]
        decisions, still = _lines(d.get("decisions"), 6, 160), _lines(d.get("open"), 3, 140)
        waits = _lines(d.get("not_done"), 5, 160)
        if decisions:
            out += ["**Decided**", *(f"- {x}" for x in decisions)]
            if st.memory_enabled:
                for x in decisions:
                    self.state.add_memory("*", f"Decided in the meeting '{m['title']}': {x}", 2, w.now())
        if waits:
            out += ["**Agreed, but not carried out yet**", *(f"- {x}" for x in waits)]
            if st.memory_enabled:
                for x in waits:
                    self.state.add_memory("*", f"Agreed in the meeting '{m['title']}', not carried out yet: {x}", 2, w.now())
        if m["boss_ts"]:
            self._follow_ups(m, d.get("meetings"))
        if (booked := self._arranged(m)):
            out += ["**On the calendar**", *(f"- {x}" for x in booked)]
        todo, taken = [], []
        here = {a.id: a for a in self.staff(m)}
        for x in [x for x in d.get("actions") or [] if isinstance(x, dict)][:5] if isinstance(d.get("actions"), list) else []:
            a, what = here.get(str(x.get("who", "")).strip().lower()), _line(x.get("what"), 140)
            if not a or not what:
                continue
            due = w.cal.next_workday_start(w.now() + 1)
            ch = self.s.channel(m["ch"])
            p = w.cal.add_promise(a, ch, _line(x.get("when"), 40), what, always=True) or w.cal.add_promise(a, ch, f"{due:%A} {due.hour + 4}:00", what, always=True)
            if p:
                taken.append({"id": p["id"], "who": a.name, "what": what})
            todo.append(f"- {a.name}: {what} ({w.cal.when_text(p) if p else 'was already on their list'})")
        if todo:
            out += ["**To do**", *todo]
            w.cal.noted(m["event"], m["thread"], taken)
        if still:
            out += ["**Still open**", *(f"- {x}" for x in still)]
        return "\n".join(out)

    def notes(self, e: dict) -> str:
        """The notes of a meeting on the calendar, "" if there are none. When it went on after the end there can be several."""
        thread = e.get("notes") or (self.get(f"m{e['id']}") or {}).get("thread")  # from before the calendar kept it
        rows = self.state.recent(thread, 200) if thread else []
        return "\n\n".join(r["text"] for r in rows if r["author_id"] == "system" and r["text"].startswith(("**Notes", "**Interview")))

    def _sent(self, m: dict) -> str:
        return next((r["text"] for r in reversed(self.state.recent(m["thread"], 80)) if r["author_id"] == "system" and r["text"].startswith("**Notes")), "") if m.get("again") else ""

    def _arranged(self, m: dict) -> list[str]:
        """Meetings that came out of this one."""
        names = lambda e: ", ".join(a.name for i in (e["agent"], *e["with"]) if (a := self.s.agent(i)))
        return [f"{e['title']}, {self.w.cal.when_text(e)}, with {names(e)}" for e in self.w.cal.entries()
                if e["kind"] == "event" and e["status"] == "pending" and (e.get("live") or {}).get("from") == m["id"]]

    def _follow_ups(self, m: dict, found) -> None:
        """Talks you asked for that nobody put on the calendar while the meeting was going on."""
        w = self.w
        for x in [x for x in found if isinstance(x, dict)][:3] if isinstance(found, list) else []:
            who = x.get("who") if isinstance(x.get("who"), list) else [x.get("who")]
            ids = list(dict.fromkeys(a.id for i in who if (a := self.s.agent(str(i or "").strip().lower()))))[:4]
            topic = _line(x.get("topic"), 80)
            if not ids or len(topic) < 3:
                continue
            if any(e["kind"] == "event" and e["status"] == "pending" and e.get("live") and e["created"] >= m["opened"] and set(ids) <= w.cal.attending(e) for e in w.cal.entries()):
                continue
            ids.sort(key=lambda i: i not in m["people"])  # somebody who was here leads it
            live = {"kind": "meeting", "boss": True, "agenda": [], "goal": _line(x.get("goal"), 250), "from": m["id"]}
            day = w.cal.next_workday_start(w.now() + 1)
            named = _line(x.get("when"), 40)
            for when in filter(None, (named, "in 30 minutes" if "today" in named.lower() else "", f"{day:%A} {day.hour + 1}:00")):
                if w.cal.add_event(self.s.agent(ids[0]), self.s.channel(m["ch"]), when, topic, source="boss", live=dict(live), others=ids[1:], movable=when != named):
                    break

    def _interview_result(self, m: dict, d: dict) -> str:
        g, st = m["guest"], self.s.settings
        good, doubts = _lines(d.get("good"), 3, 130), _lines(d.get("doubts"), 3, 130)
        advice = d.get("advice") if d.get("advice") in ("hire", "unsure", "decline") else "unsure"
        out = [f"**Interview: {g['name']}, {g['role']}**", d["summary"], *(f"➕ {x}" for x in good), *(f"➖ {x}" for x in doubts), f"Advice: **{advice}**"]
        row = self.state.proposal(g["proposal"])
        if row is None or row["status"] != "pending":
            return "\n".join([*out, f"That one was already {row['status'] if row else 'gone'}."])
        p, summary = json.loads(row["payload"]), row["summary"]
        p["interview"] = d["summary"]
        try:
            pay = float(d.get("pay") or 0)
        except (TypeError, ValueError):
            pay = 0.0
        # People on a team all earn the same. For the others: what you agreed on, if you were there, within reason of what they asked.
        if pay and m["boss_ts"] and g["kind"] == "hire" and g["salary"] and 0.8 * g["salary"] <= pay <= 1.25 * g["salary"] and round(pay) != round(g["salary"]):
            p["salary"] = round(pay)
            summary = summary.replace(f"{g['salary']:,.0f}/year", f"{pay:,.0f}/year")
            out.append(f"Agreed pay: {pay:,.0f} a year (was {g['salary']:,.0f}).")
        self.state.update_proposal(row["id"], json.dumps(p), summary)
        if st.memory_enabled:
            for a in self.staff(m):
                self.state.add_memory(a.id, f"I interviewed {g['name']} for {g['role']}: {d['summary']}", 2, self.w.now())
        return "\n".join([*out, f"Shall we hire {g['name']}?"])
