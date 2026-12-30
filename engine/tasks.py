"""Work that goes down the line: you tell a supervisor what you want, they divide it among their people, and it gets done without you.

An ORDER is what you asked for (or what a supervisor started by themselves). Its owner splits it into tasks for the people who report to them;
somebody who has people of their own can split their part again. During work hours one cheap model call per supervisor moves their people's
tasks along, says who is stuck, and what the supervisor does about it. What a supervisor can't solve goes up ONE level: to their own
supervisor, and only from the top to you. You also hear it when an order is finished or late.

The model says what happens; code keeps the books: who may get a task, the progress, the dates, and who has to hear about it."""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime
from typing import TYPE_CHECKING

from .projects import _json, _line, _num
from .scenario import PLAYER, Agent, Channel
from .skills import KINDS, guess

if TYPE_CHECKING:  # pragma: no cover
    from .world import World

log = logging.getLogger("agentco.tasks")

TASK_RE = re.compile(r"\[\[\s*TASK\s*:\s*(.*?)\]\]", re.I | re.S)
PLAN_SYSTEM = "You decide for one supervisor in a workplace roleplay how they divide work among their people. Output ONLY a JSON object, no prose."
WORK_SYSTEM = "You keep track of the work one supervisor's people do in a workplace roleplay. Output ONLY a JSON object, no prose."
OPEN = ("new", "active", "stuck", "waiting")  # new: still has to be divided; waiting: for your decision
MAX_PIECES = 6  # tasks one supervisor makes of what they got
MAX_LEVEL = 2  # an order is 0; whoever gets a task on level 2 does it themselves
MAX_ASKS = 2  # times one order comes back to you with a problem; after that they solve it themselves
MAX_DAYS = 30
KEEP = 150  # tasks on file, finished ones included
DAY = 86400


