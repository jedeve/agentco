"""Channels the boss adds while the company runs: with /channel, or by asking a character for one.

The yaml is the starting set. What is added or changed later lives in the database and is laid on top of the yaml at start.
A character can only *ask* for a channel (a marker at the end of a reply to the boss); code checks the name, the people and the limits
and says what happened."""
from __future__ import annotations

import json
import logging
import re

from .feeds import NOTHING
from .scenario import Agent, Channel, add_dm_channel, looks_managers_only, looks_social

log = logging.getLogger("agentco.channels")

CHANNEL_RE = re.compile(r"\[\[\s*CHANNEL\s*:\s*(.*?)\]\]", re.I | re.S)
CHANNEL_MODES = {"reply", "callback"}
EVERYONE = {"all", "everyone", "everybody", "the whole team", "whole team", "the team"}


def channel_id(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40].strip("-")


class Channels:
    def __init__(self, world):
        self.w = world
        self.s = world.s
        self.state = world.state

    # --- storage: {id: {"own": made here (not in the yaml), "topic", "social", "members": [...], "removed": [...]}} ---------
    def _load(self) -> dict[str, dict]:
        return json.loads(self.state.get("channels", "{}"))

    def _save(self, d: dict[str, dict]) -> None:
        self.state.put("channels", json.dumps(d))

    def sync(self) -> None:
        """Called once at start, after the roster is known."""
        for cid, e in self._load().items():
            if e["own"] and self.s.channel(cid) is None:
                self.s.channels.append(Channel(cid, e["topic"], social=e["social"], managers_only=looks_managers_only(cid, e["topic"]), added=True))
            for a in self.s.agents:
                if a.id in e["members"] and cid not in a.channels:
                    a.channels.append(cid)
                if a.id in e["removed"] and cid in a.channels:
                    a.channels.remove(cid)
        known = {c.id for c in self.s.channels}
        for a in self.s.agents:  # e.g. someone hired into a channel that was closed since
            a.channels = [c for c in a.channels if c in known]

    def joined(self, a: Agent) -> None:
        """Someone new was hired into these channels: remember it with the channel."""
        d = self._load()
        for cid in set(a.channels) & set(d):
            if a.id not in d[cid]["members"]:
                d[cid]["members"].append(a.id)
        self._save(d)

    def moved(self, a: Agent, old: Agent | None, new: Agent) -> None:
        """Someone on a team got another supervisor: they go to the work channels of the new one and leave those of the old one."""
        def of(m: Agent | None) -> list[Channel]:
            return [ch for c in (m.channels if m else []) if (ch := self.s.channel(c)) and self.w.teams.allowed_in(ch)]
        after = [ch.id for ch in of(new)]
        gone = {ch.id for ch in of(old) if not ch.social} - set(after) if after else set()
        a.channels = [c for c in a.channels if c not in gone] + [c for c in after if c not in a.channels]
        d = self._load()
        for cid, e in d.items():
            if cid in gone:
                e["members"] = [i for i in e["members"] if i != a.id]
            elif cid in after:
                e["removed"] = [i for i in e["removed"] if i != a.id]
                e["members"] = [i for i in e["members"] if i != a.id] + [a.id]
        self._save(d)

    # --- who --------------------------------------------------------------------------------------------
    def people(self, text: str) -> tuple[list[Agent], list[str]]:
        """Names, ids or roles separated by commas (or "all") -> (people, the parts nobody matches)."""
        if text.strip().lower().strip(".") in EVERYONE:
            return list(self.s.agents), []
        found: list[Agent] = []
        unknown = []
        for part in re.split(r"[,;&]|\band\b", text, flags=re.I):
            if not (part := part.strip(" @.")):
                continue
            hits = self.w.mentioned(self.s.agents, part)
            found += [a for a in hits if a not in found]
            if not hits:
                unknown.append(part)
        return found, unknown

    def _only_names(self, text: str) -> bool:
        """A list of people, and not a topic in which somebody happens to be named."""
        found, unknown = self.people(text)
        return bool(found) and not unknown and all(len(x.split()) <= 4 for x in re.split(r"[,;&]|\band\b", text))

    # --- making, changing, closing ------------------------------------------------------------------------
    async def make(self, name: str, topic: str = "", people: str = "", social: bool | None = None, remove: str = "",
                   by: Agent | None = None, follow: str | None = None, ritual: bool = True) -> str:
        """Create a channel, or change one that exists. `by`: the character who was asked; they may add people to a channel
        from the yaml, but not rewrite its topic. `follow`: what the channel keeps up with (see feeds.py); `ritual`: may start something regular. Returns the outcome in words."""
        cid, topic = channel_id(name), " ".join(topic.split())[:200]
        if not cid:
            return "That channel needs a name with letters or numbers."
        add, bad = self.people(people)
        out, bad2 = self.people(remove)
        if bad or bad2:
            return f"I don't know who {', '.join(bad + bad2)} is, so nothing was changed. (People on a team follow their manager.)"
        old = self.s.channel(cid)
        if (old.managers_only if old else looks_managers_only(cid, topic)) and (not people.strip() and not old or people.strip().lower().strip(".") in EVERYONE):
            add = [a for a in self.s.agents if not a.staff]  # "everyone" there is everyone who isn't on a team
        if cid.startswith("dm-") or cid == "backchannel" or (old and old.private):
            return f"#{cid} is a private channel, so that can't be changed."
        if old:
            result = await self._change(old, topic, add, out, social, by)
            if follow and follow.strip(" .").lower() not in NOTHING:
                result += " " + (self.w.blocked() or await self.w.feeds.setup(old, follow) or "I found nothing to follow.")
            return result
        if not topic:
            return "Say what the channel is for (the topic), so people know what to talk about there."
        if len(self.s.channels) >= self.w.max_channels:
            return f"There can be {self.w.max_channels} channels at most, private ones included, and they are all in use."
        members = [a for a in (add or list(self.s.agents)) if a not in out]
        if not members:
            return "Somebody has to be in the channel."
        ch = Channel(cid, topic, social=looks_social(cid, topic) if social is None else social,
                     managers_only=looks_managers_only(cid, topic), added=True)
        self.s.channels.append(ch)
        self._join(ch, members)
        if self.w.roster_changed:
            try:
                await self.w.roster_changed()
            except Exception:
                log.exception("Could not create #%s", cid)
                self._forget(ch)
                return f"The chat did not let me create #{cid} (the log says why), so nothing was changed."
        d = self._load()
        d[cid] = {"own": True, "topic": topic, "social": ch.social, "members": [a.id for a in members], "removed": []}
        self._save(d)
        note = await self.w.feeds.setup(ch, follow, decide_type=social is None and not ch.social, ritual=ritual)
        if self.s.channel(cid) is not ch:
            return f"#{cid} was closed again."
        d = self._load()
        d[cid]["social"] = ch.social
        self._save(d)
        self.w.schedule(self._opening(ch, by if by in members else None))
        who = "everyone" if len(members) == len(self.s.agents) else ", ".join(a.name for a in members)
        return f"Created #{cid} ({'social' if ch.social else 'work'}) with {who}: {topic}" + (f"\n{note}" if note else "")

    async def _change(self, ch: Channel, topic: str, add: list[Agent], out: list[Agent], social: bool | None, by: Agent | None) -> str:
        d = self._load()
        e = d.setdefault(ch.id, {"own": False, "topic": ch.topic, "social": ch.social, "members": [], "removed": []})
        done = []
        if e["own"] and by is None:
            if topic and topic != ch.topic:
                ch.topic = e["topic"] = topic
                done.append("new topic")
            if social is not None and social != ch.social:
                ch.social = e["social"] = social
                done.append("now social" if social else "now for work")
        new = [a for a in add if ch.id not in a.channels and a not in out]
        gone = [a for a in out if ch.id in a.channels]
        self._join(ch, new)
        for a in gone:
            a.channels.remove(ch.id)
        self.w.teams.forget_cache()
        ids_new, ids_gone = {a.id for a in new}, {a.id for a in gone}
        e["members"] = [i for i in e["members"] if i not in ids_gone | ids_new] + [a.id for a in new]
        e["removed"] = [i for i in e["removed"] if i not in ids_new | ids_gone] + [a.id for a in gone]
        if new:
            done.append("added " + ", ".join(a.name for a in new))
        if gone:
            done.append("removed " + ", ".join(a.name for a in gone))
        if not done:
            fixed = " Its topic and type are set in the scenario file." if (topic or social is not None) and not e["own"] and by is None else ""
            if add:
                return f"Nothing changed: {', '.join(a.name for a in add)} {'was' if len(add) == 1 else 'were'} already in #{ch.id}.{fixed}"
            if by:
                return f"#{ch.id} is there already, and it was not clear who should be added. Ask the boss who."
            return f"#{ch.id} already exists; nothing to change.{fixed}"
        self._save(d)
        if (new or gone or "new topic" in done) and self.w.roster_changed:  # they walk in now, not at the next look
            try:
                await self.w.roster_changed()
            except Exception:
                log.exception("Could not update #%s", ch.id)
        return f"#{ch.id}: {'; '.join(done)}."

    def close(self, name: str) -> str:
        """People stop using the channel. The channel in the chat, with its history, is left for the boss to keep or delete."""
        ch, d = self.s.channel(channel_id(name)), self._load()
        if ch is None and len(hits := self.w.mentioned(self.s.agents, name)) == 1:  # "!closechannel Mei": your private chat with them
            ch = self.s.channel(f"dm-{hits[0].id}")
        if ch is None:
            return "There is no such channel."
        if ch.agent in (dms := self._dms()):
            self._forget(ch)
            self._save_dms([i for i in dms if i != ch.agent])
            return f"Closed the private chat with {self.s.agent(ch.agent).name}. Its history is kept, and you can open it again."
        if not d.get(ch.id, {}).get("own"):
            return f"#{ch.id} is not a channel you added here (it comes from the scenario file or is private)."
        self._forget(ch)
        del d[ch.id]
        self._save(d)
        self.w.feeds.drop(ch.id)
        self.w.rituals.drop(ch.id)
        return f"Closed #{ch.id}: nobody uses it any more. Its history is kept; delete the channel yourself if you like."

    # --- one-to-one chats: the people in the yaml have one with you, with anyone else there is only one if you open it ----------
    def _dms(self) -> list[str]:
        return json.loads(self.state.get("dms", "[]"))

    def _save_dms(self, ids: list[str]) -> None:
        self.state.put("dms", json.dumps(ids))

    def restore_dms(self, people: list[Agent]) -> None:
        """At start, for people who are not in the yaml. Before you opened these yourself everybody had one: what was used stays."""
        if self.state.get("dms") is None:
            self._save_dms([a.id for a in people if self.state.last_message_ts(f"dm-{a.id}")])
        if self.s.settings.dm_channels:
            for a in people:
                if a.id in self._dms():
                    add_dm_channel(self.s.channels, a)

    async def open_dm(self, a: Agent) -> str:
        if not self.s.settings.dm_channels:
            return "Private chats are switched off here (dm_channels: false in the scenario file)."
        if self.s.channel(f"dm-{a.id}"):
            return f"You already have a private chat with {a.name}."
        if len(self.s.channels) >= self.w.max_channels:
            return f"There can be {self.w.max_channels} channels at most, private ones included, and they are all in use."
        ch = add_dm_channel(self.s.channels, a)
        if self.w.roster_changed:
            try:
                await self.w.roster_changed()
            except Exception:
                log.exception("Could not open #%s", ch.id)
                self._forget(ch)
                return f"The chat did not let me open a private chat with {a.name} (the log says why)."
        self._save_dms([*self._dms(), a.id])
        return f"Your private chat with {a.name} is open."

    def _join(self, ch: Channel, people: list[Agent]) -> None:
        for a in people:
            a.channels.append(ch.id)
        self.w.teams.forget_cache()

    def _forget(self, ch: Channel) -> None:
        self.s.channels = [c for c in self.s.channels if c.id != ch.id]
        for a in self.s.agents:
            a.channels = [c for c in a.channels if c != ch.id]
        self.w.teams.forget_cache()

    async def _opening(self, ch: Channel, first: Agent | None) -> None:
        """A silent new channel would stay silent (people rarely start in a cold one), so somebody opens it."""
        w = self.w
        await w.settle_in()
        if w.paused or self.s.channel(ch.id) is not ch:  # closed again in the meantime
            return
        here = w.present(self.s.members(ch.id))
        if not here:
            return
        a = first if first in here else w.rng.choice(here)
        async with w.locks[ch.id]:
            if await w.speak(a, ch, "opening") is not None and (others := [m for m in here if m is not a]):
                await w.speak(w.rng.choice(others), ch, "react")
        await w.feeds.share(ch)  # and somebody comes with the first bit of news, if the channel follows any

    # --- asked in chat ----------------------------------------------------------------------------------------
    def rule(self) -> str:
        return (
            "CHANNELS: only if the boss's LAST message clearly asks to create a channel, or to add people to one. For a NEW channel: write your normal short reply "
            "and end it with [[CHANNEL: short-name | what it is for, one sentence | social or work | all, or the people's ids separated by "
            "commas | what news to keep up with there, a few words]]. 'social' means fun or an interest outside work. For news write none if it "
            "makes no sense there. If the boss didn't say who, use all. "
            "To add people to a channel that EXISTS (you can do that for every channel listed here, also one you are not in): end your reply with "
            "[[CHANNEL: its-name | add | the people's ids separated by commas]]. "
            f"Existing channels: {', '.join(c.id for c in self.s.channels if not c.private)}. Ids of people: {', '.join(a.id for a in self.s.agents)}. "
            "Say you're setting it up, not that it is done. An idea or a question about channels is not a request. Never mention the marker."
        )

    async def run(self, a: Agent, ch: Channel, requests: list[str], ritual: bool = True) -> None:
        """Markers from a reply to the boss. The outcome line is written by code."""
        for raw in requests[:2]:
            parts = [x.strip() for x in raw.split("|")]
            if self.s.channel(channel_id(parts[0])) and len(parts) <= 3:  # the short form, for a channel that exists
                parts = [parts[0], "", "", next((x for x in parts[1:] if self._only_names(x)), parts[-1] if parts[1:2] == ["add"] else "")]
            name, topic, kind, who, follow = (parts + [""] * 5)[:5]
            social = {"social": True, "work": False}.get(kind.lower())
            result = await self.make(name, topic, who, social, by=a, follow=follow or None, ritual=ritual)
            self.w.tell(ch, a, result)
            self.state.add_message(ch.id, "system", "Channels", "system", result, False, ts=self.w.now())
