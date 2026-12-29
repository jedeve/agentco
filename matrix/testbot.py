"""Step 1 of MATRIX_PLAN.md: does Matrix do what we want? Two characters, one shared room, one DM, typing and reactions.
No AI and no Discord: the replies are fixed. This file is thrown away once engine/matrix_bot.py exists.

Talks to the server as an application service (https://spec.matrix.org/v1.18/application-service-api/)."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import uuid
from pathlib import Path
from urllib.parse import quote

from aiohttp import ClientError, ClientSession, ClientTimeout, web

log = logging.getLogger("testbot")
HERE = Path(__file__).parent
KEYS = json.loads(Path(os.getenv("SECRETS", HERE / "data" / "secrets.json")).read_text())
HOMESERVER = os.getenv("HOMESERVER", "http://synapse:8008")
SERVER = KEYS["server_name"]
BOSS = f"@boss:{SERVER}"
CHARACTERS = {"ada": "Ada (test)", "sam": "Sam (test)"}


def user_id(key: str) -> str:
    return f"@ac_{key}:{SERVER}"


class MatrixError(Exception):
    def __init__(self, status: int, body: dict):
        super().__init__(f"{status} {body.get('errcode')} {body.get('error')}")
        self.errcode = body.get("errcode")


class Bot:
    def __init__(self, http: ClientSession):
        self.http = http
        self.rooms: dict[str, list[str]] = {}  # room id -> characters in it
        self.seen: set[str] = set()
        self.tasks: set[asyncio.Task] = set()

    async def call(self, method: str, path: str, body=None, as_user: str | None = None, **kw) -> dict:
        headers = {"Authorization": f"Bearer {KEYS['as_token']}", **kw.pop("headers", {})}
        params = kw.pop("params", {})
        if as_user:
            params["user_id"] = as_user
        async with self.http.request(method, HOMESERVER + path, json=body, headers=headers, params=params, **kw) as r:
            answer = await r.json(content_type=None)
            if r.status >= 400:
                raise MatrixError(r.status, answer or {})
            return answer

    # --- setting up -----------------------------------------------------
    async def wait_for_server(self) -> None:
        for _ in range(120):
            try:
                async with self.http.get(HOMESERVER + "/_matrix/client/versions") as r:
                    if r.status == 200:
                        return
            except ClientError:
                pass
            await asyncio.sleep(1)
        raise SystemExit(f"No answer from {HOMESERVER}")

    async def ensure_boss(self) -> None:
        """Your own account, made with the password from setup.py."""
        async with self.http.get(HOMESERVER + "/_synapse/admin/v1/register") as r:
            nonce = (await r.json())["nonce"]
        password = KEYS["boss_password"]
        mac = hmac.new(KEYS["registration"].encode(), "\0".join([nonce, "boss", password, "admin"]).encode(), hashlib.sha1)
        body = {"nonce": nonce, "username": "boss", "password": password, "admin": True, "mac": mac.hexdigest()}
        async with self.http.post(HOMESERVER + "/_synapse/admin/v1/register", json=body) as r:
            answer = await r.json()
            if r.status != 200 and answer.get("errcode") != "M_USER_IN_USE":
                raise MatrixError(r.status, answer)

    async def ensure_character(self, key: str, name: str) -> None:
        try:
            await self.call("POST", "/_matrix/client/v3/register",
                            {"type": "m.login.application_service", "username": f"ac_{key}", "inhibit_login": True})
        except MatrixError as e:
            if e.errcode != "M_USER_IN_USE":
                raise
        uid = user_id(key)
        await self.call("PUT", f"/_matrix/client/v3/profile/{quote(uid)}/displayname", {"displayname": name}, as_user=uid)
        profile = await self.call("GET", f"/_matrix/client/v3/profile/{quote(uid)}")
        if not profile.get("avatar_url"):
            await self.set_avatar(key)

    async def set_avatar(self, key: str) -> None:
        """The same generated faces as in Discord, stored on our own server."""
        uid = user_id(key)
        try:
            async with self.http.get(f"https://api.dicebear.com/9.x/notionists/png?seed={key}") as r:
                r.raise_for_status()
                picture = await r.read()
        except (ClientError, asyncio.TimeoutError) as e:
            log.warning("No avatar for %s: %s", key, e)
            return
        up = await self.call("POST", "/_matrix/media/v3/upload", as_user=uid, data=picture,
                             headers={"Content-Type": "image/png"}, params={"filename": f"{key}.png"})
        await self.call("PUT", f"/_matrix/client/v3/profile/{quote(uid)}/avatar_url", {"avatar_url": up["content_uri"]}, as_user=uid)

    async def ensure_room(self, alias: str, members: list[str], name: str | None = None) -> tuple[str, bool]:
        """Find the room by its alias, or make it with the first character and put everyone else in. No name = a DM. Also says whether it is new."""
        full = f"#ac_{alias}:{SERVER}"
        creator = user_id(members[0])
        is_new = False
        others = [user_id(m) for m in members[1:]] + [BOSS]
        try:
            room = (await self.call("GET", f"/_matrix/client/v3/directory/room/{quote(full)}"))["room_id"]
        except MatrixError as e:
            if e.errcode != "M_NOT_FOUND":
                raise
            is_new = True
            body = {"preset": "private_chat", "room_alias_name": f"ac_{alias}", "invite": others, "is_direct": name is None}
            if name:
                body["name"] = name
            room = (await self.call("POST", "/_matrix/client/v3/createRoom", body, as_user=creator))["room_id"]
            if not name:  # otherwise Element lists the DM under this address instead of the character's name
                await self.call("PUT", f"/_matrix/client/v3/rooms/{quote(room)}/state/m.room.canonical_alias", {}, as_user=creator)
        joined = (await self.call("GET", f"/_matrix/client/v3/rooms/{quote(room)}/joined_members", as_user=creator))["joined"]
        for uid in others:
            if uid not in joined:
                await self.call("POST", f"/_matrix/client/v3/join/{quote(room)}", {}, as_user=uid)
        if name is None:  # tells Element to list it under "People"
            path = f"/_matrix/client/v3/user/{quote(BOSS)}/account_data/m.direct"
            try:
                direct = await self.call("GET", path, as_user=BOSS)
            except MatrixError as e:
                if e.errcode != "M_NOT_FOUND":
                    raise
                direct = {}
            if direct.get(creator) != [room]:
                await self.call("PUT", path, {**direct, creator: [room]}, as_user=BOSS)
        self.rooms[room] = members
        return room, is_new

    async def setup(self) -> None:
        await self.wait_for_server()
        await self.ensure_boss()
        for key, name in CHARACTERS.items():
            await self.ensure_character(key, name)
        office, new_office = await self.ensure_room("office", ["ada", "sam"], name="office")
        dm, new_dm = await self.ensure_room("dm_ada", ["ada"])
        if new_office:  # not again after a restart
            await self.say(office, "ada", "Morning! Write something here. Say “sam” if you want Sam to answer.")
        if new_dm:
            await self.say(dm, "ada", "This is our DM. Send me a message, or put a reaction on this one.")
        log.info("Ready: #office and a DM with Ada are waiting for you")

    # --- talking --------------------------------------------------------
    async def send(self, room: str, key: str, kind: str, content: dict) -> str:
        path = f"/_matrix/client/v3/rooms/{quote(room)}/send/{kind}/{uuid.uuid4().hex}"
        return (await self.call("PUT", path, content, as_user=user_id(key)))["event_id"]

    async def say(self, room: str, key: str, text: str, typing: float = 0) -> str:
        if typing:
            path = f"/_matrix/client/v3/rooms/{quote(room)}/typing/{quote(user_id(key))}"
            await self.call("PUT", path, {"typing": True, "timeout": 10000}, as_user=user_id(key))
            await asyncio.sleep(typing)
            await self.call("PUT", path, {"typing": False}, as_user=user_id(key))
        return await self.send(room, key, "m.room.message", {"msgtype": "m.text", "body": text})

    async def react(self, room: str, key: str, event_id: str, emoji: str) -> None:
        await self.send(room, key, "m.reaction",
                        {"m.relates_to": {"rel_type": "m.annotation", "event_id": event_id, "key": emoji}})

    async def on_event(self, event: dict) -> None:
        room, kind, content = event.get("room_id"), event.get("type"), event.get("content", {})
        if event.get("sender") != BOSS or room not in self.rooms:
            return
        members = self.rooms[room]
        if kind == "m.reaction" and (emoji := content.get("m.relates_to", {}).get("key")):
            log.info("You reacted %s", emoji)
            await self.say(room, members[0], f"I saw your {emoji}", typing=1.5)
        elif kind == "m.room.message" and content.get("msgtype") == "m.text":
            if content.get("m.relates_to", {}).get("rel_type") == "m.replace":
                return  # an edit of an earlier message
            text = content.get("body", "")
            log.info("You said something in %s", "#office" if len(members) > 1 else "the DM")
            who = "sam" if "sam" in members and "sam" in text.lower() else members[0]
            receipt = f"/_matrix/client/v3/rooms/{quote(room)}/receipt/m.read/{quote(event['event_id'])}"
            await self.call("POST", receipt, {}, as_user=user_id(who))
            await asyncio.sleep(1)
            await self.react(room, who, event["event_id"], "👍")
            # Long enough to lock your phone first and see the notification arrive.
            await self.say(room, who, f"Got it: “{text[:200]}”", typing=8 if "slow" in text.lower() else 3)

    # --- what the server sends us ---------------------------------------
    def app(self) -> web.Application:
        async def transaction(request: web.Request) -> web.Response:
            if request.headers.get("Authorization") != f"Bearer {KEYS['hs_token']}":
                return web.json_response({"errcode": "M_FORBIDDEN"}, status=403)
            txn = request.match_info["txn"]
            if txn not in self.seen:  # the server repeats a transaction until we have answered it
                self.seen.add(txn)
                for event in (await request.json()).get("events", []):
                    task = asyncio.create_task(self.on_event(event))
                    self.tasks.add(task)
                    task.add_done_callback(self._done)
            return web.json_response({})

        app = web.Application()
        app.router.add_put("/_matrix/app/v1/transactions/{txn}", transaction)
        return app

    def _done(self, task: asyncio.Task) -> None:
        self.tasks.discard(task)
        if not task.cancelled() and task.exception():
            log.error("Could not answer", exc_info=task.exception())


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    async with ClientSession(timeout=ClientTimeout(total=30)) as http:
        bot = Bot(http)
        runner = web.AppRunner(bot.app(), access_log=None)
        await runner.setup()
        await web.TCPSite(runner, os.getenv("BIND", "0.0.0.0"), 8000).start()
        await bot.setup()
        await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main())