class Tasks:
    OPEN = OPEN

    def __init__(self, world: "World"):
        self.w = world
        self.s = world.s
        self.state = world.state

    @property
    def on(self) -> bool:
        return self.s.settings.tasks_enabled

    # --- on file ----------------------------------------------------------------------------------------
    def all(self) -> list[dict]:
        return json.loads(self.state.get("tasks", "[]"))

    def get(self, tid: str) -> dict | None:
        return next((t for t in self.all() if t["id"] == tid), None)

    def _save(self, *changed: dict) -> None:
        items = {t["id"]: t for t in self.all()} | {t["id"]: t for t in changed}
        rows = list(items.values())
        while len(rows) > KEEP:  # whole orders go, never a part of one that is still running
            old = next((t for t in rows if not t["parent"] and t["status"] not in OPEN), None)
            if old is None:
                break
            gone = {old["id"]}
            while (more := {t["id"] for t in rows if t["parent"] in gone} - gone):
                gone |= more
            rows = [t for t in rows if t["id"] not in gone]
        self.state.put("tasks", json.dumps(rows))

    def kids(self, t: dict) -> list[dict]:
        return [x for x in self.all() if x["parent"] == t["id"]]

    def orders(self) -> list[dict]:
        return [t for t in self.all() if not t["parent"] and t["status"] in OPEN] if self.on else []

    def _level(self, t: dict) -> int:
        n = 0
        while t["parent"] and (up := self.get(t["parent"])):
            t, n = up, n + 1
        return n

    def _order(self, t: dict) -> dict:
        while t["parent"] and (up := self.get(t["parent"])):
            t = up
        return t

    def _new(self, title: str, about: str, owner: str, by: str, due: float | None, parent: str | None = None, status: str = "new", wait: float = 0) -> dict:
        n = int(self.state.get("task_n", "0")) + 1
        self.state.put("task_n", str(n))
        now = self.w.now()
        return {"id": f"t{n}", "title": title, "about": about, "owner": owner, "by": by, "parent": parent, "due": due, "status": status, "progress": 0.0, "last": "", "log": [],
                "problem": "", "rounds": 0, "wishes": [], "asks": 0, "asked": 0.0, "late_told": False, "created": now, "ended": None, "next": now + wait}

    # --- people and dates ---------------------------------------------------------------------------------
    def team(self, a: Agent) -> list[Agent]:
        return [r for r in self.s.reports_of(a.id) if not r.hr]

    def leads(self, a: Agent) -> bool:
        return self.on and bool(self.team(a))

    def name(self, aid: str) -> str:
        return self.s.player_name if aid == PLAYER else (a.name if (a := self.s.agent(aid)) else "someone who left")

    def day(self, ts: float | None) -> str:
        return f"{datetime.fromtimestamp(ts, self.w.tz):%A %d %B}" if ts else "no date yet"

    def _due(self, days: int) -> float:
        """The end of today, or of the n-th work day from now."""
        lo, hi = self.s.settings.work_hours
        t = self.w.local_now()
        end = t.replace(hour=0, minute=0, second=0, microsecond=0).timestamp() + hi * 3600
        if days <= 0 and self.w.phase() == "work" and end - self.w.now() > 3600:
            return end
        ts = self.w.now()
        for i in range(max(1, min(MAX_DAYS, days))):
            ts = self.w.cal.next_workday_start(ts + (DAY if i else 0)).timestamp()
        return ts + (hi - lo) * 3600

    def _when(self, text: str) -> float | None:
        from .agenda import parse_when

        if not text or text.strip().lower() in ("none", "no", "-", "0"):
            return None
        found = parse_when(text, self.w.local_now(), self.s.settings.work_hours, day_only_ok=True)
        ts = (found[1] or found[0]).timestamp() if found else 0
        return ts if self.w.now() + 1800 <= ts <= self.w.now() + 90 * DAY else None

    def _later(self) -> float:
        return self.w.now() + max(0.2, self.s.settings.task_update_hours) * 3600 * self.w.rng.uniform(0.7, 1.3)

    def _note(self, t: dict, text: str, kind_who: str = "", detail: str = "", call: bool = False) -> None:
        t["last"], t["log"] = text, [*t["log"], {"ts": self.w.now(), "text": text}][-15:]
        self.w.happened("task", f"{t['title']}: {text}", kind_who or self.name(t["owner"]), detail, call=call)

    def _remember(self, aid: str, text: str, weight: int = 1) -> None:
        if self.s.settings.memory_enabled and (aid == "*" or self.s.agent(aid)):
            self.state.add_memory(aid, text[:300], weight, self.w.now())

    # --- what people know about it ----------------------------------------------------------------------------
    def _line(self, t: dict) -> str:
        state = {"new": "still has to be divided", "stuck": f"STUCK at {t['progress']:.0f}%: {t['problem']}", "waiting": f"WAITS FOR THE BOSS TO DECIDE: {t['problem']}"}.get(t["status"], f"{t['progress']:.0f}% done")
        late = " (LATE)" if t["due"] and self.w.now() > t["due"] else ""
        return f"{t['title']}: {state}, due {self.day(t['due'])}{late}." + (f" Latest: {t['last']}" if t["last"] and t["status"] == "active" else "")

    def section(self, a: Agent) -> str:
        """For their own prompt, everywhere but in a social channel."""
        if not self.on:
            return ""
        mine = [t for t in self.all() if t["owner"] == a.id and (t["status"] in OPEN or t["ended"] and self.w.now() - t["ended"] < 2 * DAY)]
        out = []
        for t in mine[-8:]:
            if t["status"] not in OPEN:
                out.append(f"- {t['title']}: {'finished' if t['status'] == 'done' else 'stopped'} {self.day(t['ended'])}. {t['last']}")
                continue
            out.append(f"- {self._line(t)}" + (f" ({self.name(t['by'])} asked for it)" if t["by"] != a.id else ""))
            out += [f"  - {self.name(k['owner'])}: {self._line(k) if k['status'] in OPEN else k['title'] + ': ' + ('finished' if k['status'] == 'done' else 'stopped')}" for k in self.kids(t)]
        return "THE WORK YOU ARE RESPONSIBLE FOR (this is exactly where it stands; never claim more progress than this)\n" + "\n".join(out) if out else ""

    def rule(self, a: Agent) -> str:
        """Added to an answer to the boss."""
        if not self.on:
            return ""
        mine = [t for t in self.orders() if self._may(a, t)]
        if not self.leads(a) and not mine:
            return ""
        out = ["WORK FOR YOUR PEOPLE:"]
        if self.leads(a):
            out.append(
                "If the boss's LAST message gives you something to get done that takes your people a few hours or days, and you go along with it, say so in a few words and end with "
                "[[TASK: new | what has to be achieved, complete in itself | when it must be done, like 'friday' or '19 january', or none]]. You then divide it among your people and you come "
                "back by yourself when it is finished or when you need the boss, so make no PROMISE for it and don't say yet who does what. Not for a question, not for something you "
                "can answer now, not for hiring or raises. If it is a big job with a customer or a budget of its own it is a PROJECT; never use both.")
        if mine:
            out.append("If the boss decides something about work that is running (another approach, another date, an answer to a problem): [[TASK: change | id | what the boss decided | new date or none]]. "
                       "To call it off: [[TASK: stop | id]]. Running: " + "; ".join(f"{t['id']} = {t['title']}" + (f" (WAITS for the boss: {t['problem']})" if t["status"] == "waiting" else "") for t in mine) + ".")
        out.append("Without the marker nothing happens, so never say it is arranged without it. Never mention the marker or an id.")
        return "\n".join(out)

    def _may(self, a: Agent, t: dict) -> bool:
        """The owner, whoever is above them, and HR when they had to pass on the question."""
        if a.hr and t["status"] == "waiting":
            return True
        x, seen = self.s.agent(t["owner"]), set()
        while x and x.id not in seen:
            if x.id == a.id:
                return True
            seen.add(x.id)
            x = self.s.agent(x.reports_to)
        return False

    def record(self, a: Agent) -> str:
        """How somebody does, for their supervisor's judgement."""
        mine = [t for t in self.all() if t["owner"] == a.id and t["parent"]]
        done = [t for t in mine if t["status"] == "done"]
        late = sum(bool(t["due"] and t["ended"] > t["due"]) for t in done)
        busy = [t["title"] + (" (stuck)" if t["status"] == "stuck" else "") for t in mine if t["status"] in OPEN]
        return f"{len(done)} finished ({late} late), busy with: {', '.join(busy) or 'nothing'}"

    # --- your words, and a supervisor's own ideas --------------------------------------------------------------------
    def order(self, a: Agent, what: str, due: float | None, by: str) -> str:
        """Returns why not, or ""."""
        what = _line(what, 300)
        if len(what) < 4:
            return "It is not clear what has to be done."
        if not self.leads(a):
            return f"{a.name} has nobody to divide the work among."
        if len(self.orders()) >= self.s.settings.max_tasks:
            return f"There are already {self.s.settings.max_tasks} pieces of work running. Something has to be finished or stopped first."
        if any(t["owner"] == a.id and t["about"].lower() == what.lower() for t in self.orders()):
            return ""  # said twice
        st = self.s.settings
        title = what if len(what) <= 60 else what[:60].rsplit(" ", 1)[0] + "…"  # until it is divided and gets a better one
        t = self._new(title, what, a.id, by, due, wait=self.w.rng.uniform(300, 1200) * (st.latency_scale if st.human_latency else 0))
        self._note(t, f"asked by {self.name(by)}" + (f", for {self.day(due)}" if due else "") if by != a.id else "their own idea", detail=what)
        self._save(t)
        return ""

    def run_requests(self, a: Agent, ch: Channel | None, markers: list[str]) -> None:
        """Markers from an answer to you."""
        boss = self.s.player_name
        for raw in list(dict.fromkeys(markers))[:3]:
            verb, *args = [x.strip() for x in raw.split("|")]
            args += ["", "", ""]
            verb = verb.lower()
            if verb == "new":
                if (err := self.order(a, args[0], self._when(args[1]), PLAYER)):
                    self._speak(a, f"The work the boss asked for ({_line(args[0], 120)}) could not be started. {err}", ch)
                continue
            t = self.get(args[0].lower())
            if t is None or t["status"] not in OPEN or not self._may(a, t):
                continue
            if verb == "stop":
                self._stop(t, f"{boss} called it off")
            elif verb == "change" and len(what := _line(args[1], 250)) > 2:
                if (due := self._when(args[2])):
                    t["due"], t["late_told"] = due, False
                self._go_on(t, boss, what)

    def _stop(self, t: dict, why: str) -> None:
        for k in self.kids(t):
            if k["status"] in OPEN:
                self._stop(k, why)
        t |= {"status": "dropped", "ended": self.w.now(), "problem": ""}
        self._note(t, why)
        self._save(t)
        self.w.works.drop(t["id"])
        self._remember(t["owner"], f"We stopped working on '{t['title']}': {why}.", 2)

    def _go_on(self, t: dict, who: str, what: str) -> None:
        """A decision came from above: whoever was waiting for it can go on."""
        t |= {"status": "new" if t["status"] == "new" else "active", "problem": "", "rounds": 0, "asked": 0.0, "wishes": [*t["wishes"], f"{who}: {what}"][-5:],
              "next": min(t["next"], self.w.now() + self.w.rng.uniform(1200, 3600))}
        self._note(t, f"{who} decided: {what}", kind_who=who)
        self._save(t)
        self._remember(t["owner"], f"{who} decided about '{t['title']}': {what}", 2)
        for k in self.kids(t):
            if k["status"] == "stuck":
                self._go_on(k, who, what)

    # --- the scheduler ----------------------------------------------------------------------------------------------
    async def step(self) -> bool:
        """Work hours, every tick. At most one supervisor at a time; nobody in the chat has to wait for it."""
        w = self.w
        if not self.on or w.blocked():
            return False
        self._tidy()
        for t in sorted((t for t in self.all() if t["status"] in OPEN), key=lambda t: t["next"]):
            if t["next"] > w.now():
                break
            a = self.s.agent(t["owner"])
            if a is None or (t["parent"] and t["status"] != "new" and not self.kids(t)):  # somebody's own task: it moves with their supervisor's round
                t["next"] = w.now() + 365 * DAY
                self._save(t)
                continue
            if w.absence(a.id) and t["status"] == "new" or w.cal.in_meeting(a.id):
                continue
            t["next"] = w.now() + 1800  # saved first: if it fails, try again in a while
            self._save(t)
            if t["status"] == "new" and self.leads(a) and self._level(t) < MAX_LEVEL:
                return await self.divide(t["id"])
            if t["status"] == "new":  # nobody (left) to divide it among
                t["status"] = "active"
                self._note(t, "does it alone")
                self._save(t)
            return await self.advance(t["id"])
        return False

    def _tidy(self) -> None:
        """People who left, questions you didn't answer, orders that run late."""
        w, now = self.w, self.w.now()
        for t in self.all():
            if t["status"] not in OPEN:
                continue
            if self.s.agent(t["owner"]) is None:
                up = self.get(t["parent"]) if t["parent"] else None
                old = t["owner"]
                heir = (self.s.agent(up["owner"]) if up else None) or w.teams.lead(old) or next(
                    (b for k in self.kids(t) if (x := self.s.agent(k["owner"])) and (b := self.s.agent(x.reports_to))), None)
                if heir is None:
                    self._stop(t, "nobody is left to do it")
                    continue
                t |= {"owner": heir.id, "next": min(t["next"], now + 1800)}
                self._note(t, f"{heir.name} took it over, because the person who did it left the company")
                self._save(t)
                self._remember(heir.id, f"I took over '{t['title']}' from someone who left.", 2)
            if t["status"] == "waiting" and now - t["asked"] > self.s.settings.project_decide_hours * 3600:
                self._go_on(t, self.name(t["owner"]), f"no answer came from {self.s.player_name}, so we do it the way that seems best to me")
            elif not t["parent"] and t["by"] == PLAYER and t["due"] and now > t["due"] and not t["late_told"]:
                t["late_told"] = True
                self._note(t, "is not finished in time")
                self._save(t)
                held = [f"{self.name(k['owner'])}: {self._line(k)}" for k in self.kids(t) if k["status"] in OPEN][:3]
                self._tell_boss(t, f"The work '{t['title']}' that the boss asked for should have been finished by now and isn't: {t['progress']:.0f}% is done. Still open: {' '.join(held) or t['last']} "
                                   "It goes on. Say what holds it up.")

    # --- dividing it --------------------------------------------------------------------------------------------------
    def _people(self, a: Agent) -> str:
        w = self.w
        return "\n".join(
            f"- {p.id}: {p.name}, {p.role}. {p.personality} Work so far: {self.record(p)}." + (f" OUT until {self.day(w.absence(p.id)['until'])}." if w.absence(p.id) else "")
            + (" Has people of their own to pass work on to." if self.team(p) else "")
            + (f" Can really make: {w.works.skills.text(p) or 'nothing on the list below'}." if w.works.on else "") for p in self.team(a))

    def plan_prompt(self, t: dict, a: Agent) -> str:
        w = self.w
        up = self.get(t["parent"]) if t["parent"] else None
        return (
            f"Company: {self.s.company}. {self.s.setting}\nIt is {w.local_now():%A %d %B %H:%M}. Company state: {w.stats_line()}\nOngoing situations: {'; '.join(w.ongoing()) or 'none'}\n\n"
            f"SUPERVISOR\n{a.name}, {a.role}. {a.personality}" + (f" Writes: {a.voice}" if a.voice else "") + f"\nRemembers: {'; '.join(w.memory_lines(a.id)) or 'nothing special'}\n\n"
            f"THE WORK, asked by {self.name(t['by'])}\n{t['about']}" + (f"\nPart of: {up['about']}" if up else "") + f"\nHas to be done by: {self.day(t['due']) if t['due'] else 'no date was named'}\n"
            + ("Decided since: " + "; ".join(t["wishes"]) + "\n" if t["wishes"] else "")
            + f"\nTHEIR PEOPLE\n{self._people(a)}\n\n"
            f"How does {a.name} divide this, in character? 1 to 5 concrete tasks, each with a result you can see, for whoever fits best and is not too busy or out; not everyone needs a task. "
            f"{a.name} may keep something ({a.id}) if it really is their own job. Only what follows from the work above: no invented figures, customers or incidents.\n"
            + (self.MAKE_RULE if self._real(t) else "") +
            f'Output {{"title": "<name for the whole, 2-6 words>", "days": <work days for the whole, 0-15>, "tasks": [{{"who": "<id>", "title": "<2-7 words>", "about": "<what has to be delivered, one '
            f'sentence>", "days": <work days, 0 = today>, "say": "<the message {a.name.split()[0]} sends them, in their own voice, one or two sentences>"' + (', "make": ""' if self._real(t) else "") + "}]}"
        )

    # --- real work (engine/works.py) ------------------------------------------------------------------------------------
    MAKE_RULE = ("THE LIST of what some people can really make: " + "; ".join(f"{k} = {what}" for k, (what, _) in KINDS.items()) + ".\n"
                 "If what a task has to deliver can really be made on a computer (a website, poster, presentation, program, research, a longer text), fill \"make\" with the complete job for whoever makes it: "
                 "the kind (" + ", ".join(KINDS) + "), a | and then what it is, for whom, what has to be in it, and every wish and fact the boss gave. Give such a task to somebody who can make that kind, if there is one. It is then really made and the boss gets the file. At most two tasks have one, and only when the work asks for "
                 "something like that; leave it empty for everything else, such as talking to people, checking or arranging.\n")

    def _real(self, t: dict) -> bool:
        """Only what the boss asked for is really made."""
        return self.w.works.on and self._order(t)["by"] == PLAYER

    def _make(self, k: dict, text: str) -> None:
        """Somebody's task is as good as done: now the real thing is made, and the task is finished when that is there."""
        k["progress"] = 99.0
        ch, _ = self.boss_channel(self._order(k))
        p = self.s.agent(k.get("maker") or "") or self.s.agent(k["owner"])
        if p is None or ch is None or self.w.works.full():
            return self._note(k, "everything is ready, but it still has to be made" + (" (today's limit for that is reached)" if self.w.works.full() else ""), detail=text, call=True)
        k["job"] = True
        self._note(k, f"{text} (now it is being made)", call=True)
        self._save(k)
        order = self._order(k)
        beside = [x for x in self.kids(self.get(k["parent"])) if x["id"] != k["id"] and x["status"] == "done"] if k["parent"] else []
        brief = (f"{k['make']}\nIt is part of: {order['about']}" + ("\nDecided since: " + "; ".join(order["wishes"]) if order["wishes"] else "")
                 + ("\nWhat colleagues finished for it: " + " ".join(f"{x['title']}: {x['last']}" for x in beside) if beside else ""))
        self.w.works.start(p, ch, brief, task=k["id"], kind=k["kind"], given=[x["file"] for x in beside if x.get("file")])

    def made(self, tid: str, job: dict | None, text: str) -> None:
        """The workshop is done with a task. No `job`: it didn't work out, and `text` says why."""
        k = self.get(tid)
        if k is None or k["status"] not in OPEN:
            return
        k["job"] = False
        if job:
            k["file"] = [job["place"], job["file"]]
            self._finish(k, _line(f"{job['title']} ({job['name']}) is ready. {text}", 250))
            self._save(k)
        else:
            self._stop(k, text)
        order = self._order(k)
        self._roll_up(k["parent"] or tid)
        if job is None and k["parent"] and order["by"] == PLAYER and self.get(order["id"])["status"] != "dropped":
            self._tell_boss(order, f"One part of '{order['title']}' did not work out: {k['title']}: {text}. There is no file for it. Say so honestly, and that they can ask for it again.")

    def boss_channel(self, t: dict) -> tuple[Channel | None, Agent | None]:
        """Where the boss hears about this work, and from whom."""
        a, hr = self.s.agent(t["owner"]), self.w.hr
        where = hr.dm(a) if a else hr.dm()
        if where and a and where.agent != a.id and self.s.settings.dm_channels and hr.agent:
            return hr.dm(), hr.agent
        return where, a

    async def divide(self, tid: str) -> bool:
        t, w = self.get(tid), self.w
        a = self.s.agent(t["owner"])
        if self._real(t):
            await w.works.skills.learn()
        try:
            d = _json(await w.complete(self.s.settings.main_model, PLAN_SYSTEM, self.plan_prompt(t, a), 1100, what="Divides work among their people", who=a.name))
        except Exception:
            log.warning("%s could not divide %s", a.id, tid, exc_info=True)
            return False
        t = self.get(tid)  # you may have changed or stopped it in the meantime
        if t is None or t["status"] != "new" or self.s.agent(t["owner"]) is not a:
            return False
        who = {p.id: p for p in [a, *self.team(a)]}
        if not t["parent"]:  # a part keeps the name their supervisor gave it
            t["title"] = _line(d.get("title"), 60) or t["title"]
        t["due"] = t["due"] or self._due(round(_num(d.get("days"), 0, 15)))
        pieces, said, lacking = [], [], []
        for x in d.get("tasks") if isinstance(d.get("tasks"), list) else []:
            p = who.get(str(x.get("who", "")).lstrip("@").lower()) if isinstance(x, dict) else None
            title = _line(x.get("title"), 80) if p else ""
            if not title or len(pieces) >= MAX_PIECES:
                continue
            deeper = p is not a and self.leads(p) and self._level(t) + 1 < MAX_LEVEL
            k = self._new(title, _line(x.get("about"), 300) or title, p.id, a.id, min(max(t["due"], w.now() + 3600), self._due(round(_num(x.get("days"), 0, 15)))), t["id"],
                          "new" if deeper else "active", wait=w.rng.uniform(1200, 3600))
            if not deeper and self._real(t) and len(job := _line(x.get("make"), 2000)) > 10 and sum(bool(y.get("make")) for y in pieces) < 2:
                kind, _, rest = job.partition("|")
                kind, job = (kind.strip().lower(), rest.strip()) if kind.strip().lower() in KINDS else (guess(job), job)
                able = w.works.skills
                maker = p if able.level(p, kind) else next(iter(able.who(kind, list(who.values())) or able.who(kind)), None)  # or a colleague who can helps out
                if maker:
                    k |= {"make": job, "kind": kind, "maker": maker.id}
                else:
                    lacking.append(f"{title} ({KINDS[kind][0]})")
            pieces.append(k)
            if p is not a:
                say = _line(x.get("say"), 300) or f"{title}. {k['about']}"
                said.append(f"{a.name} to {p.name}: {say}")
                w.private.keep(a, p, [(a, say)])
                self._remember(p.id, f"{a.name} gave me a task, due {self.day(k['due'])}: {k['about']}", 2)
            k["log"] = [{"ts": w.now(), "text": f"given by {a.name}" if p is not a else "keeps this themselves"}]
        t |= {"status": "active", "next": self._later()}
        listed = "\n".join(f"{self.name(k['owner'])}: {k['title']} (due {self.day(k['due'])})" for k in pieces)
        self._note(t, f"divided it among {', '.join(dict.fromkeys(self.name(k['owner']) for k in pieces))}" if pieces else "does it alone", detail="\n\n".join(x for x in (listed, "\n".join(said)) if x), call=True)
        self._save(t, *pieces)
        if pieces:
            self._remember(a.id, f"I divided '{t['title']}': " + "; ".join(f"{self.name(k['owner'])} does {k['title']}" for k in pieces), 2)
        if lacking:
            self._tell_boss(self._order(t), f"For the work '{self._order(t)['title']}' something has to be made that nobody in the company can make: {'; '.join(lacking)}. The rest goes on, but there will be no file "
                                            "for that part. Say so, and suggest hiring somebody who can.")
        return False  # nothing was said out loud

    # --- getting it done ----------------------------------------------------------------------------------------------------
    def work_prompt(self, t: dict, a: Agent, mine: list[dict]) -> str:
        w = self.w
        rows = []
        for k in mine:
            p = self.s.agent(k["owner"])
            away = w.absence(p.id)
            rows.append(
                f"- {k['id']}: {k['title']}. {k['about']}\n  Done by {p.id} ({p.name}, {p.role}. {p.personality})" + (" OUT today: no progress." if away else "")
                + f" {k['progress']:.0f}% done, due {self.day(k['due'])}" + (" and LATE" if k["due"] and w.now() > k["due"] else "") + ". So far: " + (" / ".join(x["text"] for x in k["log"][-4:]) or "nothing")
                + (f"\n  STUCK: {k['problem']}" if k["status"] == "stuck" else ""))
        stuck = any(k["status"] == "stuck" for k in mine)
        top = not t["parent"]
        above = "the boss" if top else self.name(self.get(t["parent"])["owner"])
        may_go_up = not top or t["asks"] < MAX_ASKS
        return (
            f"Company: {self.s.company}. {self.s.setting}\nIt is {w.local_now():%A %d %B %H:%M}. Ongoing situations: {'; '.join(w.ongoing()) or 'none'}\n\n"
            f"SUPERVISOR: {a.id} ({a.name}, {a.role}. {a.personality})" + (" OUT today: decides nothing." if w.absence(a.id) else "") + f"\nTheir people: {', '.join(f'{p.id} ({p.name}, {p.role})' for p in self.team(a)) or 'nobody'}\n\n"
            f"THE WORK: {t['title']}. {t['about']} Due {self.day(t['due'])}.\n" + ("Decided from above (respect it): " + "; ".join(t["wishes"]) + "\n" if t["wishes"] else "")
            + "\nTASKS\n" + "\n".join(rows) + "\n\n"
            f"A few work hours have passed. For every task that is not stuck: what did this person get done? One specific, ordinary thing that follows from the task and their character. \"progress\": points "
            "added, usually 15 to 45, so that it can be ready around its date; at 100 it is finished and the text says what came out. Mostly work just goes well. Only now and then, about one update in six, "
            "somebody gets stuck on something they can't solve alone (they need a choice, a colleague's help, something that is missing): then fill \"stuck\" with what they need. No invented amounts of money, no disasters.\n"
            + ((f"For every STUCK task: what does {a.name} do about it, in character? \"help\" (solve it, with what they decide), \"give\" (to someone else, \"to\"), \"more_time\" (\"days\"), \"drop\" (not worth it)"
                + (f", or \"up\": put it to {above}, ONLY if {a.name} has no right to decide it or it changes what was asked for; the text is then the question, with the choices" if may_go_up else "")
                + ". \"text\": what they tell the person, one or two sentences.\n") if stuck else "")
            + '"tell": true for at most one update that a person would mention to colleagues in the chat.\n'
            'Output {"updates": [{"id": "t1", "progress": 25, "text": "<one sentence, past tense, without the name>", "stuck": "", "tell": false}], '
            '"decisions": [' + ('{"id": "t2", "do": "help", "to": "", "days": 0, "text": "..."}' if stuck else "") + "]}"
        )

    async def advance(self, tid: str) -> bool:
        w, t = self.w, self.get(tid)
        a = self.s.agent(t["owner"])

        def movable() -> list[dict]:
            kids = self.kids(self.get(tid))
            out = [k for k in kids if k["status"] in OPEN and self.s.agent(k["owner"])] if kids else [self.get(tid)]
            # with people of their own under it, a task moves by their round; it only comes here when they are stuck. What went up is no longer theirs to decide.
            out = [k for k in out if not k.get("job")]  # the real thing is being made: that takes as long as it takes
            return [k for k in out if (k["status"] == "stuck" and t["status"] == "active") or k["status"] == "active" and (k["id"] == tid or not self.kids(k))]
        mine = movable()
        if not any(not w.absence(k["owner"]) or k["status"] == "stuck" and not w.absence(a.id) for k in mine):  # nobody is here to do anything
            t["next"] = self._later()
            self._save(t)
            self._roll_up(tid)
            return False
        try:
            d = _json(await w.complete(self.s.settings.chatter_model, WORK_SYSTEM, self.work_prompt(t, a, mine), 1100, what="Works on tasks", who=", ".join(dict.fromkeys(self.name(k["owner"]) for k in mine))))
        except Exception:
            log.warning("No progress on %s", tid, exc_info=True)
            return False
        t = self.get(tid)
        if t is None or t["status"] not in OPEN:
            return False
        now_ok = {k["id"]: k for k in movable()}
        was_stuck = {k["id"] for k in mine if k["status"] == "stuck"}
        tell = None
        for x in d.get("updates") if isinstance(d.get("updates"), list) else []:
            k = now_ok.get(str(x.get("id"))) if isinstance(x, dict) else None
            text = _line(x.get("text"), 250) if k else ""
            if not text or k["status"] != "active" or k["id"] in was_stuck or w.absence(k["owner"]):
                continue
            now_ok.pop(k["id"])
            k["progress"] = max(0.0, min(100.0, k["progress"] + _num(x.get("progress"), -20, 50)))
            problem = _line(x.get("stuck"), 250)
            if problem and k["progress"] < 100 and k["id"] != tid:
                k |= {"status": "stuck", "problem": problem, "rounds": 0}
                self._note(k, f"stuck: {problem}", detail=text, call=True)
                if (p := self.s.agent(k["owner"])) and p is not a:
                    w.private.keep(p, a, [(p, problem)])
            elif k["progress"] >= 100 and k.get("make") and self._real(k):
                self._make(k, text)
            elif k["progress"] >= 100:
                self._finish(k, text)
            else:
                self._note(k, f"{text} ({k['progress']:.0f}%)", call=True)
            self._save(k)
            if x.get("tell") is True and tell is None:
                tell = (k["owner"], f"{k['title']}: {text}" + (f" But: {problem}" if k["status"] == "stuck" else ""))
        if not w.absence(a.id):
            answers = {str(x.get("id")): x for x in d.get("decisions") if isinstance(x, dict)} if isinstance(d.get("decisions"), list) else {}
            for k in [k for k in now_ok.values() if k["id"] in was_stuck and k["status"] == "stuck"]:
                self._decide(self.get(tid), a, k, answers.get(k["id"]) or {})
        t = self.get(tid)
        if t["status"] in OPEN:
            soon = any(k["status"] == "stuck" for k in self.kids(t)) and t["status"] == "active"
            t["next"] = w.now() + w.rng.uniform(1800, 5400) if soon else self._later()  # somebody waits for their supervisor
            self._save(t)
            self._roll_up(tid)
        else:  # they did it themselves and it is finished: whoever is above them has to hear
            self._roll_up(t["parent"] or tid)
        if tell and w.rng.random() < self.s.settings.task_talk_chance and (p := self.s.agent(tell[0])):
            w.schedule(self._mention(p, tell[1]))
        return False

    def _finish(self, k: dict, text: str) -> None:
        k |= {"status": "done", "progress": 100.0, "problem": "", "ended": self.w.now()}
        self._note(k, f"finished. {text}", call=True)
        k["last"] = text
        self._remember(k["owner"], f"I finished '{k['title']}': {text}", 2)

    def _decide(self, t: dict, a: Agent, k: dict, x: dict) -> None:
        """What a supervisor does about somebody who is stuck."""
        w, do, text = self.w, str(x.get("do", "")).lower(), _line(x.get("text"), 250)
        p = self.s.agent(k["owner"])
        k["rounds"] += 1
        can_up = t["parent"] or t["asks"] < MAX_ASKS
        if (not text or do not in ("help", "give", "more_time", "drop", "up")) and k["rounds"] < 2:
            return self._save(k)  # they haven't got round to it yet
        if (do == "up" or not text) and can_up:
            return self._up(t, a, k, text or k["problem"])
        if do == "drop":
            return self._stop(k, f"{a.name}: {text}")
        if self.kids(k):  # a deputy: the people below them were waiting for this too
            return self._go_on(k, a.name, text or "find a way that works")
        if do == "give" and (to := next((b for b in self.team(a) if b.id == str(x.get("to", "")).lower().lstrip("@") and b is not p and not w.absence(b.id)), None)):
            k["owner"] = to.id
            self._note(k, f"{a.name} gave it to {to.name}: {text}", kind_who=a.name, call=True)
            self._remember(to.id, f"{a.name} gave me '{k['title']}', which {p.name} was stuck on: {k['problem']}", 2)
            w.private.keep(a, to, [(a, text)])
        else:
            if do == "more_time":
                k["due"] = max(k["due"] or 0, self._due(round(_num(x.get("days"), 1, 10))))
            self._note(k, f"{a.name}: {text or 'find a way that works'}" + (f" (now due {self.day(k['due'])})" if do == "more_time" else ""), kind_who=a.name, call=True)
            if p and p is not a and text:
                w.private.keep(a, p, [(a, text)])
        self._remember(p.id if p else "", f"I was stuck on '{k['title']}'. {a.name}: {text}")
        k |= {"status": "active", "problem": "", "rounds": 0}
        self._save(k)

    def _up(self, t: dict, a: Agent, k: dict, text: str) -> None:
        """One level up: to their own supervisor, or from the top to you."""
        self._save(k)
        t["problem"] = text
        if t["parent"]:
            t["status"] = "stuck"
            above = self.get(t["parent"])
            self._note(t, f"asks {self.name(above['owner'])}: {text}", detail=f"{self.name(k['owner'])} is stuck on {k['title']}: {k['problem']}", call=True)
            above["next"] = min(above["next"], self.w.now() + self.w.rng.uniform(1800, 5400))
            self._save(t, above)
            if (b := self.s.agent(above["owner"])) and b is not a:
                self.w.private.keep(a, b, [(a, text)])
            return
        t |= {"status": "waiting", "asked": self.w.now(), "asks": t["asks"] + 1}
        self._note(t, f"asks {self.s.player_name}: {text}", detail=f"{self.name(k['owner'])} is stuck on {k['title']}: {k['problem']}", call=True)
        self._save(t)
        self._tell_boss(t, f"The work '{t['title']}' has run into something only the boss can decide. {self.name(k['owner'])} is stuck: {k['problem']} The question: {text} Ask it clearly, with the choices there are.")

    def _roll_up(self, tid: str) -> None:
        """Somebody's people are further: so are they, and so on up to the order."""
        t = self.get(tid)
        while t and t["status"] in OPEN:
            kids = [k for k in self.kids(t) if k["status"] != "dropped"]
            if kids:
                t["progress"] = sum(k["progress"] for k in kids) / len(kids)
                if any(k["status"] in OPEN for k in kids):
                    return self._save_up(t)
                results = " ".join(k["last"] for k in kids)
                t |= {"status": "done", "progress": 100.0, "problem": "", "ended": self.w.now()}
                self._note(t, "everything is finished", detail="\n".join(f"{self.name(k['owner'])}, {k['title']}: {k['last']}" for k in kids))
                t["last"] = _line(results, 300)
                self._save(t)
                self._remember(t["owner"], f"My people finished '{t['title']}': {results}", 2)
                if not t["parent"]:
                    self._done(t, results)
            elif self.kids(t):  # everything was dropped
                self._stop(t, "none of it is needed any more")
                if not t["parent"] and t["by"] == PLAYER:
                    self._tell_boss(t, f"The work '{t['title']}' that the boss asked for was stopped: {' '.join(k['last'] for k in self.kids(t))}")
            else:
                return
            t = self.get(t["parent"]) if t["parent"] else None
        if t and t["status"] == "done" and not t["parent"] and not self.kids(t) and not t.get("told"):  # done alone
            t["told"] = True
            self._save(t)
            self._done(t, t["last"])

    def _save_up(self, t: dict) -> None:
        self._save(t)
        while t["parent"] and (up := self.get(t["parent"])) and up["status"] in OPEN:
            kids = [k for k in self.kids(up) if k["status"] != "dropped"]
            up["progress"] = sum(k["progress"] for k in kids) / len(kids)
            self._save(up)
            t = up

    def _done(self, t: dict, results: str) -> None:
        if t["by"] == PLAYER:
            alone = not self.kids(t)
            who = self.name(t["owner"]) + ("" if alone else "'s people")
            self._remember("*", f"{who} finished: {t['title']}. {results}", 2)
            late = " It is later than agreed." if t["due"] and self.w.now() > t["due"] else ""
            self._tell_boss(t, f"The work the boss asked for is finished: {t['title']}.{late} What came out: {_line(results, 700)} Sum it up for the boss" + (", you did this yourself." if alone else " and say who did well."))

    # --- saying something ---------------------------------------------------------------------------------------------------------
    def _tell_boss(self, t: dict, facts: str) -> None:
        if (a := self.s.agent(t["owner"])):
            self._speak(a, facts)

    def _speak(self, a: Agent, facts: str, ch: Channel | None = None) -> None:
        w, hr = self.w, self.w.hr
        where = ch or hr.dm(a)
        if ch is None and where and where.agent != a.id and self.s.settings.dm_channels and hr.agent:  # you have no private chat with them: HR passes it on
            return w.tell(hr.dm(), hr.agent, f"{a.name} asked you to pass this on to the boss. {facts}")
        if where:
            w.tell(where, a, facts)

    async def _mention(self, a: Agent, facts: str) -> None:
        w, ch = self.w, self.w.projects._channel(a)
        if ch is None or ch.social or w.absence(a.id) or w.boss_waiting(ch):
            return
        async with w.locks[ch.id]:
            await w.speak(a, ch, "taskwork", subject=facts)

    def task_text(self, subject: str | None) -> str:
        return (f"This just happened in your own work: {subject}\nMention it to your colleagues the way people do: in passing, or because somebody here can use it or help. "
                "Add no facts of your own. Reply PASS if it was already said above.")

    # --- to look at ------------------------------------------------------------------------------------------------------------------
    def view(self) -> list[dict]:
        """For the Debug window: every order with the tasks below it: what waits for you first, then what is running."""
        rows = self.all()

        def one(t: dict) -> dict:
            return {**{k: t[k] for k in ("id", "title", "about", "status", "progress", "due", "last", "problem", "created", "ended", "log", "wishes")}, "owner": self.name(t["owner"]), "by": self.name(t["by"]),
                    "own": t["by"] == t["owner"], "late": bool(t["due"] and (t["ended"] or self.w.now()) > t["due"]), "tasks": [one(k) for k in rows if k["parent"] == t["id"]]}
        top = [one(t) for t in reversed(rows) if not t["parent"]]
        return sorted(top, key=lambda t: 0 if t["status"] == "waiting" else 1 if t["status"] in OPEN else 2)

    def text(self) -> str:
        """For !tasks."""
        if not self.on:
            return "Tasks are switched off (`tasks_enabled`)."
        out = []

        def show(t: dict, depth: int) -> None:
            mark = {"done": "✅", "dropped": "✖️", "stuck": "🔶", "waiting": "❓"}.get(t["status"], "▫️")
            out.append("  " * depth + f"- {mark} " + (f"{self.name(t['owner'])}: " if depth else f"**{self.name(t['owner'])}**: ")
                       + (self._line(t) if t["status"] in OPEN else f"{t['title']}: {'finished' if t['status'] == 'done' else 'stopped'}"))
            for k in self.kids(t):
                show(k, depth + 1)
        for t in self.orders():
            show(t, 0)
        return "\n".join(out) or "No work is running. Tell a supervisor what you want done, and they divide it among their people."
