"""Matrix front-end. Every agent is a user of its own on your own server, with its own profile, DM, typing and reactions.
A company is a space; its channels are rooms in it. Does for Matrix what discord_bot.py does for Discord."""
from __future__ import annotations

import asyncio
import html
import json
import logging
import mimetypes
import random
import re
import signal
import time
from urllib.parse import quote

from aiohttp import ClientError

from .matrix_api import Matrix, MatrixError, seg
from .matrix_commands import run_command
from .reading import MAX_FILE
from .scenario import THREAD_SEP, Agent, Channel, Scenario, base_id
from .state import State
from .world import World

log = logging.getLogger("agentco.matrix")
PICTURES = {"image/png", "image/jpeg", "image/gif", "image/webp"}
MAX_PICTURE = 3_500_000  # bytes; what Claude accepts
STALE = 3600  # seconds; older messages (kept by the server while the bot was off) are not answered
BOT, BOSS = "agentco", "boss"  # localparts of the office itself and of you
PRESENCE = {"online": "online", "away": "unavailable", "offline": "offline"}
MEETING_CHECK = 10  # seconds between two looks at which meetings should start
HEARTBEAT = 20  # seconds; the server drops someone to offline after about 30 without a sign of life
JUST_SPOKE = 180  # seconds someone shows as online after saying something, whatever the hour
SETTLE = (8, 20)  # seconds someone looks around after walking into a room, before they start typing
STATUS = "org.matrix.msc4426.status"  # the profile field for the status text (MSC4426, not final yet)


def localpart(text: str) -> str:
    return re.sub(r"[^a-z0-9._\-]", "_", text.lower())


def formatted(text: str) -> str | None:
    """HTML for the little markdown that turns up (**bold**, `code`), or None when plain text says it all."""
    if not re.search(r"\*\*[^*\n]+\*\*|`[^`\n]+`", text):
        return None
    out = html.escape(text, quote=False)
    out = re.sub(r"`([^`\n]+)`", r"<code>\1</code>", out)
    out = re.sub(r"\*\*([^*\n]+)\*\*", r"<strong>\1</strong>", out)
    return out.replace("\n", "<br>")


def message(text: str, kind: str = "m.text", thread: str | None = None, quote: str | None = None) -> dict:
    content = {"msgtype": kind, "body": text}
    if (rich := formatted(text)):
        content |= {"format": "org.matrix.custom.html", "formatted_body": rich}
    if thread:
        content["m.relates_to"] = {"rel_type": "m.thread", "event_id": thread, "is_falling_back": quote is None,
                                   "m.in_reply_to": {"event_id": quote or thread}}
    elif quote:
        content["m.relates_to"] = {"m.in_reply_to": {"event_id": quote}}
    return content


