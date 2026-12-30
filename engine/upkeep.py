"""Keeping memories right. People only ever add memories, so without this old facts stay in mind next to the new ones, and the same thing
said seven times pushes out things nobody else remembers.

After the work day (`memory_checks_per_day`) a stronger model (`check_model`) reads the memories of the company and of everyone who has enough
new ones, next to what code knows for certain. It only *proposes*: merge, drop, change the importance, close a promise the boss let go. Code checks
every proposal (see `_apply`), never touches what is pinned, limits how much changes at a time and keeps the old version, so that it can be undone.

During the day a new note can say which older ones it replaces (`replace`), so nobody has to be wrong until the evening.

It is not there to make everyone agree. Opinions, grudges and what somebody doesn't know stay as they are, and a check only sees what that person can know."""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, time as dtime, timedelta

from .scenario import PLAYER

log = logging.getLogger("agentco.upkeep")

MIN_NEW, MIN_NEW_COMPANY = 6, 3  # new memories before somebody (or the company) is looked at again
MAX_PEOPLE = 8  # per check, those with the most new memories first; the others have their turn next time
MAX_CHANGES = 20  # per person per check
MAX_GONE = 0.4  # the part of someone's memories that may disappear in one check
MAX_TEXT = 220
SYSTEM = "You keep the memory notebooks of characters in a workplace roleplay in order. You are careful: when in doubt, leave it. Output ONLY a JSON object, no prose."


def number_list(v) -> list[int]:
    """[12, "#13"] -> [12, 13]"""
    found = [re.fullmatch(r"#?(\d+)", str(x).strip()) for x in (v if isinstance(v, list) else [v])]
    return list(dict.fromkeys(int(m[1]) for m in found if m))


