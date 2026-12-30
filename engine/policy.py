"""Company policies: what you agree with HR or your assistant, and what the company then really does.

It happens in ordinary talk: when you have clearly decided something, the character adds a hidden marker and code applies it
at once. No forms or numbers; when they are not sure what you want, they just ask.
Each company keeps its own. The Settings window (engine/options.py) shows and changes the same agreements. Working hours, how often meetings happen and how lively the chat is change how the app behaves;
anything else is a standing rule everyone is told."""
from __future__ import annotations

import json
import random
import re
from typing import TYPE_CHECKING

from .scenario import Agent, Channel

if TYPE_CHECKING:  # pragma: no cover
    from .world import World

POLICY_RE = re.compile(r"\[\[\s*POLICY\s*:\s*(.*?)\]\]", re.I | re.S)
EARLIEST, LATEST = 6.0, 19.0  # flexible hours, when you name no limits of your own
DAY_LENGTH = 8.5  # hours, lunch included
MEETINGS = {"fewer": 0.3, "normal": 1.0, "more": 2.5}
CHAT = {"quieter": 2.0, "normal": 1.0, "livelier": 0.6}  # times the pause between two unprompted messages
MAX_RULES, RULE_CHARS = 12, 200

RULE = (
    "COMPANY POLICY: what the boss decides about how the company works takes effect through you. End your reply with one marker per "
    "decision: "
    "[[POLICY: hours | core hours like 10:00-15:00 | earliest start and latest end like 6:00-19:00]] (core: when everyone is in; "
    "leave the last part out if the boss named no limits; give the same range twice for fixed hours)  "
    "[[POLICY: meetings | fewer, normal or more]]  [[POLICY: chat | quieter, normal or livelier]]  "
    "[[POLICY: rule | one sentence everyone has to follow]] (for any other agreement)  [[POLICY: drop | rule number, or hours]]. "
    "A clear instruction or decision counts at once: confirm it in your own words, as done, without asking again. So does a yes to "
    "something you suggested. While the boss is still wondering, or something you need is missing, talk it through or ask like a "
    "colleague would, and add no marker yet. Never mention the marker, and never talk about proposals or numbers for this."
)


def clock(h: float) -> str:
    m = round(h * 60)
    return f"{m // 60}:{m % 60:02d}"


def span(text: str) -> tuple[float, float] | None:
    """"10:00-15:00", "10 to 15" -> (10.0, 15.0)."""
    m = re.fullmatch(r"\s*(\d{1,2})(?:[:.h](\d\d))?\s*(?:-|–|to|until|till)\s*(\d{1,2})(?:[:.h](\d\d))?\s*", text or "", re.I)
    if not m:
        return None
    lo, hi = int(m[1]) + int(m[2] or 0) / 60, int(m[3]) + int(m[4] or 0) / 60
    return (lo, hi) if 0 <= lo < hi <= 24 else None


