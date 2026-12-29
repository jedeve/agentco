"""Things a channel does regularly: "what are you playing this weekend?" every Friday, a book of the month chosen by vote.

The model thinks up the content (and, for a new channel, a ritual that suits it); code keeps the schedule and counts the votes."""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime

from .feeds import _json
from .language import DAYS
from .scenario import Agent, Channel, base_id

log = logging.getLogger("agentco.rituals")

RITUAL_RE = re.compile(r"\[\[\s*RITUAL\s*:\s*(.*?)\]\]", re.I | re.S)
MAX_PER_CHANNEL = 3
WHEN_FORM = "'weekly friday 16:00' or 'monthly monday 12:00' (the first Monday of the month)"


def parse_when(text: str) -> tuple[str, int, float] | None:
    """"weekly friday 16:00" -> ("week", 4, 16.0). The time may be left out."""
    low = text.lower()
    day = next((i for i, d in enumerate(DAYS) if re.search(rf"\b{d[:3].lower()}(?:{d[3:].lower()}s?)?\b", low)), None)
    if day is None:
        return None
    m = re.search(r"\b(\d{1,2})[:.](\d{2})\b", low)
    hour = int(m.group(1)) + int(m.group(2)) / 60 if m else 15.0
    return ("month" if "month" in low else "week"), day, hour if hour < 24 else 15.0


def clock(h: float) -> str:
    minutes = round(h * 60)
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