class Upkeep:
    def __init__(self, world):
        self.w = world
        self.s = world.s
        self.state = world.state
        self.running = False

    @property
    def on(self) -> bool:
        return self.s.settings.memory_enabled and self.s.settings.memory_checks_per_day > 0

    def _name(self, who: str) -> str:
        a = self.s.agent(who)
        return a.name if a else "The company"

    # --- when -------------------------------------------------------------------------------------
    def _slot(self) -> float:
        """The last moment a check was due: the end of the work day, and with more checks a day also evenly before it."""
        n, now = min(4, self.s.settings.memory_checks_per_day), self.w.local_now()
        lo, hi = self.w.day_bounds()
        midnight = datetime.combine(now.date(), dtime(), now.tzinfo)
        times = [midnight + timedelta(days=d, hours=lo + (hi - lo) * k / n) for d in (-1, 0) for k in range(1, n + 1)]
        return max((t for t in times if t <= now), default=times[0]).timestamp()

    def step(self) -> None:
        """From the scheduler. The check itself runs in the background, so nobody waits for it."""
        if not self.on or self.running:
            return
        slot, last = self._slot(), float(self.state.get("memcheck_slot", "0"))
        if slot <= last:
            return
        self.state.put("memcheck_slot", str(slot))
        if last:  # the very first time: wait for the next evening instead of starting in the middle of the day
            self.w.schedule(self.run())

    def _seen(self) -> dict[str, int]:
        return json.loads(self.state.get("memcheck_seen", "{}"))

    def due(self) -> list[str]:
        """The company first ("*"), then the people with the most new memories."""
        seen, new = self._seen(), {}
        for who in ["*", *(a.id for a in self.s.agents)]:
            n = sum(r["id"] > seen.get(who, 0) for r in self.state.memories(who, 1000))
            if n >= (MIN_NEW_COMPANY if who == "*" else MIN_NEW):
                new[who] = n
        people = sorted((w for w in new if w != "*"), key=lambda w: -new[w])[:MAX_PEOPLE]
        return (["*"] if "*" in new else []) + people

    async def run(self) -> str:
        """One check of everyone whose turn it is. Returns what came of it, for the boss."""
        if self.running:
            return "The memories are being checked already."
        self.running = True
        try:
            changed, looked, failed = 0, 0, 0
            for who in self.due():
                if self.w.blocked() or failed >= 2:
                    break
                n = await self.check(who)
                if n is None:
                    failed += 1
                else:
                    looked, changed = looked + 1, changed + n
        finally:
            self.running = False
        if failed:
            return f"The check stopped early because the AI gave no usable answer. {looked} looked at, {changed} change(s). The rest is looked at next time."
        return f"Memories checked: {looked} looked at, {changed} change(s). What changed is in the Debug window, with a number to undo it." if looked else "There was nothing new to check."

    # --- what the model gets to see -------------------------------------------------------------------
    def facts(self, who: str) -> list[str]:
        """What code knows for certain, but only what this person can know: a check must not tell anybody something new."""
        w, a = self.w, self.s.agent(who)
        boss = f"{self.s.player_name} (the boss)"
        name = lambda aid: boss if aid == PLAYER else self._name(aid)  # noqa: E731
        out = [f"Works for {name(x.reports_to)}: {x.name}, {x.role}." for x in self.s.agents]  # in the company tree, for everyone to see
        out += w.policy.lines() + w.ongoing()
        if w.cal.enabled:
            for e in w.cal.entries():
                if e["kind"] == "event" and a and who in (e["agent"], *e["with"]):
                    out.append(f"On the calendar, {'cancelled' if e['status'] == 'cancelled' else 'over' if e['end'] < w.now() else 'still to come'}: {e['title']}, {w.cal.when_text(e)}.")
                elif e["kind"] == "promise" and e["agent"] == who and e["status"] == "done":
                    out.append(f"This promise has been dealt with: {e['what']} (promised {self._when(e['created'])}).")
        if a and w.tasks.on:
            out += [f"Task of {a.name}, {t['status']}, {t['progress']:.0f}%: {t['title']}." for t in w.tasks.all() if t["owner"] == who]
        if a:
            out += [f"Everyone knows: {t}" for t in w.memory_lines("*")]
        return [" ".join(x.split())[:300] for x in out]

    def _when(self, ts: float) -> str:
        return datetime.fromtimestamp(ts, self.w.tz).strftime("%a %d %b %H:%M")

    def prompt(self, who: str, rows: list, facts: list[str], promises: list[dict]) -> str:
        a, mind = self.s.agent(who), {r["id"] for r in self.w.memory_rows(who)}
        whose = f"{a.name}, {a.role}" if a else f"the whole company ({self.s.company}): what everyone knows"
        return (
            f"It is {self._when(self.w.now())}. Below are the memories of {whose}.\n\n"
            "MEMORIES, oldest first: #number [when it was noted] (importance 1-3) text\n"
            + "\n".join(f"#{r['id']} [{self._when(r['ts'])}] ({r['importance']}) {'PINNED, leave alone: ' if r['pinned'] else 'IN MIND: ' if r['id'] in mind else ''}{r['text']}" for r in rows)
            + "\n\nCERTAIN FACTS, as things are now\n" + "\n".join(f"F{i}: {x}" for i, x in enumerate(facts, 1))
            + ("\n\nOPEN PROMISES, which will still be delivered\n" + "\n".join(f"P{i}: {p['what']} (promised {self._when(p['created'])}, {self.w.cal.when_text(p)})" for i, p in enumerate(promises, 1)) if promises else "")
            + "\n\nOnly a few memories are in mind at a time: the newest, and older ones by importance. So an outdated one that is important keeps misleading people, and "
            "doubles push out other things. Begin with the ones IN MIND: is each still true, next to the certain facts and to each other? If two contradict each other, "
            "the older one goes. Then outdated ones among the rest, then doubles, and trivia last. Put this right:\n"
            '- {"do": "merge", "ids": [numbers], "text": "...", "importance": 1-3}: these say the same thing, or follow one matter that has moved on. The text says how it stands according to '
            f"the newest of them, in the same voice and language, at most 30 words. Use only what is in those memories: no new names, numbers or conclusions.\n"
            '- {"do": "drop", "ids": [numbers], "because": "#number" or "F-number"}: no longer true or finished business, as shown by a NEWER memory or a certain fact.\n'
            '- {"do": "rate", "id": number, "importance": 1-3}: 3 = still matters in the weeks to come, 2 = useful, 1 = small talk, trivia, a passing detail. '
            "What is true now must not be rated lower than the outdated thing it replaced.\n"
            + ('- {"do": "close", "promise": "P-number", "because": "#number"}: a memory from after the promise says that it was dropped, delivered or no longer needed.\n' if promises else "")
            + "Do NOT smooth people out. Opinions, feelings, grudges, jokes, secrets, private talks and personal goals are who they are: never drop one because somebody else sees it differently. "
            "Merge them only if they are really the same. Two memories that merely share a subject are not doubles. Something planned is not finished because time has passed. "
            f"At most {MAX_CHANGES} changes, the most misleading first; each memory in one change only. Nothing wrong? Then an empty list.\n"
            'Output: {"changes": [{..., "why": "<at most 12 words>"}]}'
        )

    async def check(self, who: str) -> int | None:
        """Look at one notebook. Returns the number of changes, None if no usable answer came."""
        rows = list(reversed(self.state.memories(who, 1000)))
        if not rows:
            return 0
        facts, promises = self.facts(who), self.w.cal.promises(who) if self.w.cal.enabled else []
        try:
            raw = await self.w.complete(self.s.settings.check_model, SYSTEM, self.prompt(who, rows, facts, promises), 4000, what="Checks the memories", who=self._name(who))
            found = json.loads(raw[raw.index("{") : raw.rindex("}") + 1])["changes"]
            if not isinstance(found, list):
                raise ValueError("no list of changes")
        except Exception:
            log.warning("Checking the memories of %s failed", who, exc_info=True)
            return None
        done = self._apply(who, rows, facts, promises, found)
        self.state.put("memcheck_seen", json.dumps({**self._seen(), who: rows[-1]["id"]}))
        return done

    # --- code decides -----------------------------------------------------------------------------------
    def _faithful(self, text: str, sources: list) -> bool:
        """Nothing in it that the memories it is made of don't say: no other numbers, no other people, hardly any other words."""
        old = " ".join(r["text"] for r in sources)
        words = lambda t: set(re.findall(r"\w+", t.lower()))  # noqa: E731
        names = {n for a in self.s.agents for n in words(a.name) if len(n) > 2}
        new = self.w._key_words(text)
        return (set(re.findall(r"\d+", text)) <= set(re.findall(r"\d+", old)) and words(text) & names <= words(old)
                and len(new - self.w._key_words(old)) <= len(new) / 3)

    def _apply(self, who: str, shown: list, facts: list[str], promises: list[dict], found: list) -> int:
        """Carry out the proposals that hold up. Compared with the database as it is now: things may have changed while the model was thinking."""
        now = {r["id"]: r for r in self.state.memories(who, 1000)}
        kept = self.state.undone_memories()  # you put these back: hands off
        free = {r["id"]: r for r in shown if r["id"] in now and now[r["id"]]["text"] == r["text"] and not now[r["id"]]["pinned"] and r["id"] not in kept}
        room = max(3, int(len(free) * MAX_GONE))
        used, gone, proof, done = set(), set(), set(), 0
        for c in found[: MAX_CHANGES * 2]:
            if done >= MAX_CHANGES:
                break
            if not isinstance(c, dict):
                continue
            why, do = " ".join(str(c.get("why") or "").split())[:120], c.get("do")
            because = str(c.get("because") or "").strip()
            fact = facts[int(m[1]) - 1] if (m := re.fullmatch(r"F(\d+)", because)) and 1 <= int(m[1]) <= len(facts) else ""
            note = next((now[i] for i in number_list(because) if i in now and i not in gone), None)
            if do == "close":
                m = re.fullmatch(r"P(\d+)", str(c.get("promise") or ""))
                p = promises[int(m[1]) - 1] if m and 1 <= int(m[1]) <= len(promises) else None
                live = self.w.cal.entry(p["id"]) if p else None
                if live and live["status"] == "pending" and note and note["ts"] > live["created"]:
                    proof.add(note["id"])
                    self.w.cal._update({**live, "status": "cancelled"})
                    self._log(who, "close", why, [live], f"closed a promise: {live['what']}\nBecause: {note['text']}")
                    done += 1
                continue
            ids = number_list(c.get("ids", c.get("id")))
            if not ids or any(i not in free or i in used for i in ids):
                continue
            rows = sorted((free[i] for i in ids), key=lambda r: r["id"])
            try:
                level = max(1, min(3, int(c.get("importance") or max(r["importance"] for r in rows))))
            except (TypeError, ValueError):
                continue
            if do == "merge":
                text = " ".join(str(c.get("text") or "").split())
                if len(rows) < 2 or not 5 <= len(text) <= MAX_TEXT or len(rows) - 1 > room or proof & set(ids) - {rows[-1]["id"]} or not self._faithful(text, rows):
                    continue
                self.state.rewrite_memory(rows[-1]["id"], text, level)
                for r in rows[:-1]:
                    self.state.forget_memory(r["id"])
                gone |= set(ids) - {rows[-1]["id"]}
                room -= len(rows) - 1
                self._log(who, "merge", why, rows, f"merged {len(rows)} memories into: {text}")
            elif do == "drop":
                newer = note is not None and all(note["id"] > r["id"] for r in rows)
                if not (fact or newer) or len(rows) > room or proof & set(ids):
                    continue
                if newer:
                    proof.add(note["id"])
                for r in rows:
                    self.state.forget_memory(r["id"])
                gone |= set(ids)
                room -= len(rows)
                self._log(who, "drop", why, rows, f"let go of: {' / '.join(r['text'] for r in rows)}\nBecause: {note['text'] if newer else fact}")
            elif do == "rate" and len(rows) == 1 and level != rows[0]["importance"]:
                self.state.rewrite_memory(rows[0]["id"], rows[0]["text"], level)
                self._log(who, "rate", why, rows, f"importance {rows[0]['importance']} to {level}: {rows[0]['text']}")
            else:
                continue
            used |= set(ids)
            done += 1
        return done

    def _log(self, who: str, kind: str, why: str, before: list, text: str) -> None:
        """Keep the old version, and tell it in the Debug window."""
        n = self.state.add_memory_change(self.w.now(), who, kind, json.dumps([dict(r) for r in before], ensure_ascii=False))
        first, _, rest = text.partition("\n")
        detail = [f"Why: {why}" if why else "", rest]
        if kind != "close":
            detail += ["Before:", *(f"- ({r['importance']}/3) {r['text']}" for r in before)]
        self.w.happened("memory", f"{self._name(who)} {first[:300]}", self._name(who), "\n".join(x for x in [*detail, f"To undo this: undo {n}"] if x), call=kind != "replace")

    # --- during the day ----------------------------------------------------------------------------------
    def replace(self, who: str, old: list[int], text: str, importance: int = 2) -> bool:
        """File a new note and let go of the ones it makes untrue. Only that person's own ones, not pinned, and about the same thing."""
        about, kept = self.w._key_words(text), self.state.undone_memories()
        rows = [r for i in number_list(old)[:3] if (r := self.state.memory(i)) and r["agent_id"] == who and not r["pinned"] and i not in kept and about & self.w._key_words(r["text"])]
        if rows:
            importance = max(importance, *(r["importance"] for r in rows))  # or the next best outdated note would come first
        if not self.state.add_memory(who, text, importance, self.w.now()):
            return False
        gone = [r for r in rows if r["text"].strip().lower() != text.strip().lower()]
        for r in gone:
            self.state.forget_memory(r["id"])
        if gone:
            self._log(who, "replace", "", gone, f"now remembers: {text}")
        return True

    def undo(self, n: int) -> str:
        c = self.state.memory_change(n)
        if c is None:
            return f"There is no change #{n}. The numbers are in the Debug window, under Memories."
        if c["undone"]:
            return f"Change #{n} was already undone."
        before = json.loads(c["before"])
        if c["kind"] == "close":
            p = self.w.cal.entry(before[0]["id"])
            if p is None or p["status"] != "cancelled" or p["deadline"] <= self.w.now():
                return "It is too late to bring that promise back. Ask for it again."
            self.w.cal._update({**p, "status": "pending"})
        else:
            for r in before:
                self.state.restore_memory(r)
        self.state.memory_change_undone(n)
        return f"Undone. {self._name(c['who'])} " + ("will still keep that promise." if c["kind"] == "close" else f"remembers again: {' / '.join(r['text'] for r in before)}")[:1500]
