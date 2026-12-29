"""The calendar, in two layers.

VISIBLE entries are meetings, calls, lunches and appointments ("EVENT"). While one is on, the people in it are away: they
drop out of chatter, answer only if addressed (very briefly, from their phone) and colleagues know. `/calendar` shows them.

INVISIBLE entries are promises ("PROMISE"): "I'll get back to you before 4". Nothing shows them to the boss unless they ask for
the hidden view, but the character must then deliver before the deadline. Code decides in advance whether they will keep it
(`promise_keep_chance`; meetings and absences can also get in the way). If they miss it they say so honestly and that
creates a NEW entry for the next work day. After `max_promise_carry` misses they apologise and drop it.
A promise can need a colleague first ("I'll ask Vera"): that colleague is then really asked, out of sight, before it is delivered.
A promise said without a marker is picked up afterwards by World.reflect().

The model only proposes entries through markers in its own messages; code parses the times, bounds everything and does the timing."""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta

from .scenario import PLAYER, Agent, Channel

log = logging.getLogger("agentco.agenda")

CAL_RE = re.compile(r"\[\[\s*(EVENT|PROMISE)\s*:\s*(.*?)\]\]", re.I | re.S)
CAL_MODES = {"reply", "callback", "react", "group", "chatter"}  # moments where someone may commit to a time
LEAD_RE = re.compile(r"^(?:at|by|before|around|on) ")  # "tomorrow at 15:00", "by friday"
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
DAY_RE = re.compile(
    r"(?:(?:later|sometime|some time|early|late) )?(today|tomorrow|(?:next )?(?:" + "|".join(WEEKDAYS) + r"))(?: (morning|afternoon|evening|eod))?")
MAX_ENTRIES = 80
BUSY_DAYS = 4  # how far ahead people can see when their colleagues are busy
MOVE_DAYS = 7  # how far a meeting may be moved to find a time that suits everyone
KEEP_DAYS, KEEP_EVENTS = 90, 600  # past meetings stay, so you can look back at earlier weeks
CAL_RULE = (
    "SCHEDULE (rarely, only when it really applies): if you commit to being busy at a specific time (a meeting, call, lunch, "
    "appointment), end your message with [[EVENT: when | what]]. If you promise to get back to someone with something by a time "
    "(\"I'll send it before 4\", \"you'll have it by end of day\", \"tomorrow\"), end with [[PROMISE: deadline | what you will deliver]]. "
    "If you must first ask a colleague for it, add who: [[PROMISE: deadline | what you will deliver | @handle]]; you then really ask them before you deliver. "
    "'when' is one of: 15:00-16:00 | tomorrow 09:30-10:30 | friday 14:00 | in 20 minutes | eod (= today, no exact time) (use the 24-hour clock, local time). "
    "Name colleagues who attend with their @handle in the second part, and pick a time when none of them is busy (see your schedule, if it lists any). Never write a marker you didn't mean, and never explain them."
)
MEETING_LENGTHS = [
    (60, "TINY: 2-6 words, typed from your phone because you are in a meeting (e.g. \"in a meeting, back after\")."),
    (40, "SHORT: one short sentence, typed quickly during a meeting."),
]
DELIVER_LENGTHS = [
    (35, "SHORT: exactly one short sentence."),
    (45, "MEDIUM: two short sentences."),
    (20, "LONGER: three sentences, because there is real content to hand over."),
]
MISS_LENGTHS = [(55, "SHORT: exactly one short sentence."), (45, "MEDIUM: two short sentences.")]


# --- time parsing (code, never the model) -----------------------------------------------------------------
def _clock(tok: str) -> tuple[int, int] | None:
    if tok.strip().lower() in ("noon", "midday"):
        return 12, 0
    m = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", tok.strip().lower())
    if not m:
        return None
    h, mi, ap = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    if ap:
        if not 1 <= h <= 12:
            return None
        h = h % 12 + (12 if ap == "pm" else 0)
    elif h < 7:  # nobody schedules a 3 o'clock meeting at 03:00
        h += 12
    return (h, mi) if h < 24 and mi < 60 else None


def _minutes(n: str, unit: str) -> float:
    return float(n) * (60 if unit.startswith("h") else 1)