class Policy:
    def __init__(self, world: "World"):
        self.w = world
        st = world.s.settings
        self._usual = (st.work_hours, st.meeting_chance, st.chatter_interval_seconds)  # what the files and your settings say
        for old in world.state.pending_proposals():  # from when a policy still had to be approved by number
            if old["kind"] == "policy":
                world.state.decide_proposal(old["id"], "declined", world.now())
        self._apply(self.get())

    @property
    def usual_hours(self) -> tuple[float, float]:
        return self._usual[0]

    def renew(self, p: dict | None = None) -> None:
        """The settings were just written again (engine/options.py). `p`: the policies as you left them there; None = as they were."""
        st = self.w.s.settings
        self._usual = (st.work_hours, self._usual[1], st.chatter_interval_seconds)
        before = self.lines()
        self._save(self.get() if p is None else p)
        if self.lines() != before and (team := self.w.hr.announce_channel()):  # so that nobody keeps to what was said in the chat before
            now = "; ".join(self.lines()) or "none, all as usual"
            self.w.state.add_message(team.id, "system", "Policy", "system", f"The boss changed the company policies. Now in force: {now}.", False, ts=self.w.now())

    def get(self) -> dict:
        return json.loads(self.w.state.get("policy") or "{}")

    def _save(self, p: dict) -> None:
        self.w.state.put("policy", json.dumps(p))
        self._apply(p)

    def _apply(self, p: dict) -> None:
        st = self.w.s.settings
        hours, meetings, interval = self._usual
        st.work_hours = tuple(p["hours"]["core"]) if p.get("hours") else hours  # meetings and appointments go in the core hours
        st.meeting_chance = meetings * MEETINGS[p.get("meetings", "normal")]
        st.chatter_interval_seconds = interval * CHAT[p.get("chat", "normal")]

    # --- everyone's own day ---------------------------------------------------------------------------------------
    def hours_of(self, aid: str) -> tuple[float, float] | None:
        """When this person starts and leaves today, or None without a policy on hours. Everyone has habits of their own
        (early birds, late starters) and no two days are quite the same; a restart gives the same answer."""
        hours = self.get().get("hours")
        if not hours:
            return None
        (lo, hi), (first, last) = hours["core"], hours["span"]
        habit = random.Random(f"{self.w.s.key}:{aid}")
        today = random.Random(f"{self.w.s.key}:{aid}:{self.w.local_now().date()}")
        start = habit.triangular(first, lo, max(first, lo - 1.5)) + today.uniform(-0.5, 0.5)
        start = round(min(max(start, first), lo) * 12) / 12  # whole five minutes
        end = start + DAY_LENGTH + habit.uniform(-0.5, 0.5) + today.uniform(-0.5, 0.5)
        return start, round(min(max(end, hi), last) * 12) / 12

    # --- prompts --------------------------------------------------------------------------------------------------
    def lines(self) -> list[str]:
        p = self.get()
        out = []
        if (h := p.get("hours")):
            (lo, hi), (first, last) = h["core"], h["span"]
            flex = f"; people start from {clock(first)} and leave by {clock(last)} as suits them" if (first, last) != (lo, hi) else ""
            out.append(f"Working hours: everyone is in from {clock(lo)} to {clock(hi)}{flex}.")
        if (m := p.get("meetings", "normal")) != "normal":
            out.append(f"Meetings: {m} than usual.")
        if (c := p.get("chat", "normal")) != "normal":
            out.append(f"Office chat: {c} than usual.")
        return out + [f"Rule {r['id']}: {r['text']}" for r in p.get("rules", [])]

    def prompt_section(self) -> str:
        lines = self.lines()
        return "COMPANY POLICIES (agreed with the boss; follow them)\n" + "\n".join(f"- {x}" for x in lines) if lines else ""

    def keeper(self, a: Agent) -> bool:
        """Who can take a decision of yours and turn it into policy: HR and your assistant."""
        return a.hr or "assistant" in a.role.lower()

    def rule(self, a: Agent) -> str:
        return RULE if self.keeper(a) else ""

    # --- changes --------------------------------------------------------------------------------------------------
    def read(self, marker: str) -> tuple[dict, str] | None:
        """(change, summary) for what a marker asks, or None if it makes no sense."""
        kind, _, rest = (x.strip() for x in marker.partition("|"))
        kind = kind.lower()
        if kind == "hours":
            a, _, b = rest.partition("|")
            if not (core := span(a)):
                return None
            outer = span(b) or (min(EARLIEST, core[0]), max(LATEST, core[1]))
            outer = (min(outer[0], core[0]), max(outer[1], core[1]))
            extra = f", start from {clock(outer[0])}, leave by {clock(outer[1])}" if outer != core else " (fixed)"
            return {"hours": {"core": core, "span": outer}}, f"Working hours: core {clock(core[0])}-{clock(core[1])}{extra}"
        if kind in ("meetings", "chat"):
            level = rest.lower()
            if level not in (MEETINGS if kind == "meetings" else CHAT):
                return None
            return {kind: level}, f"{'Meetings' if kind == 'meetings' else 'Office chat'}: {level}"
        if kind == "rule":
            text = " ".join(rest.split())[:RULE_CHARS]
            return ({"rule": text}, f"Company rule: {text}") if len(text) > 5 else None
        if kind == "drop":
            if rest.lower() == "hours":
                return {"drop": "hours"}, "Go back to the usual working hours"
            number = rest.lstrip("#")
            found = next((r for r in self.get().get("rules", []) if str(r["id"]) == number), None)
            return ({"drop": found["id"]}, f"Drop the rule: {found['text']}") if found else None
        return None

    async def run_requests(self, ch: Channel, markers: list[str]) -> None:
        """The decisions in one reply. The team hears about it from HR, once, and only if something really changed."""
        before = self.lines()
        for marker in markers:
            if not (asked := self.read(marker)):
                continue
            change, summary = asked
            old = self.lines()
            if change.get("rule") not in [r["text"] for r in self.get().get("rules", [])]:
                self.put(change)
            if self.lines() != old:  # for their memory of the chat; nothing is posted
                self.w.state.add_message(ch.id, "system", "Policy", "system", f"Now in force: {summary}.", False, ts=self.w.now())
        hr = self.w.hr
        if self.lines() != before and (team := hr.announce_channel()) and team.id != ch.id:
            now = "; ".join(self.lines()) or "back to how they were"
            await hr._moment(team, f"The boss decided something about how the company works. The policies are now: {now}. Tell the team what changed, casually.")

    def put(self, change: dict) -> None:
        """An approved proposal."""
        p = self.get()
        if "drop" in change:
            if change["drop"] == "hours":
                p.pop("hours", None)
            else:
                p["rules"] = [r for r in p.get("rules", []) if r["id"] != change["drop"]]
        elif "rule" in change:
            rules = p.get("rules", [])
            p["next"] = p.get("next", 0) + 1
            p["rules"] = [*rules, {"id": p["next"], "text": change["rule"]}][-MAX_RULES:]
        else:
            p |= change
        self._save(p)

    def text(self) -> str:
        lines = self.lines()
        return "\n".join(lines) if lines else "No policies of your own yet. Tell HR or your assistant what you want."
