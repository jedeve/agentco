"""Emoji reactions, by the characters and by you.

Discord only lets the bot itself react (webhooks, which give everyone their own name, can't), so in Discord a reaction carries the bot's
name. Who it was from is kept with the message, so the characters do know. In Matrix everyone reacts as themselves."""
from __future__ import annotations

import logging
import re
from collections import OrderedDict

from .scenario import PLAYER, Agent, Channel

log = logging.getLogger("agentco.reactions")

REACT_RE = re.compile(r"\[\[\s*REACT\s*:\s*(.*?)\]\]", re.I | re.S)
NOTE_RE = re.compile(r"\s*\[reacted: ([^\]]*)\]")  # how a reaction is written behind a message in the history
REACT_MODES = {"reply", "react", "group", "chatter", "ritual_answer"}
MAX_PER_MESSAGE = 4
KEEP = 300  # messages that can still be reacted to


def emoji_in(text: str) -> str:
    """The one standard emoji in the marker, or ""."""
    text = text.strip()
    ok = 0 < len(text) <= 8 and not re.search(r"[\w\s\x00-\x7f]", text) and any(ord(c) > 0x203B for c in text)
    return text if ok else ""


class Reactions:
    def __init__(self, world):
        self.w = world
        self.state = world.state
        self.refs: OrderedDict[int | str, dict] = OrderedDict()  # chat message id -> where it is in the history

    def posted(self, ch: Channel, ref, mid: int, author: str) -> None:
        """A message is in the chat (`ref`) and in the history (`mid`)."""
        if isinstance(ref, (int, str)):
            self.refs[ref] = {"ref": ref, "channel": ch.id, "mid": mid, "author": author}
            while len(self.refs) > KEEP:
                self.refs.popitem(last=False)

    def target(self, ch: Channel, a: Agent) -> dict | None:
        """What this person can react to: the last message in the channel, if it isn't their own."""
        if not (self.w.s.settings.reactions_enabled and self.w.put_reaction):
            return None
        last = self.state.recent(ch.id, 1)
        t = next((t for t in reversed(self.refs.values()) if last and t["mid"] == last[0]["id"]), None)
        return t if t and t["author"] != a.id and a.name not in self._names(t) and len(self._names(t)) < MAX_PER_MESSAGE else None

    def ref(self, ch: Channel, mid: int) -> int | str | None:
        """The chat's own id of a message in the history, if it is still known."""
        return next((t["ref"] for t in reversed(self.refs.values()) if t["mid"] == mid and t["channel"] == ch.id), None)

    def plain(self, mid: int) -> str:
        """What a message said, without the reactions noted behind it."""
        return NOTE_RE.sub("", self.state.message_text(mid) or "")

    def rule(self, mode: str) -> str:
        return (
            "EMOJI REACTION: people often just put an emoji on a message. To do that to the LAST message above, write only [[REACT: one emoji]] "
            + ("and nothing else. Do this only if the boss's message needs no answer in words (a thanks, an ok, a goodbye, a joke)."
               if mode == "reply" else
               "instead of a message. It is better than a short message that says no more than the emoji, and it fits where you'd otherwise stay "
               "silent but did like, pity or notice it. Still PASS if it does nothing for you.")
            + " Pick the emoji that fits you and the message, not always a thumbs up."
        )

    def _text(self, t: dict) -> str:
        return self.state.message_text(t["mid"]) or ""

    def _notes(self, t: dict) -> list[tuple[str, str]]:
        m = NOTE_RE.search(self._text(t))
        return [tuple(x.rsplit(" ", 1)) for x in m.group(1).split(", ")] if m else []

    def _names(self, t: dict) -> list[str]:
        return [n for n, _ in self._notes(t)]

    def _note(self, t: dict, name: str, emoji: str) -> None:
        notes = [*self._notes(t), (name, emoji)]
        self.state.set_message_text(t["mid"], NOTE_RE.sub("", self._text(t)) + f" [reacted: {', '.join(f'{n} {e}' for n, e in notes)}]")

    async def add(self, a: Agent, t: dict, raw: str) -> bool:
        emoji = emoji_in(raw)
        if not emoji or a.name in self._names(t) or len(self._names(t)) >= MAX_PER_MESSAGE:
            return False
        own = self.w.own_reactions
        if own or emoji not in [e for n, e in self._notes(t) if n != self.w.s.player_name]:  # the bot can put each emoji there once
            await self.w.sleep(self.w.rng.uniform(1, 4))
            if not await self.w.put_reaction(t["channel"], t["ref"], emoji, *([a] if own else [])):
                return False
        self._note(t, a.name, emoji)
        return True

    def from_boss(self, ref: int | str, emoji: str) -> bool:
        """You reacted to something: they'll see it the next time they read the chat. Returns whether the message is known here."""
        t = self.refs.get(ref)
        if t is None:
            return False
        name = self.w.s.player_name
        emoji = re.sub(r"[\s,\[\]]", "", emoji)[:32]
        if emoji and t["author"] != PLAYER and (name, emoji) not in self._notes(t):
            self._note(t, name, emoji)
        return True
