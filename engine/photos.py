"""Photos people said they would send ("I'll catch one when he's asleep"): right after, an openly licensed one from the web is
uploaded in the same chat, with its credit. What is still owed is kept in the state, so a restart doesn't lose it."""
from __future__ import annotations

import json
import logging
import re

from . import news
from .scenario import Agent, Channel

log = logging.getLogger("agentco.photos")

PHOTO_RE = re.compile(r"\[\[\s*PHOTO\s*:\s*(.*?)\]\]", re.I | re.S)
RULE = (
    "PHOTO LATER: if in this message you say or agree that you will take or send a photo, end it with [[PHOTO: 1-4 plain words for what is "
    "in it, e.g. sleeping tabby cat]]. The app uploads one for you right after. It is a stranger's picture from the web, so never ask for "
    "one that would pass as a real person being you, a colleague or your family. Without a promise, no marker."
)
WAIT = (15, 45)  # seconds between saying it and sending it
RETRY = 300  # seconds before another try when it could not be sent
KEEP, TRIES = 2 * 86400, 3


class Photos:
    def __init__(self, world):
        self.w = world
        self.state = world.state
        self.sending: set[tuple] = set()  # (who, since): on its way right now

    def enabled(self) -> bool:
        return bool(self.w.s.settings.links_enabled and self.w.send_file)

    def owed(self) -> list[dict]:
        return json.loads(self.state.get("photos_owed", "[]"))

    def _keep(self, owed: list[dict]) -> None:
        self.state.put("photos_owed", json.dumps(owed))

    def promise(self, a: Agent, ch: Channel, what: str) -> None:
        what = " ".join(what.split())[:60]
        if not what:
            return
        now, wait = self.w.now(), self.w.rng.uniform(*WAIT)
        x = {"who": a.id, "ch": ch.id, "what": what, "since": now, "due": now + wait, "tries": 0}
        self._keep([*self.owed(), x])
        self.w.schedule(self._soon(a, ch, x, wait))

    async def _soon(self, a: Agent, ch: Channel, x: dict, wait: float) -> None:
        self.sending.add((x["who"], x["since"]))  # before sleeping, so the scheduler leaves it alone
        try:
            await self.w.sleep(wait)
            if x in self.owed():
                await self._send(a, ch, x)
        finally:
            self.sending.discard((x["who"], x["since"]))

    async def step(self) -> bool:
        """What could not be sent right away, or was still owed at a restart. True if something was posted."""
        if not self.enabled():
            return False
        now = self.w.now()
        owed = [x for x in self.owed() if now - x["since"] < KEEP]
        self._keep(owed)
        for x in owed:
            a, ch = self.w.s.agent(x["who"]), self.w.s.channel(x["ch"])
            if not a or not ch:  # they left, or the channel is gone
                self._keep([y for y in self.owed() if y != x])
                continue
            if (x["who"], x["since"]) in self.sending or x["due"] > now or a not in self.w.present(self.w.s.members(ch.id)) or self.w.boss_waiting(ch):
                continue
            return await self._send(a, ch, x)
        return False

    async def _send(self, a: Agent, ch: Channel, x: dict) -> bool:
        rest = [y for y in self.owed() if y != x]
        pic = await self.w.find_share(ch, "PICTURE", x["what"])
        try:
            data, ext = await self.w.get_picture(pic["url"]) if pic else (None, "")
        except Exception:
            log.warning("Could not download a photo of '%s'", x["what"], exc_info=True)
            data = None
        if data is not None:
            async with self.w.locks[ch.id]:
                if await self.w.speak(a, ch, "photo", subject=x["what"], credit=pic["credit"]) is not None:
                    self._keep(rest)
                    name = re.sub(r"\W+", "-", x["what"].lower()).strip("-") or "photo"
                    await self.w.send_file(ch.id, a, f"{name}.{ext}", data)
                    return True
        tries = x["tries"] + (not self.w.blocked())  # a pause or a daily limit is no failed try
        self._keep([*rest, {**x, "tries": tries, "due": self.w.now() + RETRY}] if tries < TRIES else rest)
        return False