class Office:
    """One company: its space, its rooms, its people and its background chatter."""

    def __init__(self, bot: "MatrixBot", scenario: Scenario, state: State, llm):
        self.bot, self.mx = bot, bot.mx
        self.scenario = scenario
        self.key = localpart(scenario.key)
        self.world = World(scenario, state, llm, self._say, send_file=self._send_file, roster_changed=self._on_roster_change,
                           put_reaction=self._react, start_thread=self._start_thread)
        self.world.meeting_rooms = True
        self.world.show_typing = self._show_typing
        self.world.max_channels = 500  # no limit of its own
        self.world.can_quote = True
        self.world.own_reactions = True  # everyone reacts under their own name
        self.rooms: dict[str, str] = {}  # channel id -> room id
        self.keys_by_room: dict[str, str] = {}
        self.members: dict[str, set[str]] = {}  # room id -> who is in it
        self.names: dict[str, str] = {}  # user id -> display name, for the users set up since the start
        self.space: str | None = None
        self.last_from_boss: dict[str, str] = {}  # room id -> your last message, for read receipts
        self._chatter_task: asyncio.Task | None = None
        self._status_task: asyncio.Task | None = None
        self._meeting_task: asyncio.Task | None = None
        self.spoke: dict[str, float] = {}  # user id -> when they last said something
        self.shown: dict[str, tuple] = {}  # user id -> (presence, emoji, text) the server was last told
        self._synced = None  # who was where when the rooms were last brought up to date
        self._ensure_lock = asyncio.Lock()
        self._user_lock = asyncio.Lock()
        self.gone = False  # deleted

    async def open(self) -> None:
        await self._ensure_rooms()
        await self._restore_meeting_rooms()
        if self._chatter_task is None:
            self._chatter_task = asyncio.create_task(self.chatter_loop())
            self._status_task = asyncio.create_task(self.status_loop())
            self._meeting_task = asyncio.create_task(self.meeting_loop())
        log.info("%s is open for business", self.scenario.company)

    def stop(self) -> None:
        if self._chatter_task:
            self._chatter_task.cancel()
            self._chatter_task = None
        if self._status_task:
            self._status_task.cancel()
            self._status_task = None
        if self._meeting_task:
            self._meeting_task.cancel()
            self._meeting_task = None

    async def _on_roster_change(self):
        """Someone was hired or left, or a channel was added or changed."""
        await self._ensure_rooms()

    # --- people -------------------------------------------------------
    def uid(self, agent_id: str) -> str:
        return self.mx.uid(f"ac_{self.key}.{localpart(agent_id)}")

    async def _user(self, a: Agent) -> str:
        """This person's account, made or brought up to date the first time it is needed (and after a promotion)."""
        uid, name = self.uid(a.id), f"{a.name} · {a.role}"[:80]
        if self.names.get(uid) == name:
            return uid
        async with self._user_lock:
            await self.mx.register(uid[1:].split(":")[0])
            profile = await self._profile(uid)
            if profile.get("displayname") != name:
                await self.mx.request("PUT", f"/_matrix/client/v3/profile/{seg(uid)}/displayname", {"displayname": name}, as_user=uid)
            if not profile.get("avatar_url"):
                await self._set_avatar(uid, a)
            self.names[uid] = name
        return uid

    async def _profile(self, uid: str) -> dict:
        try:
            return await self.mx.request("GET", f"/_matrix/client/v3/profile/{seg(uid)}")
        except MatrixError as e:
            if e.errcode != "M_NOT_FOUND":
                raise
            return {}

    async def _set_avatar(self, uid: str, a: Agent) -> None:
        url = a.avatar or f"https://api.dicebear.com/9.x/{self.scenario.settings.avatar_style}/png?seed={quote(a.id)}"
        try:
            async with self.mx.http.get(url) as r:
                r.raise_for_status()
                mime, data = r.content_type, await r.read()
            picture = await self.mx.upload(uid, f"{localpart(a.id)}.png", data, mime)
            await self.mx.request("PUT", f"/_matrix/client/v3/profile/{seg(uid)}/avatar_url", {"avatar_url": picture}, as_user=uid)
        except (ClientError, asyncio.TimeoutError, MatrixError, ValueError) as e:  # a face is not worth staying closed for
            log.warning("No picture for %s: %s", a.name, e)

    def who_is(self, uid: str) -> str | None:
        """Which character is this user?"""
        people = [*self.scenario.agents, *self.world.teams.all_staff()]
        found = next((p.id for p in people if self.uid(p.id) == uid), None)
        return found or self.world.meetings.guest_id(self.names.get(uid, "").split(" · ")[0])

    # --- status -------------------------------------------------------
    def _status(self, uid: str) -> tuple[str, str, str]:
        aid = next((p.id for p in [*self.scenario.agents, *self.world.teams.all_staff()] if self.uid(p.id) == uid), None)
        if aid is None:  # a visitor, or someone who has left
            guests = {self.uid(m["guest"]["id"]) for m in self.world.meetings.all() if m["status"] == "active" and m["guest"]}
            return ("online" if uid in guests else "offline"), "", ""
        state, emoji, text = self.world.status_of(aid)
        if emoji != "🗓️" and self.world.now() - self.spoke.get(uid, 0) < JUST_SPOKE:
            state = "online"
        return state, emoji, text

    async def show_status(self, uid: str) -> None:
        """Tell the server how someone is doing. Presence has to be repeated to last; the text stays until changed."""
        status = self._status(uid)
        before = self.shown.get(uid)
        try:
            if status != before or status[0] != "offline":
                await self.mx.request("PUT", f"/_matrix/client/v3/presence/{seg(uid)}/status",
                                      {"presence": PRESENCE[status[0]]}, as_user=uid)
            if before is None or status[1:] != before[1:]:
                await self._set_status_text(uid, *status[1:])
            self.shown[uid] = status
        except (ClientError, asyncio.TimeoutError, MatrixError) as e:  # only decoration
            log.debug("Could not set the status of %s: %s", uid, e)

    async def _set_status_text(self, uid: str, emoji: str, text: str) -> None:
        path = f"/_matrix/client/v3/profile/{seg(uid)}/{STATUS}"
        if text:
            await self.mx.request("PUT", path, {STATUS: {"emoji": emoji, "text": text}}, as_user=uid)
            return
        try:
            await self.mx.request("DELETE", path, as_user=uid)
        except MatrixError as e:
            if e.errcode != "M_NOT_FOUND":
                raise

    async def show_statuses(self) -> None:
        for uid in list(self.names):
            await self.show_status(uid)

    async def clear_statuses(self) -> None:
        """Closing: nobody should stay "In a meeting" while the office is switched off."""
        for uid, status in list(self.shown.items()):
            try:
                await self.mx.request("PUT", f"/_matrix/client/v3/presence/{seg(uid)}/status", {"presence": "offline"}, as_user=uid)
                if status[2]:
                    await self._set_status_text(uid, "", "")
            except (ClientError, asyncio.TimeoutError, MatrixError) as e:
                log.debug("Could not clear the status of %s: %s", uid, e)
        self.shown.clear()

    async def status_loop(self):
        while True:
            await self.guarded(self.show_statuses())
            await asyncio.sleep(HEARTBEAT)

    # --- rooms --------------------------------------------------------
    async def _ensure_rooms(self) -> None:
        async with self._ensure_lock:  # two at once would make the same room twice
            if self.gone:
                return
            roster = self._roster()
            await self._ensure_space()
            for ch in list(self.scenario.channels):
                await self._ensure_room(ch)
            for cid in [c for c in self.rooms if all(ch.id != c for ch in self.scenario.channels)]:  # closed: stop listening there
                self.keys_by_room.pop(self.rooms.pop(cid), None)
            self._synced = roster

    def _people(self, ch: Channel) -> list[Agent]:
        """Who belongs in the room of a channel. Team members too, long before they say something there."""
        teams = self.world.teams
        return [*self.scenario.members(ch.id), *(teams.in_channel(ch) if teams.enabled else [])]

    def _roster(self) -> list:
        channels = [(ch.id, ch.topic, [(a.id, a.name, a.role) for a in self._people(ch)]) for ch in self.scenario.channels]
        visitors = [m["guest"]["id"] for m in self.world.meetings.all() if m["status"] == "active" and m["guest"]]
        return [*channels, visitors]

    async def sync_if_changed(self) -> None:
        """Someone left a channel or the company, or got a new title: the world doesn't announce that, so look."""
        if self._roster() != self._synced:
            await self._ensure_rooms()

    async def _ensure_space(self) -> None:
        if self.space:
            return
        alias = f"#ac_{self.key}:{self.mx.server}"
        room = await self.mx.alias(alias)
        if room is None:
            room = (await self.mx.request("POST", "/_matrix/client/v3/createRoom", {
                "preset": "private_chat", "name": self.scenario.company, "room_alias_name": f"ac_{self.key}",
                "creation_content": {"type": "m.space"}, "invite": [self.mx.uid(BOSS)],
            }, as_user=self.mx.uid(BOT)))["room_id"]
        await self._join(room, self.mx.uid(BOSS), self.mx.uid(BOT))
        self.space = room

    async def _joined(self, room: str, as_user: str) -> set[str]:
        answer = await self.mx.request("GET", f"/_matrix/client/v3/rooms/{seg(room)}/joined_members", as_user=as_user)
        return set(answer["joined"])

    async def _join(self, room: str, uid: str, inviter: str) -> None:
        here = self.members.get(room)
        if here is None:
            here = self.members[room] = await self._joined(room, inviter)
        if uid in here:
            return
        try:
            await self.mx.request("POST", f"/_matrix/client/v3/rooms/{seg(room)}/invite", {"user_id": uid}, as_user=inviter)
        except MatrixError as e:
            if e.errcode != "M_FORBIDDEN":  # already invited
                raise
        await self.mx.request("POST", f"/_matrix/client/v3/join/{seg(room)}", {}, as_user=uid)
        here.add(uid)

    async def _ensure_room(self, ch) -> None:
        agent = self.scenario.agent(ch.agent) if ch.agent else None
        boss = self.mx.uid(BOSS)
        owner = await self._user(agent) if agent else self.mx.uid(BOT)  # a DM holds only the two of you
        people = [await self._user(a) for a in self._people(ch)]
        name = localpart(ch.id)
        room, is_new = self.rooms.get(ch.id), False
        if room is None:
            room = await self.mx.alias(f"#ac_{self.key}.{name}:{self.mx.server}")
        if room is None:
            is_new = True
            body = {"preset": "private_chat", "room_alias_name": f"ac_{self.key}.{name}", "invite": [boss], "is_direct": bool(agent)}
            if not agent:
                body |= {"name": ch.id, "topic": ch.topic, "invite": [boss, *people]}
            room = (await self.mx.request("POST", "/_matrix/client/v3/createRoom", body, as_user=owner))["room_id"]
            if agent:  # otherwise Element lists the DM under the address instead of the person's name
                await self.mx.request("PUT", f"/_matrix/client/v3/rooms/{seg(room)}/state/m.room.canonical_alias", {}, as_user=owner)
        self.members[room] = await self._joined(room, owner)
        for uid in [boss, *people]:
            await self._join(room, uid, owner)
        await self._leave_departed(room, set(people), ch)
        if not agent:
            await self._set_topic(room, ch.topic)
        else:
            await self._mark_direct(room, owner)
        self.rooms[ch.id], self.keys_by_room[room] = room, ch.id
        if is_new:
            await self._list_in_space(room)

    async def _list_in_space(self, room: str, listed: bool = True) -> None:
        await self.mx.request("PUT", f"/_matrix/client/v3/rooms/{seg(self.space)}/state/m.space.child/{seg(room)}",
                              {"via": [self.mx.server]} if listed else {}, as_user=self.mx.uid(BOT))

    async def _leave_departed(self, room: str, members: set[str], ch: Channel) -> None:
        """People taken out of a channel (or out of the company) walk out. Visitors drop by and may stay, and so may team members, except where only managers belong."""
        keep = members | ({self.uid(p.id) for p in self.world.teams.all_staff()} if not ch.managers_only else set())
        keep |= {self.uid(m["guest"]["id"]) for m in self.world.meetings.all() if m["status"] == "active" and m["guest"]}
        ours = self.mx.uid(f"ac_{self.key}.")
        for uid in list(self.members[room] - keep):
            if uid.startswith(ours.split(":")[0]):
                await self.mx.request("POST", f"/_matrix/client/v3/rooms/{seg(room)}/leave", {}, as_user=uid)
                self.members[room].discard(uid)

    async def _set_topic(self, room: str, topic: str) -> None:
        path = f"/_matrix/client/v3/rooms/{seg(room)}/state/m.room.topic"
        try:
            now = (await self.mx.request("GET", path, as_user=self.mx.uid(BOT))).get("topic", "")
        except MatrixError as e:
            if e.errcode != "M_NOT_FOUND":
                raise
            now = ""
        if now != topic:
            await self.mx.request("PUT", path, {"topic": topic}, as_user=self.mx.uid(BOT))

    async def boss_invited(self, room: str, uid: str) -> None:
        """You started a private chat with someone in Element: they come in, and that room is your chat with them from now on."""
        agent = next((a for a in self.scenario.agents if self.uid(a.id) == uid), None)
        if agent is None or not self.scenario.settings.dm_channels:
            return
        cid = f"dm-{agent.id}"
        alias = f"#ac_{self.key}.{localpart(cid)}:{self.mx.server}"
        path = f"/_matrix/client/v3/directory/room/{seg(alias)}"
        await self.mx.request("POST", f"/_matrix/client/v3/join/{seg(room)}", {}, as_user=await self._user(agent))
        if (old := await self.mx.alias(alias)) != room:  # the address is how the room is found again after a restart
            if old:
                await self.mx.request("DELETE", path)
            await self.mx.request("PUT", path, {"room_id": room}, as_user=uid)
        self.keys_by_room.pop(self.rooms.pop(cid, None), None)
        if self.scenario.channel(cid):
            await self._ensure_rooms()
        else:
            log.info("A private chat with %s: %s", agent.name, await self.world.chans.open_dm(agent))
        await self._list_in_space(room)

    async def boss_left(self, room: str) -> None:
        """You left a private chat you had opened: it is closed, instead of coming back at the next start."""
        ch = self.scenario.channel(self.keys_by_room.get(room, ""))
        if ch and ch.agent:
            self.world.chans.close(ch.id)
            await self.sync_if_changed()

    async def _mark_direct(self, room: str, other: str) -> None:
        """Tells Element to list the chat under People."""
        boss = self.mx.uid(BOSS)
        path = f"/_matrix/client/v3/user/{seg(boss)}/account_data/m.direct"
        async with self.bot.direct_lock:  # one list for all companies
            try:
                direct = await self.mx.request("GET", path, as_user=boss)
            except MatrixError as e:
                if e.errcode != "M_NOT_FOUND":
                    raise
                direct = {}
            if room not in direct.get(other, []):
                await self.mx.request("PUT", path, {**direct, other: [*direct.get(other, []), room]}, as_user=boss)

    # --- meetings: a room of their own ----------------------------------
    def _meeting_rooms(self) -> dict[str, dict]:
        """channel id ("<parent>~!room") -> what is needed to pick it up again after a restart."""
        return json.loads(self.world.state.get("meeting_rooms", "{}"))

    def _know_meeting_room(self, key: str, rec: dict) -> None:
        self.keys_by_room[rec["room"]] = key
        self.scenario.threads[key] = rec["title"]
        self.scenario.attending[key] = rec["people"]

    async def _restore_meeting_rooms(self) -> None:
        for key, rec in self._meeting_rooms().items():
            self._know_meeting_room(key, rec)
            try:
                self.members[rec["room"]] = await self._joined(rec["room"], self.mx.uid(BOT))
            except MatrixError as e:
                log.warning("Could not look into the room of '%s': %s", rec["title"], e)

    async def _start_thread(self, channel_id: str, title: str) -> str | None:
        """A meeting starts: make a room for it, with the people who attend. You are always in it, but only called if they expect you."""
        meetings, bot, boss = self.world.meetings, self.mx.uid(BOT), self.mx.uid(BOSS)
        m = next((m for m in meetings.all() if m["status"] == "active" and m["ch"] == channel_id and m["title"] == title and not m["thread"]), None)
        room = None
        try:
            people = [await self._user(a) for a in (meetings.room(m) if m else self.scenario.members(channel_id))]
            topic = "Agenda: " + "; ".join(m["agenda"]) if m and m["agenda"] else ""
            room = (await self.mx.request("POST", "/_matrix/client/v3/createRoom", {
                "preset": "private_chat", "name": f"🗓️ {title[:100]}", "topic": topic, "invite": [boss, *people],
            }, as_user=bot))["room_id"]
            self.members[room] = {bot}
            await self._list_in_space(room)
            for uid in [*people, boss]:
                await self._join(room, uid, bot)
        except (ClientError, asyncio.TimeoutError, MatrixError) as e:
            log.warning("Could not open a room for '%s': %s", title, e)
            if room:
                await self._empty_room(room)
            return None
        key = f"{channel_id}{THREAD_SEP}{room}"
        rec = {"room": room, "title": title, "people": m["people"] if m else [a.id for a in self.scenario.members(channel_id)], "opened": self.world.now()}
        self.world.state.put("meeting_rooms", json.dumps({**self._meeting_rooms(), key: rec}))
        self._know_meeting_room(key, rec)
        return room

    async def _close_meeting_rooms(self) -> None:
        """Meetings that ended a while ago: everyone leaves, so your list of channels stays short. The notes are in your mail."""
        w, hours = self.world, self.scenario.settings.meeting_room_hours
        if hours <= 0:
            return
        for key, rec in self._meeting_rooms().items():
            if w.meetings.live_at(key) or w.now() - max(w.state.last_message_ts(key) or 0, rec["opened"]) < hours * 3600:
                continue
            if not await self._empty_room(rec["room"]):
                continue  # the server didn't answer: try again later
            self.keys_by_room.pop(rec["room"], None)
            self.scenario.threads.pop(key, None)
            self.scenario.attending.pop(key, None)
            w.state.put("meeting_rooms", json.dumps({k: r for k, r in self._meeting_rooms().items() if k != key}))

    async def _empty_room(self, room: str) -> bool:
        bot = self.mx.uid(BOT)
        try:
            await self._list_in_space(room, False)
            here = await self._joined(room, bot)
            for uid in [*sorted(here - {bot}), bot]:  # the office last: it is the one that can still look inside
                await self.mx.request("POST", f"/_matrix/client/v3/rooms/{seg(room)}/leave", {}, as_user=uid)
        except MatrixError as e:
            if e.errcode not in ("M_FORBIDDEN", "M_NOT_FOUND"):  # those: we are not in there any more
                log.warning("Could not close the room %s: %s", room, e)
                return False
        except (ClientError, asyncio.TimeoutError) as e:
            log.warning("Could not close the room %s: %s", room, e)
            return False
        self.members.pop(room, None)
        return True

    # --- the company is deleted -----------------------------------------
    async def clear_out(self) -> str:
        """Everyone leaves every room, you included, and the addresses are freed. Returns what is left."""
        failed = 0
        async with self._ensure_lock:
            await self.clear_statuses()
            try:
                space = self.space or await self.mx.alias(f"#ac_{self.key}:{self.mx.server}")
                rooms = [*self.rooms.values(), *(rec["room"] for rec in self._meeting_rooms().values()), *(await self._listed(space) if space else []), space]
                for room in dict.fromkeys(r for r in rooms if r):  # the space last: it is how the rest is found if this is cut short
                    try:
                        await self._vacate(room)
                    except MatrixError as e:
                        log.warning("Could not close the room %s: %s", room, e)
                        failed += 1
            except (ClientError, asyncio.TimeoutError, MatrixError) as e:
                log.warning("Could not close the rooms of %s: %s", self.scenario.company, e)
                failed += 1
        return "Not all of its rooms could be closed; leave the ones you still see in Element." if failed else ""

    async def _listed(self, space: str) -> list[str]:
        """The rooms in the space, also those of channels that were closed before."""
        events = await self.mx.request("GET", f"/_matrix/client/v3/rooms/{seg(space)}/state", as_user=self.mx.uid(BOT))
        return [e["state_key"] for e in events if e["type"] == "m.space.child" and e.get("content")]

    async def _vacate(self, room: str) -> None:
        bot, boss = self.mx.uid(BOT), self.mx.uid(BOSS)
        here: set[str] = set()
        for viewer in [bot, boss, *(self.uid(a.id) for a in self.scenario.agents)]:  # only someone inside can look: the office isn't in your DMs
            try:
                here = await self._joined(room, viewer)
            except MatrixError as e:
                if e.errcode not in ("M_FORBIDDEN", "M_NOT_FOUND"):
                    raise
            if viewer in here:
                break
        else:
            return  # nobody is left in it
        found = await self.mx.request("GET", f"/_matrix/client/v3/rooms/{seg(room)}/aliases", as_user=viewer)
        for alias in found["aliases"]:  # or a new company of the same name would end up in the old rooms
            if alias.split(":")[0] == f"#ac_{self.key}" or alias.startswith(f"#ac_{self.key}."):
                await self.mx.request("DELETE", f"/_matrix/client/v3/directory/room/{seg(alias)}")
        ours = {u for u in here if u in (bot, boss) or u.startswith(f"@ac_{self.key}.")}
        for uid in [*sorted(ours - {viewer}), viewer]:
            await self.mx.request("POST", f"/_matrix/client/v3/rooms/{seg(room)}/leave", {}, as_user=uid)
        self.members.pop(room, None)

    # --- output -------------------------------------------------------
    def _place(self, channel_id: str) -> tuple[str, str | None]:
        """(room, thread root) for a channel or a thread in it."""
        base, _, inside = channel_id.partition(THREAD_SEP)
        if inside.startswith("!"):  # a meeting in its own room
            return inside, None
        return self.rooms[base], inside or None

    def _office_voice(self, channel_id: str) -> str:
        """Who says the things no character says (notices, command answers): the office, or in a DM the other person."""
        if channel_id.partition(THREAD_SEP)[2].startswith("!"):  # a meeting room: the office made it
            return self.mx.uid(BOT)
        ch = self.scenario.channel(base_id(channel_id))
        agent = self.scenario.agent(ch.agent) if ch and ch.agent else None
        return self.uid(agent.id) if agent else self.mx.uid(BOT)

    async def notice(self, channel_id: str, text: str) -> None:
        room, thread = self._place(channel_id)
        await self.mx.send(room, self._office_voice(channel_id), message(text, "m.notice", thread))

    async def _as(self, room: str, agent: Agent) -> str:
        uid = await self._user(agent)
        here = self.members.get(room) or set()
        inviter = self.mx.uid(BOT)  # in a DM the office is not there: then whoever of ours is (an interview in the HR chat)
        if inviter not in here:
            inviter = next((u for u in sorted(here) if u != self.mx.uid(BOSS)), uid)
        await self._join(room, uid, inviter)  # visitors come in when they first speak
        return uid

    async def _typing(self, room: str, uid: str, on: bool) -> None:
        try:
            await self.mx.request("PUT", f"/_matrix/client/v3/rooms/{seg(room)}/typing/{seg(uid)}",
                                  {"typing": True, "timeout": 30000} if on else {"typing": False}, as_user=uid)
        except MatrixError as e:
            log.debug("Could not show typing: %s", e)

    async def _show_typing(self, channel_id: str, agent: Agent, on: bool) -> None:
        room, uid = self._place(channel_id)[0], self.uid(agent.id)
        if uid in (self.members.get(room) or ()):  # somebody who still has to walk in isn't typing yet
            await self._typing(room, uid, on)

    async def _say(self, channel_id: str, agent: Agent | None, text: str, waited: float = 0.0, quote: str | None = None) -> str | None:
        if agent is None:
            await self.notice(channel_id, text)
            return None
        room, thread = self._place(channel_id)
        came_in = self.uid(agent.id) not in (self.members.get(room) or ())
        uid = await self._as(room, agent)
        read, typing = self.world.wait_plan(text, waited)  # time spent generating already counts
        if came_in:  # nobody walks in typing
            read = max(read, random.uniform(*SETTLE))
        if read:
            await asyncio.sleep(read)  # "reading" the chat first
        if (seen := self.last_from_boss.get(room)):
            try:
                await self.mx.request("POST", f"/_matrix/client/v3/rooms/{seg(room)}/receipt/m.read/{seg(seen)}", {}, as_user=uid)
            except MatrixError as e:
                log.debug("Could not mark as read: %s", e)
        self.spoke[uid] = self.world.now()
        await self.show_status(uid)
        if typing:
            await self._typing(room, uid, True)
            await asyncio.sleep(typing)
            await self._typing(room, uid, False)
        content = message(text, thread=thread, quote=quote)
        boss = self.scenario.player_name
        if re.search(rf"@{re.escape(boss)}\b", text, flags=re.I):  # "@Boss" written by an agent becomes a real ping
            content["m.mentions"] = {"user_ids": [self.mx.uid(BOSS)]}
        return await self.mx.send(room, uid, content)

    async def _send_file(self, channel_id: str, agent: Agent, filename: str, data: bytes):
        room, thread = self._place(channel_id)
        uid = await self._as(room, agent)
        mime = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        content = message(filename, "m.image" if mime in PICTURES else "m.file", thread)
        content |= {"url": await self.mx.upload(uid, filename, data, mime), "info": {"mimetype": mime, "size": len(data)}}
        await self.mx.send(room, uid, content)

    async def _react(self, channel_id: str, ref: str, emoji: str, agent: Agent) -> bool:
        try:
            room = self._place(channel_id)[0]
            relation = {"rel_type": "m.annotation", "event_id": ref, "key": emoji}
            await self.mx.send(room, await self._as(room, agent), {"m.relates_to": relation}, "m.reaction")
            return True
        except (KeyError, MatrixError) as e:
            log.info("Could not react with %s: %s", emoji, e)
        return False

    # --- input --------------------------------------------------------
    async def from_boss(self, event: dict, key: str) -> None:
        room, content = event["room_id"], event.get("content", {})
        relation = content.get("m.relates_to") or {}
        kind, text = content.get("msgtype"), content.get("body", "")
        if relation.get("rel_type") == "m.replace" or kind not in ("m.text", "m.emote", "m.image", "m.file"):
            return  # an edit, or something that is not talking
        thread = relation.get("event_id") if relation.get("rel_type") == "m.thread" and THREAD_SEP not in key else None  # a meeting is one conversation
        reply_id = None if relation.get("is_falling_back") else (relation.get("m.in_reply_to") or {}).get("event_id")
        if kind in ("m.image", "m.file"):  # the body is the file name, unless you typed a caption
            text = text if content.get("filename") not in (None, text) else ""
        if reply_id:  # some apps repeat the quoted message on top of yours
            text = re.sub(r"\A(?:> .*\n)+\n?", "", text)
        cid = f"{key}{THREAD_SEP}{thread}" if thread else key
        self.last_from_boss[room] = event["event_id"]
        if kind == "m.text" and await run_command(self, cid, text.strip()):
            return
        to, quoted = None, ""
        if thread and cid not in self.scenario.threads:  # new to us: find the message it hangs on
            starter = await self._fetch(room, thread)
            words = self._words(starter)
            self.world.open_thread(cid, words.removeprefix("🗓️ "), self._quote(starter) if starter else "")
            to = self.who_is(starter["sender"]) if starter else None
        if reply_id and (ref := await self._fetch(room, reply_id)):
            to, quoted = self.who_is(ref["sender"]) or to, f"replying to {self._quote(ref)}"
        extra = {"images": pics} if (pics := await self._pictures(content)) else {}
        if kind == "m.file" and not pics:
            extra["files"] = [await self._given_file(content)]
        await self.world.on_boss_message(cid, text, to=to, quote=quoted, ref=event["event_id"], **extra)

    async def _fetch(self, room: str, event_id: str) -> dict | None:
        try:
            return await self.mx.request("GET", f"/_matrix/client/v3/rooms/{seg(room)}/event/{seg(event_id)}", as_user=self.mx.uid(BOSS))
        except MatrixError:
            return None

    @staticmethod
    def _words(event: dict | None) -> str:
        return " ".join(str((event or {}).get("content", {}).get("body", "")).split())

    def _quote(self, event: dict) -> str:
        sender = event["sender"]
        if sender == self.mx.uid(BOSS):
            who = "your own message"
        else:
            who = self.names.get(sender, "").split(" · ")[0] or "the office"
        text = self._words(event)
        return f'{who}: "{text[:200]}{"..." if len(text) > 200 else ""}"' if text else who

    async def _pictures(self, content: dict) -> list[tuple[str, bytes]]:
        info = content.get("info") or {}
        kind, url = info.get("mimetype", ""), content.get("url", "")
        if content.get("msgtype") != "m.image" or kind not in PICTURES or not url.startswith("mxc://"):
            return []
        if info.get("size", 0) > MAX_PICTURE:
            log.info("The picture is too big to look at (%d bytes)", info["size"])
            return []
        server, media = url[6:].split("/", 1)
        try:
            data = await self.mx.request("GET", f"/_matrix/client/v1/media/download/{seg(server)}/{seg(media)}",
                                         as_user=self.mx.uid(BOSS), raw=True)
        except MatrixError as e:
            log.warning("Could not download the picture: %s", e)
            return []
        return [(kind, data)] if len(data) <= MAX_PICTURE else []

    async def _given_file(self, content: dict) -> tuple[str, bytes | None]:
        """A file you posted: (its name, what is in it). None: too big, or it could not be downloaded."""
        name, url = str(content.get("filename") or content.get("body") or "file"), str(content.get("url") or "")
        said = (content.get("info") or {}).get("size")
        if not url.startswith("mxc://") or "/" not in url[6:] or isinstance(said, int) and said > MAX_FILE:
            return name, None
        server, media = url[6:].split("/", 1)
        try:
            data = await self.mx.request("GET", f"/_matrix/client/v1/media/download/{seg(server)}/{seg(media)}", as_user=self.mx.uid(BOSS), raw=True)
        except MatrixError as e:
            log.warning("Could not download the file %s: %s", name, e)
            return name, None
        return name, data

    async def guarded(self, coro):
        try:
            await coro
        except Exception:
            if not self.gone:  # a deleted company has no database any more
                log.exception("Unhandled error in %s", self.scenario.company)

    async def chatter_loop(self):
        while True:
            # Companies share the daily budget, so with more of them each one goes about its day at a slower pace.
            base = self.scenario.settings.chatter_interval_seconds * len(self.bot.offices)
            await asyncio.sleep(base * random.uniform(0.7, 1.3))
            await self.guarded(self.world.chatter_tick())
            await self.guarded(self.sync_if_changed())

    async def _look_at_meetings(self) -> None:
        self.world.meetings.on_time()
        await self._close_meeting_rooms()

    async def meeting_loop(self):
        while True:
            await asyncio.sleep(MEETING_CHECK)
            await self.guarded(self._look_at_meetings())