class Rituals:
    IDEA_SYSTEM = "You prepare a vote among colleagues in a chat channel. Output ONLY a JSON object, no prose."

    def __init__(self, world):
        self.w = world
        self.s = world.s
        self.state = world.state

    # --- storage: [{"id", "channel", "title", "what", "every", "day", "hour", "vote", "last": date, "past": [winners]}] -------
    def all(self) -> list[dict]:
        return json.loads(self.state.get("rituals", "[]"))

    def of(self, cid: str) -> list[dict]:
        return [r for r in self.all() if r["channel"] == base_id(cid)]

    def _save(self, items: list[dict]) -> None:
        self.state.put("rituals", json.dumps(items))

    def _update(self, r: dict) -> None:
        self._save([r if x["id"] == r["id"] else x for x in self.all()])

    def drop(self, cid: str) -> None:
        self._save([r for r in self.all() if r["channel"] != cid])

    # --- making and stopping ---------------------------------------------------------------------------------------------------
    def when(self, r: dict) -> str:
        day = DAYS[r["day"]]
        return f"{'every ' + day if r['every'] == 'week' else f'the first {day} of the month'} at {clock(r['hour'])}"

    def add(self, cid: str, when: str, title: str, what: str, vote: bool) -> str:
        ch = self.s.channel(base_id(cid))
        if not self.s.settings.rituals_enabled:
            return "Rituals are switched off (rituals_enabled)."
        if ch is None or ch.private:
            return "Only the company's public channels can have a ritual."
        clean = lambda s, n: re.sub(r"\[{2,}|\]{2,}", "", " ".join(str(s).split()))[:n]  # noqa: E731
        what = clean(what, 200)
        title = clean(title, 50) or " ".join(what.split()[:6])[:50]
        if not what:
            return "Say what should happen, e.g. 'ask what everyone is playing this weekend'."
        if not (t := parse_when(when)):
            return f"I need a day, like {WHEN_FORM}."
        every, day, hour = t
        if not ch.social and day >= 5:
            return f"#{ch.id} is for work and nobody works at weekends. Pick a weekday."
        lo, hi = self.s.settings.work_hours  # only while people are around
        hour = max(lo, min(hour, hi - 1 if not ch.social else hi + 2))
        items = self.all()
        old = next((r for r in items if r["channel"] == ch.id and r["title"].lower() == title.lower()), None)
        if old is None and len(self.of(ch.id)) >= MAX_PER_CHANNEL:
            return f"#{ch.id} already has {MAX_PER_CHANNEL} rituals. Remove one first with /rituals."
        now = self.w.local_now()
        r = {
            "id": old["id"] if old else max((r["id"] for r in items), default=0) + 1, "channel": ch.id, "title": title, "what": what, "every": every,
            "day": day, "hour": hour, "vote": bool(vote), "past": old["past"] if old else [],
            "last": now.date().isoformat() if now.hour + now.minute / 60 >= hour else "",  # too late for today: start next time
        }
        self._save([r if x["id"] == r["id"] else x for x in items] if old else [*items, r])
        return f"#{ch.id}, {self.when(r)}: {r['title']}" + (" (with a vote)." if vote else "" if r["title"][-1] in ".!?" else ".")

    def remove(self, rid: int) -> str:
        r = next((r for r in self.all() if r["id"] == rid), None)
        if r is None:
            return "There is no ritual with that number. See /rituals."
        self._save([x for x in self.all() if x["id"] != rid])
        return f"Stopped: {r['title']} in #{r['channel']}."

    def text(self) -> str:
        items = [r for r in self.all() if self.s.channel(r["channel"])]
        if not items:
            return "Nothing regular yet. Add something with `what` and `when`, or ask someone in chat."
        return "\n".join(
            f"`{r['id']}` #{r['channel']}, {self.when(r)}: **{r['title']}**" + (" 🗳️" if r["vote"] else "") + f": {r['what']}"
            + (f" (last pick: {r['past'][-1]})" if r["past"] else "") for r in items
        )

    # --- asked in chat -----------------------------------------------------------------------------------------------------------
    def rule(self) -> str:
        return (
            "RITUALS: only if the boss's LAST message clearly asks for something to happen regularly in a channel (every Friday, each month): write "
            "your normal short reply and end it with [[RITUAL: channel name | when | short title | what happens, one sentence | talk or vote]]. "
            f"'when' is exactly like {WHEN_FORM}, in English; nothing else is possible. 'vote' means people choose between a few options, like a book of the month. "
            "Say you're setting it up, not that it is done. To stop one, the boss uses /rituals. Never mention the marker."
        )

    async def run_requests(self, a: Agent, ch: Channel, requests: list[str]) -> None:
        for raw in requests[:2]:
            name, when, title, what, kind = ([x.strip() for x in raw.split("|")] + [""] * 5)[:5]
            cid = re.sub(r"[^a-z0-9_]+", "-", name.lower()).strip("-")
            result = self.add(cid or ch.id, when, title, what, kind.lower() == "vote")
            self.w.tell(ch, a, result)
            self.state.add_message(ch.id, "system", "Rituals", "system", result, False, ts=self.w.now())

    def suggested(self, cid: str, d) -> str:
        """The ritual the model thought of for a new channel."""
        if not isinstance(d, dict) or not self.s.settings.rituals_enabled or not d.get("what") or not parse_when(str(d.get("when", ""))):
            return ""
        result = self.add(cid, str(d["when"]), str(d.get("title") or ""), str(d["what"]), d.get("kind") == "vote")
        return f"Regular: {result.split(', ', 1)[-1]} Change it with /rituals." if self.of(cid) else ""

    # --- in the prompts --------------------------------------------------------------------------------------------------------------
    def prompt_section(self, ch: Channel) -> str:
        picks = [f"{r['title']}: {r['past'][-1]}" for r in self.of(ch.id) if r["vote"] and r["past"]]
        return "WHAT THIS CHANNEL LAST CHOSE TOGETHER (you can talk about it)\n" + "\n".join(f"- {p}" for p in picks) if picks else ""

    def task_text(self, mode: str, subject: str | None) -> str:
        if mode == "ritual":
            return (
                f"It's time for something this channel does regularly. {subject}\nKick it off in your own words, a little different from last time, "
                "so everyone feels like joining in. Don't call it a ritual and don't @mention one person."
            )
        return (
            f"The channel is doing something it does regularly, for everyone: {subject}\nJoin in with your own answer: concrete and personal, with real "
            "names or titles where that fits. Don't repeat what someone else said; you may respond to it. Only PASS if you would truly have nothing."
        )

    # --- running -------------------------------------------------------------------------------------------------------------------------
    def due(self, r: dict, t: datetime, phase: str) -> bool:
        ch = self.s.channel(r["channel"])
        return bool(
            ch and (ch.social or phase == "work") and t.weekday() == r["day"] and (r["every"] == "week" or t.day <= 7)
            and t.hour + t.minute / 60 >= r["hour"] and r["last"] != t.date().isoformat() and not self.w.boss_waiting(ch)
        )

    async def step(self, phase: str) -> bool:
        if not self.s.settings.rituals_enabled:
            return False
        t = self.w.local_now()
        r = next((r for r in self.all() if self.due(r, t, phase)), None)
        return r is not None and await self.run(r)

    async def run_now(self, rid: int) -> str:
        r = next((r for r in self.all() if r["id"] == rid), None)
        if r is None:
            return "There is no ritual with that number. See /rituals."
        return self.w.blocked() or ("Done." if await self.run(r) else "It didn't happen: nobody was around, or nobody had anything to say.")

    async def run(self, r: dict) -> bool:
        w = self.w
        ch = self.s.channel(r["channel"])
        here = w.present(self.s.members(ch.id)) if ch else []
        if len(here) < 2 or w.blocked():
            return False
        r["last"] = w.local_now().date().isoformat()  # saved first: whatever happens next, once a day is enough
        self._update(r)
        subject = f"{r['title']}: {r['what']}"
        vote = await self._options(r, ch) if r["vote"] else None
        if r["vote"] and not vote:
            return False
        last = self.state.last_agent_speaker(ch.id)
        host = w.rng.choice([a for a in here if a.id != last] or here)
        extra = f" Next comes a vote between: {'; '.join(vote['options'])}." if vote else ""
        async with w.locks[ch.id]:
            if w.boss_waiting(ch) or await w.speak(host, ch, "ritual", subject=subject + extra) is None:
                return False
        if vote:
            out: dict = {}
            await w.social.poll(ch.id, vote["question"], vote["options"], caller=host.name, out=out)
            if (winners := out.get("winners")):
                pick = w.rng.choice(winners)
                if len(winners) > 1:  # there has to be one
                    note = f"We couldn't agree, so I drew lots: **{pick}** it is."
                    await w.say(ch.id, host, note)
                    self.state.add_message(ch.id, "system", "Poll", "system", note, False, ts=w.now())
                r = next((x for x in self.all() if x["id"] == r["id"]), r)  # may have been changed meanwhile
                r["past"] = (r["past"] + [pick])[-24:]
                self._update(r)
            return True
        others = [a for a in here if a is not host]
        for a in w.rng.sample(others, k=min(len(others), w.rng.choice([2, 3, 3, 4]))):
            async with w.locks[ch.id]:
                if w.boss_waiting(ch):  # you joined in: you get your answer first
                    break
                await w.speak(a, ch, "ritual_answer", subject=subject)
        return True

    async def _options(self, r: dict, ch: Channel) -> dict | None:
        w = self.w
        people = "\n".join(f"- {a.name}: {t}" for a in self.s.members(ch.id) if (t := w.feeds.taste(a, ch))) or "(unknown)"
        prompt = (
            f"Channel #{ch.id}: {ch.topic}\nWhat is happening: {r['title']}. {r['what']}\nWhat people like:\n{people}\n"
            f"Chosen before (do not offer again): {r['past'] or 'nothing yet'}\n\n{w.feeds.prompt_section(ch, 'chatter')}\n\n"
            "Give the question and 3 or 4 good, clearly different options that really exist (titles with their maker where that helps), suited to these "
            'people.\nOutput: {"question": "...", "options": ["...", "..."]}'
        )
        try:
            d = _json(await w.complete(self.s.settings.main_model, self.IDEA_SYSTEM, prompt, 400, what="Thinks of options for a vote", place=f"#{ch.label}"))
            done = {p.lower() for p in r["past"]}
            options = list(dict.fromkeys(o.strip()[:80] for o in d["options"] if isinstance(o, str) and o.strip() and o.strip().lower() not in done))[:5]
            question = str(d["question"]).strip()[:200]
        except Exception:
            log.warning("No options for the vote '%s'", r["title"], exc_info=True)
            return None
        return {"question": question, "options": options} if question and len(options) >= 2 else None
