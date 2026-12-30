"""Everyday work: what fills an ordinary calendar without anybody talking about it.

Two sources. STANDING meetings follow from who reports to whom (a daily stand-up, a weekly team meeting, one-on-ones, the leads together);
code plans them, some weeks ahead. The REST (reviews, supplier calls, visits, desk work, the dentist) fits each person's job: the model thinks
it up, once per person per week, for this week and the next. So this week is full and later weeks are emptier, as in a real company.

It is background, and kept apart from the calendar in agenda.py: nobody acts it out. When meetings are over, one call decides for all of them together what
came of each (OUTCOMES); those who were there remember it, and the next meeting of the same people goes on from it. It GIVES WAY: whoever has
something real at that time (a meeting, a day off) simply isn't at the everyday one. A promise is never late because of it.
People in an everyday meeting are away for a moment; during desk work they are not. The time away per person per day is limited, or the chat would die."""
from __future__ import annotations

import json
import logging
import random
import re
from datetime import date, datetime, time, timedelta
from typing import TYPE_CHECKING

from .scenario import PLAYER, Agent

if TYPE_CHECKING:  # pragma: no cover
    from .world import World

log = logging.getLogger("agentco.everyday")

WEEKS = 4  # weeks with standing meetings, this one included
FILL_WEEKS = 2  # weeks with the rest too, this one included
KEEP_DAYS = 14  # how long past ones can be looked back at
BATCH = 10  # people in one call
RETRY = 3600  # seconds before trying again after a call that failed
STEP = 15  # minutes: everything starts on a quarter
AWAY_MINUTES = 120  # per person per day, in meetings and visits together
LUNCH = (12 * 60, 13 * 60)
ONE_ON_ONES = 4  # per supervisor per week, at most
MAX_WEEK = 9  # of the thought-up ones, those colleagues put you in included
SHOW_DAYS = 2  # how far ahead they have it in mind themselves
RESULT_GAP = 3600  # seconds between two looks at what the meetings came to
RESULT_HOURS = 24  # one that ended while nobody could look (paused, bot off) still gets its outcome this long afterwards
RESULT_BATCH = 12  # meetings in one call
RESULT_SYSTEM = "You decide what came of ordinary meetings in a workplace roleplay. What is already known always stands. Output ONLY a JSON array, no prose."
SYSTEM = "You fill in the ordinary work calendars of a company in a workplace roleplay. Output ONLY a JSON array, no prose."