class MatrixBot:
    """One application service that runs one or more companies. The room you are in decides which company you talk to."""

    typed_commands = True  # the office PC shows the list (engine/matrix_commands.py)

    def __init__(self, companies: list[tuple[Scenario, State]], llm, mx: Matrix, listen: tuple[str, int] = ("0.0.0.0", 8000)):
        self.mx, self.listen, self.llm = mx, listen, llm
        self.direct_lock = asyncio.Lock()
        self.offices = [Office(self, scenario, state, llm) for scenario, state in companies]
        worlds = [o.world for o in self.offices]
        for w in worlds:
            w.sharing = worlds  # one daily budget for all of them
        self.pc = None  # the office PC (engine/web.py), if it is switched on
        self._ready = asyncio.Event()
        self._tasks: set[asyncio.Task] = set()
        self._door = asyncio.Lock()  # someone is coming into a chat you just started

    def is_ready(self) -> bool:
        return self._ready.is_set()

    async def start(self) -> None:
        self.mx.on_event = self.on_event
        await self.mx.connect()
        await self.mx.listen(*self.listen)
        if self.pc:
            await self.pc.start()
        await self.mx.wait_for_server()
        await self.mx.ensure_boss()
        await self.mx.register(BOT)
        await self.mx.request("PUT", f"/_matrix/client/v3/profile/{seg(self.mx.uid(BOT))}/displayname",
                              {"displayname": "The office"}, as_user=self.mx.uid(BOT))
        for office in self.offices:
            try:
                await office.open()
            except Exception:  # one company that can't open must not keep the others closed
                log.exception("Could not open %s", office.scenario.company)
        self._ready.set()

    async def add(self, scenario: Scenario, state: State) -> None:
        """A company started from the office PC, while the others are running."""
        office = Office(self, scenario, state, self.llm)
        office.world.sharing = self.offices[0].world.sharing  # one list for all of them
        office.world.sharing.append(office.world)
        office.world.mail.open = self.pc is not None
        self.offices.append(office)
        await office.open()

    async def remove(self, office: Office) -> str:
        """A company deleted from the office PC, while the others keep running. Returns what is left of it in the chat."""
        self.offices.remove(office)
        office.world.sharing.remove(office.world)
        office.gone = True
        office.stop()
        await office.world.stop()
        return await office.clear_out()

    async def close(self) -> None:
        for office in self.offices:
            office.stop()
            await office.clear_statuses()
        if self.pc:
            await self.pc.stop()
        await self.mx.close()

    def run(self) -> None:
        async def main():
            stop = asyncio.Event()
            for sig in (signal.SIGINT, signal.SIGTERM):
                asyncio.get_running_loop().add_signal_handler(sig, stop.set)
            try:
                await self.start()
                await stop.wait()
            finally:
                await self.close()

        asyncio.run(main())

    def on_event(self, event: dict) -> None:
        """Everything the server delivers; only what you do matters."""
        if event.get("sender") != self.mx.uid(BOSS) or event.get("type") not in ("m.room.message", "m.reaction", "m.room.member"):
            return
        if event["type"] != "m.room.member" and event.get("origin_server_ts", time.time() * 1000) < (time.time() - STALE) * 1000:
            return
        task = asyncio.create_task(self._handle(event))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _handle(self, event: dict) -> None:
        await self._ready.wait()  # a message that arrives while the rooms are still being set up waits for them
        if event["type"] == "m.reaction":
            relation = event.get("content", {}).get("m.relates_to") or {}
            if relation.get("key"):
                any(o.world.reactions.from_boss(relation.get("event_id"), relation["key"]) for o in self.offices)
            return
        room = event.get("room_id")
        if event["type"] == "m.room.member":
            who, what = event.get("state_key", ""), event.get("content", {})
            async with self._door:
                for o in self.offices:
                    if what.get("membership") == "invite" and what.get("is_direct") and room not in o.keys_by_room:
                        await o.guarded(o.boss_invited(room, who))
                    elif what.get("membership") == "leave" and who == self.mx.uid(BOSS):
                        await o.guarded(o.boss_left(room))
            return
        if not any(room in o.keys_by_room for o in self.offices):  # your first message can be quicker than they are
            async with self._door:
                pass
        office = next((o for o in self.offices if room in o.keys_by_room), None)
        if office:
            await office.guarded(office.from_boss(event, office.keys_by_room[event["room_id"]]))
            await office.guarded(office.sync_if_changed())