def _day_deadline(t: str, now: datetime, work_hours: tuple[float, float]) -> datetime | None:
    """A deadline without a clock time: 'today', 'later today', 'this afternoon', 'end of tomorrow', 'friday morning'."""
    t = re.sub(r"\b(?:the )?end of (?:the |business )?day\b|\bclose of business\b|\bcob\b", "eod", t)
    t = re.sub(r"\bthis (?=morning|afternoon|evening)", "today ", t.replace("tonight", "today evening"))
    t = re.sub(r"^(?:the )?end of (\w+)$", r"\1 eod", re.sub(r"^eod (today|tomorrow)$", r"\1 eod", t))
    m = DAY_RE.fullmatch("today eod" if t == "eod" else t)
    if not m:
        return None
    day, part = m.groups()
    if day == "today":
        days = 0
    elif day == "tomorrow":
        days = 1
    else:
        days = (WEEKDAYS.index(day.split()[-1]) - now.weekday()) % 7 or (7 if day.startswith("next ") else 0)
    hour = {"morning": 12.0, "afternoon": min(17.0, work_hours[1]), None: work_hours[1] if days == 0 else int(work_hours[0]) + 2}.get(part, work_hours[1])
    due = (now + timedelta(days=days)).replace(hour=int(hour), minute=int((hour - int(hour)) * 60), second=0, microsecond=0)
    if days == 0 and due < now + timedelta(minutes=30):  # said at the very end of the day, or after it
        due = now + timedelta(hours=1)
        if due.date() != now.date() or due.hour >= 21:
            due = (now + timedelta(days=1)).replace(hour=int(work_hours[0]) + 2, minute=0, second=0, microsecond=0)
    return due


def parse_when(text: str, now: datetime, work_hours: tuple[float, float] = (9.0, 18.0), day_only_ok: bool = False):
    """Returns (start, end_or_None) as aware datetimes in now's timezone, or None. Understands '15:00-16:00',
    '3pm', 'tomorrow 09:30-10:30', 'friday 14:00', 'in 20 minutes', 'in 2 hours for 30 minutes', 'eod'."""
    t = LEAD_RE.sub("", re.sub(r"\s+", " ", text.lower().strip().rstrip(".")))
    if not t:
        return None
    if t in ("now", "right now"):
        return now, None
    rel = re.fullmatch(r"in (\d+(?:\.\d+)?) ?(minutes?|mins?|m|hours?|hrs?|h)(?: for (\d+(?:\.\d+)?) ?(minutes?|mins?|m|hours?|hrs?|h))?", t)
    if rel:
        start = now + timedelta(minutes=_minutes(rel.group(1), rel.group(2)))
        return start, (start + timedelta(minutes=_minutes(rel.group(3), rel.group(4))) if rel.group(3) else None)
    if t in ("eod", "end of day", "end of the day", "close of business", "cob"):
        h = int(work_hours[1])
        start = now.replace(hour=h, minute=int((work_hours[1] - h) * 60), second=0, microsecond=0)
        return (start if start > now else start + timedelta(days=1)), None
    if day_only_ok and (due := _day_deadline(t, now, work_hours)):
        return due, None
    day_offset: int | None = None
    weekday: int | None = None
    m = re.match(r"(today|tomorrow|(?:next )?(monday|tuesday|wednesday|thursday|friday|saturday|sunday))(?: (.*))?$", t)
    if m:
        rest = m.group(3) or ""
        if m.group(1) == "today":
            day_offset = 0
        elif m.group(1) == "tomorrow":
            day_offset = 1
        else:
            weekday = WEEKDAYS.index(m.group(2))
    else:
        rest = t
    rest = LEAD_RE.sub("", rest)
    if not rest:
        if not day_only_ok:
            return None
        h = int(work_hours[0]) + 2  # "tomorrow" alone: late morning
        rest = f"{h}:00"
    parts = re.split(r"\s*(?:-|–|—| to | until )\s*", rest, maxsplit=1)
    c1 = _clock(parts[0])
    c2 = _clock(parts[1]) if len(parts) == 2 else None
    if c1 is None or (len(parts) == 2 and c2 is None):
        return None
    base = now
    if weekday is not None:
        base = now + timedelta(days=(weekday - now.weekday()) % 7)
    elif day_offset is not None:
        base = now + timedelta(days=day_offset)
    start = base.replace(hour=c1[0], minute=c1[1], second=0, microsecond=0)
    if weekday is not None and start <= now:
        start += timedelta(days=7)
    elif m is None and start < now - timedelta(minutes=5):  # "at 9" said in the afternoon means tomorrow
        start += timedelta(days=1)
    end = None
    if c2:
        end = start.replace(hour=c2[0], minute=c2[1])
        if end <= start:
            end += timedelta(days=1)
    return start, end


def hhmm(ts: float, tz) -> str:
    return datetime.fromtimestamp(ts, tz).strftime("%H:%M")