class Everyday:
    def __init__(self, world: "World"):
        self.w = world
        self.s = world.s
        self.state = world.state
        self._items: list[dict] | None = None  # as stored: it is looked at many times a minute
        self._planned: tuple | None = None  # what the standing meetings were last planned for
        self._busy = False
        self._retry = 0.0
        self._deciding = False
        self._look = 0.0  # when to look for meetings without an outcome again

    @property
    def on(self) -> bool:
        return self.s.settings.everyday_enabled and self.w.cal.enabled

    # --- storage ------------------------------------------------------------------------------------------
    def all(self) -> list[dict]:
        if self._items is None:
            self._items = json.loads(self.state.get("everyday", "[]"))
        return self._items

    def _save(self, items: list[dict]) -> None:
        since = self.w.now() - KEEP_DAYS * 86400
        self._items = sorted((e for e in items if e["end"] > since), key=lambda e: e["start"])
        self.state.put("everyday", json.dumps(self._items))

    def put(self, e: dict) -> None:
        """Somebody changed one because the boss asked: from now on it stays as it is."""
        self._save([{**e, "touched": True} if x["id"] == e["id"] else x for x in self.all()])

    def _new(self, key: str, title: str, people: list[str], start: float, minutes: int, desk: bool = False) -> dict:
        n = int(self.state.get("everyday_id", "0")) + 1
        self.state.put("everyday_id", str(n))
        return {"id": f"d{n:04d}", "kind": "event", "agent": people[0], "with": people[1:], "title": title, "start": start, "end": start + minutes * 60,
                "status": "pending", "source": "everyday", "everyday": True, "key": key, **({"desk": True} if desk else {})}

    # --- looking ------------------------------------------------------------------------------------------
    def _real(self) -> list[dict]:
        return [e for e in self.w.cal.entries() + self.w.leave.blocks() if e["kind"] == "event" and not e.get("free") and e["status"] != "cancelled"]

    def view(self, aid: str | None = None, since: float = 0.0, until: float = float("inf")) -> list[dict]:
        """What is really on, between two times: without those who have something else then, are out or no longer work here."""
        if not self.on:
            return []
        found = [e for e in self.all() if e["status"] != "cancelled" and e["end"] > since and e["start"] < until and (aid is None or aid in (e["agent"], *e["with"]))]
        if not found:
            return []
        now, taken, here, out = self.w.now(), {}, {a.id for a in self.s.agents}, []
        for x in self._real():
            for i in (x["agent"], *x["with"]):
                taken.setdefault(i, []).append((x["start"], x["end"]))
        away = {i: gone["until"] for i in here if (gone := self.w.absence(i))}
        for e in found:
            there = [i for i in (e["agent"], *e["with"]) if i in here
                     and (e.get("touched") or not any(a < e["end"] and e["start"] < b for a, b in taken.get(i, ())))
                     and not (e["end"] > now and e["start"] < away.get(i, 0))]
            if e["agent"] in there and (len(there) > 1 or not e["with"]) and (aid is None or aid in there):
                out.append({**e, "with": there[1:]})
        return out

    def current(self, aid: str) -> dict | None:
        """The everyday meeting this person is in right now. Desk work doesn't count: they are at their keyboard."""
        now = self.w.now()
        return next((e for e in self.view(aid, now, now + 1) if not e.get("desk")), None)

    def lines(self, a: Agent) -> list[str]:
        """Today and the days after, for their own prompt."""
        today = self._ts(self.w.local_now().date(), 0)
        return [f"- {self.w.cal._span(e)}: {e['title']}" + (" (over)" if e["end"] <= self.w.now() else "") for e in self.view(a.id, today, today + SHOW_DAYS * 86400)]

    # --- finding a time -----------------------------------------------------------------------------------
    def _ts(self, day: date, minute: int) -> float:
        return datetime.combine(day, time(minute // 60, minute % 60), tzinfo=self.w.tz).timestamp()

    def _workday(self, day: date) -> bool:
        return day.weekday() < 5 and not self.w.holiday_name(day)

    def _window(self, alone: bool = False) -> tuple[int, int]:
        lo, hi = (round(h * 60) for h in self.s.settings.work_hours)
        if alone and self.w.policy.get().get("hours"):  # with core hours, what you do by yourself can be outside them
            lo, hi = lo - 60, hi + 60
        return -(-max(lo, 0) // STEP) * STEP, min(hi, 1439)

    def _place(self, people: list[str], day: date, want: int, minutes: int, taken: list[dict], desk: bool = False, within: int = 1440) -> float | None:
        """The free time nearest to `want` (minutes after midnight), and at most `within` minutes from it, that suits all these people."""
        who, midnight = set(people), self._ts(day, 0)
        theirs = [e for e in taken if e["start"] < midnight + 86400 and e["end"] > midnight and who & {e["agent"], *e["with"]}]
        if not desk:
            for i in people:
                if sum(e["end"] - e["start"] for e in theirs if e.get("everyday") and not e.get("desk") and i in (e["agent"], *e["with"])) + minutes * 60 > AWAY_MINUTES * 60:
                    return None
        lo, hi = self._window(alone=len(people) == 1)
        for m in sorted(range(lo, hi - minutes + 1, STEP), key=lambda m: (abs(m - want), m)):
            start, end = self._ts(day, m), self._ts(day, m) + minutes * 60
            if start <= self.w.now() or abs(m - want) > within or len(people) > 1 and m < LUNCH[1] and LUNCH[0] < m + minutes:
                continue
            if not any(e["start"] < end and start < e["end"] for e in theirs):
                return start
        return None

    # --- standing meetings ----------------------------------------------------------------------------------
    def _level(self) -> str:
        return self.w.policy.get().get("meetings", "normal")  # fewer | normal | more

    def _standing(self, monday: date) -> list[tuple[str, str, list[str], list[date], int, int]]:
        """(key, title, people, days in order of preference, minute, length) of one week. The same people always get the same day and time."""
        days = [d for i in range(5) if self._workday(d := monday + timedelta(days=i))]
        lo, hi = self._window()
        number, fewer, out = monday.toordinal() // 7, self._level() == "fewer", []
        if not days:
            return []

        def usual(key: str, latest: int = hi) -> tuple[list[date], int]:
            rng = random.Random(f"{self.s.key}:{key}")
            first, minute = monday + timedelta(days=rng.randrange(5)), rng.randrange(lo, max(lo + 1, latest - 30), STEP)
            return sorted(days, key=lambda d: (d - first).days % 7), minute
        top = self.s.reports_of(PLAYER)
        if len(top) > 1:
            out.append((f"leads:{monday}", "Leads meeting", [a.id for a in top], *usual("leads"), 45))
        leads = [(a, team) for a in self.s.agents if (team := self.s.reports_of(a.id))]
        for a, team in leads:
            if len(team) > 1:
                people = [a.id, *(m.id for m in team)]
                out.append((f"team:{a.id}:{monday}", "Weekly team meeting", people, *usual(f"team:{a.id}"), 45))
                minute = usual(f"daily:{a.id}", lo + 90)[1]
                out += [(f"daily:{a.id}:{d}", "Stand-up", people, [d], minute, 15) for d in days if not fewer or d.weekday() in (0, 3)]
        for a, team in leads:
            turns = max(4 if fewer else 2, -(-len(team) // ONE_ON_ONES))  # everybody has one every so many weeks
            out += [(f"one:{a.id}:{m.id}:{monday}", f"One-on-one {a.name} and {m.name}"[:80], [a.id, m.id], *usual(f"one:{a.id}:{m.id}"), 30)
                    for n, m in enumerate(team) if (number + n) % turns == 0]
        return out

    def plan_standing(self) -> None:
        """Bring the coming weeks in line with who works for whom now. What was fine stays where it was, and what is past is never touched."""
        now, today = self.w.now(), self.w.local_now().date()
        monday, items = today - timedelta(days=today.weekday()), self.all()
        wanted = {x[0]: x for i in range(WEEKS) for x in self._standing(monday + timedelta(days=7 * i))}
        lo, hi = self._window()

        def fits(e: dict) -> bool:
            d = datetime.fromtimestamp(e["start"], self.w.tz)
            m = d.hour * 60 + d.minute
            return self._workday(d.date()) and lo <= m and m + (e["end"] - e["start"]) / 60 <= hi
        keep = [e for e in items if e["start"] <= now or e.get("touched") or e["key"].startswith("own:")
                or (x := wanted.get(e["key"])) and set(x[2]) == {e["agent"], *e["with"]} and fits(e)]
        have, real = {e["key"] for e in keep}, self._real()
        for key, title, people, days, minute, length in wanted.values():
            if key in have:
                continue
            for day in days:
                if (start := self._place(people, day, minute, length, keep + real, within=60 if key.startswith("daily:") else 1440)) is not None:  # a stand-up in the afternoon makes no sense
                    keep.append(self._new(key, title, people, start, length))
                    break
        if keep != items:
            self._save(keep)

    # --- the rest: what fits somebody's job -------------------------------------------------------------------
    def _filled(self) -> dict[str, list[str]]:
        return json.loads(self.state.get("everyday_filled", "{}"))

    def _days(self, monday: date) -> list[date]:
        """The work days of that week that can still be filled."""
        now, end = self.w.now(), self._window()[1]
        return [d for i in range(5) if self._workday(d := monday + timedelta(days=i)) and self._ts(d, end) > now + 3 * 3600]

    def each(self, days: int) -> int:
        """Entries per person, for this many work days."""
        n = self.s.settings.everyday_each * {"fewer": 0.6, "more": 1.4}.get(self._level(), 1)
        return max(1, round(n * days / 5)) if n > 0 else 0

    def prompt(self, people: list[Agent], days: list[date]) -> str:
        w, n = self.w, self.each(len(days))
        lo, hi = self._window()
        first, last = self._ts(days[0], 0), self._ts(days[-1], 0) + 86400
        about = []
        for p in people:
            has = [e["title"] for e in w.cal.entries() if e["kind"] == "event" and e["status"] == "pending" and first <= e["start"] < last and p.id in w.cal.attending(e)]
            about.append(f"[{p.id}] {p.name}, {p.role}. {p.personality}" + (f"\n  Already planned: {'; '.join(has)}" if has else ""))
        rules = [r["text"] for r in w.policy.get().get("rules", [])]
        return (
            f"Company: {self.s.company}. {self.s.tagline}\n{self.s.setting}\n"
            f"Days to fill: {', '.join(f'{d} ({d:%A})' for d in days)}. Office hours: {lo // 60}:{lo % 60:02d} to {hi // 60}:{hi % 60:02d}.\n"
            + (f"House rules, which the calendars must respect: {'; '.join(rules)}\n" if rules else "")
            + f"What is going on, only as background: {'; '.join(w.ongoing()) or 'nothing special'}\n\n"
            "EVERYBODY WHO WORKS HERE\n" + "\n".join(f"[{a.id}] {a.name}, {a.role}" for a in self.s.agents)
            + "\n\nFILL IN THE CALENDARS OF\n" + "\n".join(about)
            + f"\n\nWrite about {n} ordinary entries for each of them, spread over these days, that suit their job and nobody else's.\n"
            "- A mix: working sessions and reviews with one to three colleagues whose work touches theirs, calls and visits with outsiders (say what kind: "
            "\"call with a valve supplier\", never a made-up name), and desk work such as writing a report. About half with colleagues. "
            "Now and then, not for everybody, something private such as the dentist.\n"
            "- Routine only. No news, no drama, no decisions, amounts, results or deadlines, and nothing that would settle or change what is going on or what is already planned.\n"
            "- No stand-ups, team meetings, one-on-ones, lunches or meetings with the boss: those are taken care of.\n"
            '- "kind": "meeting", "call", "visit", "private" (they are away for these) or "desk" (alone, at their desk).\n'
            "- An entry several people share is ONE entry, with everybody in \"who\" and whoever called it first. \"what\" is 2 to 7 words, without the names of those who come, specific rather than \"team sync\".\n"
            'Output: [{"who": ["<id>"], "kind": "meeting", "day": "' + str(days[0]) + '", "at": "10:30", "minutes": 45, "what": "..."}]'
        )

    def _read(self, raw: str, owners: set[str], days: list[date], monday: date) -> int:
        """Book what the model proposed. Code decides on the time: the nearest one when everybody is free."""
        got = json.loads(raw[raw.index("["): raw.rindex("]") + 1])
        items, real, ids, most, key = list(self.all()), self._real(), {a.id for a in self.s.agents}, self.each(len(days)) + 1, f"own:{monday}"
        count: dict[str, int] = {}
        for e in items:
            if e["key"] == key:
                for i in (e["agent"], *e["with"]):
                    count[i] = count.get(i, 0) + 1
        added, theirs = 0, {}
        for it in got if isinstance(got, list) else []:
            if not isinstance(it, dict):
                continue
            who, what = it.get("who"), re.sub(r"\s+", " ", str(it.get("what") or "").replace("@", "").replace("[[", "")).strip(" .")[:80]
            who = list(dict.fromkeys(i for i in ([who] if isinstance(who, str) else who if isinstance(who, list) else []) if isinstance(i, str) and i in ids))
            at = re.fullmatch(r"(\d{1,2}):(\d{2})", str(it.get("at") or ""))
            day = next((d for d in days if str(d) == it.get("day")), None)
            if len(what) < 3 or not who or who[0] not in owners or day is None or not at or theirs.get(who[0], 0) >= most:
                continue
            desk = it.get("kind") == "desk"
            who = who[:1] if desk or it.get("kind") == "private" else [i for i in who[:4] if i == who[0] or count.get(i, 0) < MAX_WEEK]
            length = it.get("minutes")
            length = min(120 if desk else 90, max(15, round(length / STEP) * STEP)) if isinstance(length, (int, float)) and 0 < length < 1000 else 45
            order = sorted(days, key=lambda d: (abs((d - day).days), d))[:2]  # that day, or the one next to it
            for d in order:
                if (start := self._place(who, d, int(at[1]) * 60 + int(at[2]), length, items + real, desk)) is not None:
                    items.append(self._new(key, what, who, start, length, desk))
                    theirs[who[0]] = theirs.get(who[0], 0) + 1
                    for i in who:
                        count[i] = count.get(i, 0) + 1
                    added += 1
                    break
        if added:
            self._save(items)
        return added

    async def fill(self, monday: date) -> int:
        """Everybody who has nothing of their own in that week yet. Each group is done once; a call that fails is tried again later."""
        w, total = self.w, 0
        self._busy = True
        try:
            todo = [a for a in self.s.agents if a.id not in self._filled().get(str(monday), [])]
            todo.sort(key=lambda a: (a.id if self.s.reports_of(a.id) else a.reports_to, a.id))  # teams together: they meet each other
            for i in range(0, len(todo), BATCH):
                some, days = todo[i:i + BATCH], self._days(monday)
                if w.blocked() or not days or not self.on:
                    break
                raw = await w.complete(self.s.settings.main_model, SYSTEM, self.prompt(some, days), 5000, what="Everyday work for the calendars", who=", ".join(a.name for a in some))
                added = self._read(raw, {a.id for a in some}, days, monday)
                if not added:
                    raise ValueError("nothing usable in the answer")
                total += added
                filled = {k: v for k, v in self._filled().items() if k >= str(w.local_now().date() - timedelta(days=7))}
                filled[str(monday)] = filled.get(str(monday), []) + [a.id for a in some]
                self.state.put("everyday_filled", json.dumps(filled))
        except Exception:
            self._retry = w.now() + RETRY
            log.warning("Could not fill the week of %s", monday, exc_info=True)
        finally:
            self._busy = False
        if total:
            w.happened("meeting", f"The calendars for the week of {monday.day} {monday:%B} have {total} new everyday entries")
        return total

    # --- what came of them ------------------------------------------------------------------------------------
    def _over(self) -> list[dict]:
        """Meetings, calls and visits that ended and have no outcome yet, oldest first. Desk work has none."""
        now = self.w.now()
        return [e for e in self.all() if e["end"] <= now and now - e["end"] < RESULT_HOURS * 3600 and "result" not in e and not e.get("desk") and e["status"] != "cancelled"]

    def _note(self, found: dict[str, dict]) -> None:
        self._save([{**e, **found.get(e["id"], {})} for e in self.all()])

    @staticmethod
    def _series(e: dict) -> str:
        """The same for every meeting of a row, such as all stand-ups of one team."""
        return "" if e["key"].startswith("own:") else e["key"].rsplit(":", 1)[0]

    def _before(self, e: dict) -> dict | None:
        """The last one of the same row that came to something."""
        return next((x for x in reversed(self.all()) if x["start"] < e["start"] and x.get("result") and self._series(e) and self._series(x) == self._series(e)), None)

    def result_prompt(self, meetings: list[tuple[dict, list[Agent]]]) -> str:
        """Only what everybody in the meeting may know goes in: their own memories can hold things that are nobody else's business."""
        w, about = self.w, []
        for e, people in meetings:
            out = [f"[{e['id']}] {e['title']}, {w.cal._span(e)}. There: {', '.join(f'{a.name} ({a.id}, {a.role})' for a in people)}."]
            ids = {a.id for a in people}
            for p in w.cal.promises():
                ch = self.s.channel(p["ch"])
                if p["agent"] in ids and ch and not ch.private and ids <= {m.id for m in self.s.members(ch.id)}:
                    out.append(f"  Still to do, {self.s.agent(p['agent']).name}: {p['what']}")
            if (last := self._before(e)):
                out.append(f"  Last time: {last['result']}" + (f" To do, {last['action']}" if last.get("action") else ""))
            about.append("\n".join(out))
        history = [r["text"] for r in reversed(self.state.memories("*", 25))]
        return (
            f"Company: {self.s.company}. {self.s.setting}\n\nWHAT EVERYBODY KNOWS\nGoing on now:\n" + ("\n".join(f"- {x}" for x in w.ongoing()) or "- nothing special")
            + "\nCompany history, oldest first:\n" + ("\n".join(f"- {x}" for x in history) or "- nothing")
            + "\n\nTHESE MEETINGS ARE OVER\n" + "\n".join(about)
            + "\n\nNobody acted them out. Decide for each what it was about and what came of it. Rules:\n"
            "- It fits who was there and their work. Either it takes something that is going on a small step further, or it brings up something new and ordinary: a snag, an idea, a request, "
            "something somebody found out. Mix those, and don't let every meeting be about the same thing.\n"
            "- Concrete: what was said, agreed or found, not \"they discussed progress\". Go on from last time if there was one: what was to be done then is done, or it isn't and they say why.\n"
            "- Never contradict what is known, and never say that something still to be done or still going on is finished.\n"
            f"- Small things only. No disasters, no amounts of money, no new dates, no new names, nothing about anybody's pay, health or job, and nothing decided that is up to {self.s.player_name} (the boss).\n"
            "- \"action\": what one of those who were there will do next because of it, or null. About half of the meetings have one.\n"
            "- Something private, such as the dentist: result null.\n"
            'Output one object for every meeting: [{"id": "<id>", "result": "<one or two short sentences, at most 35 words>" or null, "action": {"who": "<person id>", "what": "<at most 12 words, starting with a verb: check the ...>"} or null}]'
        )

    async def decide(self) -> int:
        """One call for everything that ended since the last time. Returns how many came to something."""
        w, n = self.w, 0
        self._deciding, self._look = True, w.now() + RESULT_GAP
        try:
            over = self._over()
            real = {e["id"]: e for e in self.view(since=min(e["start"] for e in over))} if over else {}
            meetings, skip = [], {}
            for raw in over[:RESULT_BATCH]:
                e = real.get(raw["id"])
                people = [a for i in ([e["agent"], *e["with"]] if e else []) if (a := self.s.agent(i)) and not w.absence(i)]
                if len(people) > (1 if raw["with"] else 0):
                    meetings.append((e, people))
                else:
                    skip[raw["id"]] = {"result": ""}  # it didn't take place: they had something else, or were out
            if skip:
                self._note(skip)
            if not meetings:
                return 0
            prompt = self.result_prompt(meetings)
            raw = await w.complete(self.s.settings.main_model, RESULT_SYSTEM, prompt, 200 + 150 * len(meetings), what="Decides what everyday meetings came to")
            got = json.loads(raw[raw.index("["): raw.rindex("]") + 1])
            said = {x["id"]: x for x in got if isinstance(x, dict) and isinstance(x.get("id"), str)}
            numbers, found, lines = set(re.findall(r"\d+", prompt)), {}, []

            def clean(text, most: int) -> str:
                text = re.sub(r"\s+", " ", text.replace("[[", "").replace("@", "")).strip() if isinstance(text, str) else ""
                made_up = {x for x in re.findall(r"\d+", text) if len(x) > 1} - numbers
                return "" if len(text) < 5 or made_up else text[:most]
            for e, people in meetings:
                x = said.get(e["id"], {})
                result, act = clean(x.get("result"), 300), x.get("action") if isinstance(x.get("action"), dict) else {}
                who, what = next((a for a in people if a.id == act.get("who")), None), clean(act.get("what"), 120).rstrip(".")
                action = f"{who.name}: {what}" if result and who and what else ""
                found[e["id"]] = {"result": result, **({"action": action} if action else {})}
                if not result:
                    continue
                n += 1
                lines.append(f"{e['title']} ({', '.join(a.name for a in people)}): {result}" + (f" To do, {action}." if action else ""))
                if self.s.settings.memory_enabled:
                    for a in people:  # the least important kind: the first to be forgotten
                        self.state.add_memory(a.id, f"{e['title']} with {', '.join(b.name for b in people if b is not a) or 'somebody from outside'}: {result}" + (f" To do, {action}." if action else ""), 1, w.now())
            self._note(found)
            if lines:
                w.happened("meeting", f"What {n} everyday meeting{'s' * (n > 1)} came to", detail="\n\n".join(lines), call=True)
        except Exception:
            log.warning("Could not decide what the everyday meetings came to", exc_info=True)
        finally:
            self._deciding = False
        return n

    def step(self) -> None:
        """Every tick: cheap unless there is something to do."""
        if not self.on:
            return
        today = self.w.local_now().date()
        now_for = (today, self._level(), tuple(self.s.settings.work_hours), tuple((a.id, a.reports_to) for a in self.s.agents))
        if now_for != self._planned:
            self._planned = now_for
            self.plan_standing()
        if self.s.settings.everyday_results and not self._deciding and self.w.now() >= self._look and not self.w.blocked() and self._over():
            self._deciding = True  # before it runs: the next tick must not start it again
            self.w.schedule(self.decide())
        if self._busy or self.w.now() < self._retry or self.w.blocked() or not self.each(5):
            return
        filled = self._filled()
        for i in range(FILL_WEEKS):
            monday = today - timedelta(days=today.weekday() - 7 * i)
            if self._days(monday) and any(a.id not in filled.get(str(monday), []) for a in self.s.agents):
                self._busy = True  # before it runs: the next tick must not start it again
                self.w.schedule(self.fill(monday))
                return