class Agenda:
    def __init__(self, world):
        self.w = world
        self.s = world.s
        self.state = world.state
        self._ctx: dict[str, dict] = {}  # agent id -> context for the message they are about to write

    @property
    def enabled(self) -> bool:
        return self.s.settings.calendar_enabled

    # --- storage -----------------------------------------------------------------------------------
    def entries(self) -> list[dict]:
        return json.loads(self.state.get("agenda", "[]"))

    def save(self, entries: list[dict]) -> None:
        live = [e for e in entries if e["status"] in ("pending", "active")]
        done = [e for e in entries if e["status"] not in ("pending", "active")]
        since = self.w.now() - KEEP_DAYS * 86400
        held = [e["id"] for e in done if e["kind"] == "event" and e["status"] == "done" and e["end"] >= since][-KEEP_EVENTS:]
        keep = set(held) | {e["id"] for e in [e for e in done if e["kind"] != "event" or e["status"] != "done"][-30:]}
        self.state.put("agenda", json.dumps([e for e in done if e["id"] in keep] + live[-MAX_ENTRIES:]))

    def _update(self, entry: dict) -> None:
        entries = [entry if e["id"] == entry["id"] else e for e in self.entries()]
        self.save(entries)

    def entry(self, eid: str) -> dict | None:
        return next((e for e in self.entries() if e["id"] == eid), None)

    def extend(self, eid: str, until: float) -> None:
        """A meeting that is still going on lasts at least until then."""
        if (e := self.entry(eid)) and e["end"] < until:
            e["end"] = until
            self._update(e)

    def finish(self, eid: str) -> None:
        if (e := self.entry(eid)):
            e["status"], e["end"] = "done", min(e["end"], self.w.now())
            self._update(e)

    def when_text(self, e: dict) -> str:
        ts = e["start"] if e["kind"] == "event" else e["deadline"]
        return f"{'' if e['kind'] == 'event' else 'by '}{self._day_label(ts)} {hhmm(ts, self.w.tz)}"

    def _new_id(self) -> str:
        return f"c{int(self.w.now())}{self.w.rng.randrange(1000, 9999)}"

    # --- visible layer: meetings ---------------------------------------------------------------------
    def in_meeting(self, aid: str) -> dict | None:
        if not self.enabled:
            return None
        now = self.w.now()
        for e in self.entries():
            if e["kind"] == "event" and e["status"] != "cancelled" and e["start"] <= now < e["end"] and (e["agent"] == aid or aid in e["with"]):
                return e
        return None

    def add_event(self, a: Agent, ch: Channel | None, when: str, what: str, source: str = "chat",
                  live: dict | None = None, others: list[str] | None = None, movable: bool = False) -> dict | None:
        """`live`: the meeting is really held, in a thread (see meetings.py); `others`: who attends, if not named in `what`.
        `movable`: the boss did not choose this time, so when somebody is busy it goes to the next time that suits everyone."""
        w, st = self.w, self.s.settings
        parsed = parse_when(when, w.local_now(), st.work_hours)
        title = re.sub(r"\s+", " ", what).strip()[:80]
        if not parsed or len(title) < 3:
            return None
        start, end = parsed
        s_ts = start.timestamp()
        if s_ts < w.now() - 300 or s_ts > w.now() + 7 * 86400:
            return None
        e_ts = end.timestamp() if end else s_ts + (30 if "in " in when.lower() else 60) * 60
        if not 300 <= e_ts - s_ts <= 4 * 3600:
            e_ts = s_ts + 3600
        others = others if others is not None else [m.id for m in w.mentioned_at([m for m in self.s.agents if m.id != a.id], title)][:3]
        coming = {a.id, *others} | ({PLAYER} if live and live.get("boss") else set())
        for e in self.entries():  # the same meeting said twice is one meeting, also when somebody else says it
            if e["kind"] == "event" and e["status"] != "cancelled" and abs(e["start"] - s_ts) < 600 and e["end"] > w.now():
                there, own = self.attending(e), e["agent"] == a.id
                if own and (coming <= there or there <= coming) or source != "boss" and coming <= there:
                    return None
        entry = {"id": self._new_id(), "kind": "event", "agent": a.id, "title": title, "start": s_ts, "end": e_ts, "with": others,
                 "ch": ch.id if ch else None, "status": "pending", "source": source, "created": w.now()}
        if live:
            entry["live"] = live
        if movable and (busy := self._busy_names(entry)) and (free := self.next_free(entry)):
            entry["moved"] = f"{self.when_text(entry)}, because {busy} already had something then"
            entry["start"], entry["end"] = free, free + e_ts - s_ts
        self.save(self.entries() + [entry])
        return entry

    # --- who is busy when ------------------------------------------------------------------------------
    @staticmethod
    def attending(e: dict) -> set[str]:
        return {e["agent"], *e["with"]} | ({PLAYER} if (e.get("live") or {}).get("boss") else set())

    def clashes(self, e: dict, start: float | None = None) -> list[dict]:
        """Other meetings of the people in this one, at its time or if it began at `start`."""
        start = e["start"] if start is None else start
        end, who = start + e["end"] - e["start"], self.attending(e)
        return [x for x in self.entries() if x["kind"] == "event" and x["status"] in ("pending", "active") and x["id"] != e["id"]
                and x["start"] < end and start < x["end"] and who & self.attending(x)]

    def _busy_names(self, e: dict) -> str:
        ids = set().union(*(self.attending(x) for x in self.clashes(e))) & self.attending(e)
        return " and ".join([a.name for a in self.s.agents if a.id in ids] + (["the boss"] if PLAYER in ids else []))

    def next_free(self, e: dict) -> float | None:
        """The first time after the planned one when everybody in this meeting is free: within work hours, unless it was planned outside them."""
        lo, hi = self.s.settings.work_hours
        length, start = e["end"] - e["start"], e["start"]

        def fits(ts: float) -> bool:
            d = datetime.fromtimestamp(ts, self.w.tz)
            hour = d.hour + d.minute / 60
            return lo <= hour and hour + length / 3600 <= hi and d.weekday() < 5 and not self.w.holiday_name(d.date())
        at_work = fits(start)
        while start <= self.w.now() + MOVE_DAYS * 86400:
            if at_work and not fits(start):
                start = self.next_workday_start(start + 86400).timestamp()
            if not (taken := self.clashes(e, start)):
                return start
            start = -(-max(x["end"] for x in taken) // 900) * 900  # on a quarter of an hour
        return None

    def clash_text(self, e: dict) -> str:
        """What there is to say about the time of a meeting just planned ("" = everybody is free). Never what the other meeting is about."""
        title = e["title"].replace("@", "")
        if e.get("moved"):
            return f"'{title}' could not be {e['moved']}. It is now {self.when_text(e)}."
        busy = self._busy_names(e)
        return f"'{title}' is planned for {self.when_text(e)}, but {busy} already {'have' if ' and ' in busy else 'has'} something then. It stays at that time unless the boss changes it." if busy else ""

    def tell_clash(self, e: dict, ch: Channel, a: Agent) -> None:
        if (text := self.clash_text(e)):
            self.w.tell(ch, a, text)

    def _busy_lines(self, a: Agent) -> list[str]:
        now, times = self.w.now(), {}
        for e in sorted((e for e in self.entries() if e["kind"] == "event"), key=lambda e: e["start"]):
            if e["status"] in ("pending", "active") and e["end"] > now and e["start"] < now + BUSY_DAYS * 86400:
                for i in self.attending(e) - {a.id}:
                    times.setdefault(i, []).append(f"{self._day_label(e['start'])} {hhmm(e['start'], self.w.tz)}-{hhmm(e['end'], self.w.tz)}")
        names = {m.id: m.name for m in self.s.agents} | {PLAYER: f"{self.s.player_name} (the boss)"}
        return [f"- {names[i]}: {', '.join(times[i][:6])}" for i in names if i in times]

    # --- invisible layer: promises ----------------------------------------------------------------------
    def promises(self, aid: str | None = None) -> list[dict]:
        return [e for e in self.entries() if e["kind"] == "promise" and e["status"] == "pending" and (aid is None or e["agent"] == aid)]

    def add_promise(self, a: Agent, ch: Channel, when: str, what: str, ask: Agent | None = None) -> dict | None:
        """`ask`: the colleague they have to ask before they can deliver."""
        w, st = self.w, self.s.settings
        parsed = parse_when(when, w.local_now(), st.work_hours, day_only_ok=True)
        what = re.sub(r"\s+", " ", what).strip()[:140]
        if not parsed or len(what) < 3:
            return None
        deadline = (parsed[1] or parsed[0]).timestamp()
        now = w.now()
        if not now + 300 <= deadline <= now + 4 * 86400:
            return None
        mine = self.promises(a.id)
        if len(mine) >= st.max_pending_promises or any(p["ch"] == ch.id and (p["what"].lower() in what.lower() or what.lower() in p["what"].lower()) for p in mine):
            return None
        entry = self._promise_entry(a, ch.id, what, deadline, now, 0, st.promise_keep_chance, ask=ask.id if ask else None)
        self.save(self.entries() + [entry])
        if st.memory_enabled:
            self.state.add_memory(a.id, f"I promised to get back by {hhmm(deadline, w.tz)}: {what}", 2, now)
        return entry

    def _promise_entry(self, a: Agent, ch_id: str, what: str, deadline: float, now: float, carried: int, keep_chance: float,
                       deliver_at: float | None = None, ask: str | None = None) -> dict:
        w = self.w
        if deliver_at is None:  # they deliver somewhere in the window before the deadline, not exactly on it
            deliver_at = now + (deadline - now) * w.rng.uniform(0.35, 0.9)
        return {"id": self._new_id(), "kind": "promise", "agent": a.id, "what": what, "ch": ch_id, "deadline": deadline,
                "deliver_at": deliver_at, "keeps": w.rng.random() < keep_chance, "carried": carried, "tries": 0,
                "status": "pending", "created": now, "ask": ask}

    def catch_rule(self, ch: Channel, rows: list) -> tuple[str, float]:
        """For World.reflect(): how to report promises that were said without a marker, and since when to look.
        Empty if everybody who spoke since then already has a promise from it on their list."""
        since = max((r["ts"] for r in rows if r["author_id"] == PLAYER), default=0.0)
        if not self.enabled or not self._catchable(ch, rows, since):
            return "", since
        have = [f"{p['agent']}: {p['what']}" for p in self.promises() if p["ch"] == ch.id]
        return (
            f"Did a character, AFTER the last message of {self.s.player_name}, clearly promise {self.s.player_name} to come back later with something "
            "(an answer, a number, a file)? Then add an object "
            '{"promise": "<what they will deliver, at most 20 words>", "who": "<character id>", "when": "<the time they named: 15:00 | today | tomorrow | '
            'friday 14:00 | in 20 minutes; today if they named none>", "ask": "<id of the colleague they said they would ask for it first, or null>"}. '
            "Not for vague intentions, for something already delivered, or for what is on their list already"
            + (f" ({'; '.join(have)})" if have else "") + ". The colleague's id is one of: " + ", ".join(f"{m.id} ({m.name})" for m in self.s.agents) + "."
        ), since

    def _catchable(self, ch: Channel, rows: list, since: float) -> set[str]:
        made = {p["agent"] for p in self.entries() if p["kind"] == "promise" and p["ch"] == ch.id and p["created"] >= since}
        return {r["author_id"] for r in rows if r["ts"] >= since and self.s.agent(r["author_id"]) and not self.w.absence(r["author_id"])} - made

    def catch(self, ch: Channel, rows: list, since: float, item: dict) -> dict | None:
        """A promise that reflect() found in what was said."""
        who, what, when = item.get("who"), str(item.get("promise") or ""), str(item.get("when") or "today")
        a = self.s.agent(who) if isinstance(who, str) else None
        if not self.enabled or a is None or a.id not in self._catchable(ch, rows, since):
            return None
        ask = self.s.agent(item["ask"]) if isinstance(item.get("ask"), str) else None
        ask = ask if ask and ask.id != a.id else None
        if ask and any(p["ch"] == ch.id and p.get("ask") == ask.id for p in self.promises(a.id)):
            return None  # the same errand, said again in other words
        if parse_when(when, self.w.local_now(), self.s.settings.work_hours, day_only_ok=True) is None and not re.search(r"week|month|year", when, re.I):
            when = "today"
        p = self.add_promise(a, ch, when, what, ask)
        log.info("Promise without a marker from %s (%s): %s", a.id, when, "stored" if p else "not stored")
        return p

    def next_workday_start(self, after: float) -> datetime:
        """Start of the first work day, on or after the day of `after`, that has not begun yet (skips weekends and holidays)."""
        lo = self.s.settings.work_hours[0]
        d = datetime.fromtimestamp(after, self.w.tz).replace(hour=int(lo), minute=int((lo - int(lo)) * 60), second=0, microsecond=0)
        if d.timestamp() <= self.w.now():
            d += timedelta(days=1)
        while d.weekday() >= 5 or self.w.holiday_name(d.date()):
            d += timedelta(days=1)
        return d

    # --- the scheduler ---------------------------------------------------------------------------------
    async def step(self) -> bool:
        """Every tick. Returns True if someone said something."""
        if not self.enabled:
            return False
        w, now = self.w, self.w.now()
        entries = self.entries()
        ids = {a.id for a in self.s.agents}
        if any(e["agent"] not in ids and e["status"] in ("pending", "active") for e in entries):  # people who left
            for e in entries:
                if e["agent"] not in ids and e["status"] in ("pending", "active"):
                    e["status"] = "cancelled"
            self.save(entries)
        night = w.phase() == "night"
        for e in entries:
            if night and not (e.get("live") or {}).get("boss"):  # at night only what you booked for yourself goes on
                continue
            if e["status"] not in ("pending", "active"):
                continue
            if e["kind"] == "event":
                if await self._event_step(e):
                    return True
            elif await self._promise_step(e):
                return True
        return False

    async def _event_step(self, e: dict) -> bool:
        w, now = self.w, self.w.now()
        if e["status"] == "pending" and now >= e["start"]:
            self.start(e)
        if w.meetings.live(f"m{e['id']}"):  # really held: it ends when they are done
            return False
        if (e := self.entry(e["id"])) is None:
            return False
        if e["status"] != "active" or now < e["end"]:
            return False
        e["status"] = "done"
        self._update(e)
        a = self.s.agent(e["agent"])
        if a is None or now - e["end"] > 1800 or w.absence(a.id) or w.cap_reached() or w.rng.random() >= self.s.settings.meeting_recap_chance:
            return False
        ch = self._channel_for(a, e.get("ch"))
        if ch is None:
            return False
        async with w.locks[ch.id]:
            return await w.speak(a, ch, "calendar", subject=e["title"]) is not None

    def start(self, e: dict) -> None:
        w = self.w
        if (self.entry(e["id"]) or {}).get("status") != "pending":  # started a moment ago
            return
        e["status"] = "active"
        live = e.get("live")
        if live and (w.now() >= e["end"] or not w.meetings.begin(e)):
            e["status"] = "cancelled"
            if e["source"] == "boss" and live["kind"] == "interview":
                w.tell(w.hr.dm(), w.hr.agent, f"The {e['title']} didn't happen: nobody could be there, or it was already decided. You can set a new time if the boss still wants one.")
        self._update(e)

    def _channel_for(self, a: Agent, preferred: str | None) -> Channel | None:
        ch = self.s.channel(preferred) if preferred else None
        if ch and not ch.social and a.id in {m.id for m in self.s.members(ch.id)}:
            return ch
        options = [c for c in (self.s.channel(i) for i in a.channels) if c and not c.private and len(self.s.members(c.id)) >= 2]
        options = self.w.work_first(options)
        return self.w.rng.choices(options, weights=[max(c.weight, 0.1) for c in options])[0] if options else None

    async def _promise_step(self, e: dict) -> bool:
        w, now = self.w, self.w.now()
        a = self.s.agent(e["agent"])
        ch = self.s.channel(e["ch"])
        if a is None or ch is None:
            e["status"] = "cancelled"
            self._update(e)
            return False
        if now <= e["deadline"]:
            if not e["keeps"] or now < e["deliver_at"]:
                return False
            if w.absence(a.id):  # can't deliver from a sickbed: it will be missed (said when they are back)
                return False
            if (meet := self.in_meeting(a.id)):
                if meet["end"] < e["deadline"]:  # after the meeting, still in time
                    e["deliver_at"] = meet["end"] + 60
                    self._update(e)
                else:
                    e["keeps"] = False
                    self._update(e)
                return False
            if w.cap_reached():
                e["deliver_at"] = now + 600
                self._update(e)
                return False
            told = ""
            if e.get("ask") and (told := await self._consult(e, a)) is None:
                return False
            e["tries"] += 1
            self._ctx[a.id] = {"told": told}
            try:
                async with w.locks[ch.id]:
                    said = await w.speak(a, ch, "deliver", subject=e["what"])
            finally:
                self._ctx.pop(a.id, None)
            if said is not None or e["tries"] >= 2:  # a PASS means the boss no longer needs it
                e["status"] = "done"
            self._update(e)
            return said is not None
        # the deadline has passed without delivery
        if w.absence(a.id):
            until = w.absence(a.id)["until"]
            e["status"] = "missed"
            self._update(e)
            self._carry(e, a, until)
            return False
        if w.cap_reached() or (self.in_meeting(a.id) is not None):
            return False
        e["status"] = "missed"
        self._update(e)
        final = e["carried"] >= self.s.settings.max_promise_carry
        retry = None if final else self._carry(e, a, now)
        self._ctx[a.id] = {"final": final, "when": self._day_phrase(retry["deadline"]) if retry else ""}
        if self.s.settings.memory_enabled:
            self.state.add_memory(a.id, f"I missed my deadline for '{e['what']}'" + ("" if final else " and said I'd do it " + self._ctx[a.id]["when"]), 2, now)
        async with w.locks[ch.id]:
            said = await w.speak(a, ch, "miss", subject=e["what"])
        self._ctx.pop(a.id, None)
        return said is not None

    async def _consult(self, e: dict, a: Agent) -> str | None:
        """Really ask the colleague this promise depends on, out of sight. Returns what `a` now knows, or None: not yet."""
        w, now = self.w, self.w.now()
        b = self.s.agent(e["ask"])
        if e.get("answer") and b:
            return f"You asked {b.name}, who answered: \"{e['answer']}\""
        if b is None:
            return "The colleague you wanted to ask no longer works here, so you have no answer."
        if w.absence(b.id):
            return f"You could not ask {b.name}, who is out, so you have no answer yet."
        if (meet := self.in_meeting(b.id)):
            if meet["end"] + 60 < e["deadline"]:
                e["deliver_at"] = meet["end"] + 60
                self._update(e)
                return None
            return f"You could not reach {b.name}, who is in a meeting, so you have no answer yet."
        try:
            raw = await w.complete(
                self.s.settings.main_model, w.system_prompt(b),
                f"{a.name} ({a.role}) comes to you in private. They promised {self.s.player_name} this and need your input for it: {e['what']}\n"
                "Answer them directly in one to three sentences, with what you know. Use only figures and facts that are given above; never make one up. "
                "If you don't have it, say so and say what is missing.",
                self.s.settings.max_tokens, what=f"Is asked something by {a.name}, in private", who=b.name,
            )
            answer = re.sub(r"\s+", " ", re.sub(r"\[\[.*?\]\]", "", w.clean(raw, b), flags=re.S)).strip()[:700]
        except Exception:
            log.exception("%s could not ask %s", a.id, b.id)
            answer = ""
        if not answer:  # no answer came: try again in a while (past the deadline it is simply missed)
            e["deliver_at"] = now + 600
            self._update(e)
            return None
        e["answer"] = answer
        self._update(e)
        if self.s.settings.memory_enabled:
            self.state.add_memory(b.id, f"{a.name} asked me about: {e['what']}. I said: {answer}"[:300], 2, now)
        return f"You asked {b.name}, who answered: \"{answer}\""

    def _day_phrase(self, ts: float) -> str:
        d = datetime.fromtimestamp(ts, self.w.tz).date()
        today = self.w.local_now().date()
        if d == today + timedelta(days=1):
            return "tomorrow"
        return f"on {d:%A}"

    def _carry(self, e: dict, a: Agent, after: float) -> dict | None:
        """A missed promise creates a NEW entry for the next work day."""
        st, w = self.s.settings, self.w
        if e["carried"] >= st.max_promise_carry:
            return None
        start = self.next_workday_start(max(after, w.now()))
        if start.timestamp() < after:  # they come back mid-day: the new deadline starts after they are back, not before
            back = datetime.fromtimestamp(after, w.tz) + timedelta(minutes=15)
            hi = st.work_hours[1]
            start = back if back.hour + back.minute / 60 + 3 <= hi else self.next_workday_start(after + 86400)
        deadline = start + timedelta(hours=3)
        deliver_at = start + timedelta(hours=w.rng.uniform(0.3, 2.5))
        new = self._promise_entry(a, e["ch"], e["what"], deadline.timestamp(), w.now(), e["carried"] + 1,
                                  min(0.95, st.promise_keep_chance + 0.15), deliver_at=deliver_at.timestamp(), ask=e.get("ask"))
        self.save(self.entries() + [new])
        return new

    # --- prompts -----------------------------------------------------------------------------------------
    def time_lines(self, a: Agent) -> list[str]:
        if not self.enabled:
            return []
        w, out = self.w, []
        if (mine := self.in_meeting(a.id)):
            out.append(
                f"YOU ARE IN A MEETING until {hhmm(mine['end'], w.tz)} ({mine['title']}). Only answer if someone addresses you directly: "
                "typed quickly from your phone, a few words, say you'll get back to them after. Nothing that needs real effort."
            )
        away = []
        for m in self.s.agents:
            if m.id != a.id and (e := self.in_meeting(m.id)):
                away.append(f"{m.name} (until {hhmm(e['end'], w.tz)})")
        if away:
            out.append("In a meeting right now: " + ", ".join(away) + ".")
        return out

    def prompt_section(self, a: Agent) -> str:
        if not self.enabled:
            return ""
        w, now = self.w, self.w.now()
        lines = []
        for e in sorted(self.entries(), key=lambda e: e["start"] if e["kind"] == "event" else 0):
            if e["kind"] == "event" and e["status"] in ("pending",) and e["start"] > now and e["start"] < now + BUSY_DAYS * 86400 and (e["agent"] == a.id or a.id in e["with"]):
                lines.append(f"- {self._day_label(e['start'])} {hhmm(e['start'], w.tz)}-{hhmm(e['end'], w.tz)}: {e['title']}")
        for p in self.promises(a.id):
            lines.append(f"- You promised to get back by {self._day_label(p['deadline'])} {hhmm(p['deadline'], w.tz)} with: {p['what']} (it's on your list; if asked, you're on it{self._still_to_ask(p)})")
        out = ["YOUR SCHEDULE AND PROMISES (mention only when relevant)", *lines] if lines else []
        if (busy := self._busy_lines(a)):
            out += [f"WHEN OTHERS ARE BUSY, today and the next {BUSY_DAYS - 1} days (from their calendars; you can't see what it is about. "
                    "Nothing else is planned for them. Use it when you plan something or are asked who is free)", *busy]
        return "\n".join(out)

    def _still_to_ask(self, p: dict) -> str:
        b = self.s.agent(p["ask"]) if p.get("ask") and not p.get("answer") else None
        return f"; you have not been able to ask {b.name} yet, so you don't have the answer" if b else ""

    def _day_label(self, ts: float) -> str:
        d = datetime.fromtimestamp(ts, self.w.tz).date()
        today = self.w.local_now().date()
        return "today" if d == today else "tomorrow" if d == today + timedelta(days=1) else f"{d:%A}"

    def task_text(self, a: Agent, mode: str, subject: str | None) -> str:
        from .world import MUST

        if mode == "deliver":
            told = self._ctx.get(a.id, {}).get("told")
            return (
                f"Earlier you promised to get back in this chat with: {subject}. The moment has come: deliver it now, in your own words, as "
                "the real answer or update (see the chat for what was asked and what you know). Don't apologise for timing; you are on time. "
                "If the chat shows nobody needs it any more, reply PASS."
                + (f"\nWHAT YOU FOUND OUT: {told}\nPass on what this says and who it came from, and add no figures of your own. If there is no "
                   "answer, say so plainly." if told else "")
            )
        if mode == "miss":
            ctx = self._ctx.get(a.id, {})
            if ctx.get("final"):
                return (
                    f"You promised to get back with: {subject}, and you have now missed the deadline for the second time. Apologise plainly in "
                    f"your own words, with no long excuse, and say it won't happen unless asked again.{MUST}"
                )
            return (
                f"You promised to get back with: {subject}, by the time you named, and you didn't manage it. Tell them honestly in your own "
                "words, with one small believable reason from your own day (busy, waiting on someone, something urgent; nothing dramatic), "
                f"and that you'll get back to them {ctx.get('when') or 'tomorrow'}.{MUST}"
            )
        return (
            f"You just came out of: {subject}. If something small and natural is worth saying about it (how it went, a decision, a gripe, "
            "a funny moment; invent no company numbers), say it briefly in your own words. If you have nothing worth saying, reply PASS."
        )

    # --- what the boss sees -----------------------------------------------------------------------------------
    def calendar_text(self, person: str | None = None, hidden: bool = False) -> str:
        w, now = self.w, self.w.now()
        out = []
        events = [e for e in self.entries() if e["kind"] == "event" and e["status"] in ("pending", "active") and e["end"] > now]
        for e in sorted(events, key=lambda e: e["start"]):
            who = [self.s.agent(i) for i in [e["agent"], *e["with"]]]
            if person and person not in {x.id for x in who if x}:
                continue
            names = ", ".join(x.name for x in who if x)
            on = "▶ **now** " if e["start"] <= now else ""
            out.append(f"{on}{self._day_label(e['start'])} {hhmm(e['start'], w.tz)}-{hhmm(e['end'], w.tz)}  {e['title']} ({names})")
        text = "**Calendar**\n" + ("\n".join(out) if out else "Nothing scheduled.")
        if hidden:
            rows = [p for p in self.promises() if not person or p["agent"] == person]
            lines = []
            for p in sorted(rows, key=lambda p: p["deadline"]):
                a = self.s.agent(p["agent"])
                carried = f", carried over {p['carried']}x" if p["carried"] else ""
                lines.append(f"{a.name if a else p['agent']} owes: {p['what']} (by {self._day_label(p['deadline'])} {hhmm(p['deadline'], w.tz)}{carried})")
            text += "\n\n**Promises nobody sees**\n" + ("\n".join(lines) if lines else "None open.")
        return text[:1900]

    # --- from the speak() hook ------------------------------------------------------------------------------------
    def register(self, a: Agent, ch: Channel, markers: list[tuple[str, str]]) -> None:
        """Markers found in something `a` just said. Bad ones are silently ignored."""
        if not self.enabled or self.w.absence(a.id):
            return
        for kind, body in markers[:2]:
            when, what, *rest = [*body.split("|"), ""]
            if kind.upper() == "EVENT":
                e = self.add_event(a, ch, when.strip(), what.strip(), movable=True)
                if e:
                    self.tell_clash(e, ch, a)
                if e and e["with"] and self.w.meetings.available:
                    if self.w.meetings.allowed_today() and self.w.rng.random() < self.s.settings.meeting_play_chance:
                        self.w.meetings.allowed_today(count=True)
                        e["live"] = {"kind": "meeting", "boss": False, "agenda": []}
                        self._update(e)
            else:
                ask = self.w.mentioned_at([m for m in self.s.agents if m.id != a.id], " ".join(rest))
                if self.add_promise(a, ch, when.strip(), what.strip(), ask[0] if ask else None) is None:
                    log.info("Promise from %s not stored (unreadable or too far away, a duplicate, or too many open): %s", a.id, body.strip())
