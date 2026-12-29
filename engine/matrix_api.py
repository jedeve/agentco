"""The little of Matrix the bot needs, as an application service (https://spec.matrix.org/v1.18/application-service-api/):
calls to the server on behalf of any character, and the address the server delivers events to."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import uuid
from pathlib import Path
from urllib.parse import quote

from aiohttp import ClientError, ClientSession, ClientTimeout, web

log = logging.getLogger("agentco.matrix")


class MatrixError(Exception):
    def __init__(self, status: int, body: dict):
        super().__init__(f"{status} {body.get('errcode')} {body.get('error')}")
        self.status, self.errcode = status, body.get("errcode")


def load_keys(path: Path) -> dict:
    """The keys matrix/setup.py made."""
    try:
        keys = json.loads(Path(path).read_text())
        found = {k: keys[k] for k in ("as_token", "hs_token", "registration", "boss_password", "server_name")}
        return {**found, "element_url": keys.get("element_url", "")}  # for the Chat window in the office PC
    except (OSError, ValueError, KeyError) as e:
        raise SystemExit(f"Can't read the Matrix keys in {path} ({e}). Run: python3 matrix/setup.py")


def seg(text: str) -> str:
    """One part of a URL path (ids contain #, : and /)."""
    return quote(text, safe="")


class Matrix:
    def __init__(self, homeserver: str, keys: dict):
        self.homeserver, self.keys = homeserver.rstrip("/"), keys
        self.server = keys["server_name"]
        self.http: ClientSession | None = None
        self._runner: web.AppRunner | None = None
        self._seen: list[str] = []  # transactions already taken in
        self.on_event = None  # called with every event the server delivers

    def uid(self, localpart: str) -> str:
        return f"@{localpart}:{self.server}"

    async def connect(self) -> None:
        self.http = ClientSession(timeout=ClientTimeout(total=60))

    async def close(self) -> None:
        if self._runner:
            await self._runner.cleanup()
            self._runner = None
        if self.http:
            await self.http.close()

    async def request(self, method: str, path: str, body=None, as_user: str | None = None, params: dict | None = None,
                      data: bytes | None = None, content_type: str = "", raw: bool = False):
        headers = {"Authorization": f"Bearer {self.keys['as_token']}"}
        if content_type:
            headers["Content-Type"] = content_type
        params = dict(params or {})
        if as_user:
            params["user_id"] = as_user
        for _ in range(3):
            async with self.http.request(method, self.homeserver + path, json=body, data=data, headers=headers, params=params) as r:
                if r.status < 400:
                    return await r.read() if raw else await r.json(content_type=None)
                try:
                    answer = await r.json(content_type=None) or {}
                except ValueError:
                    answer = {}
                if r.status != 429:
                    raise MatrixError(r.status, answer)
            await asyncio.sleep(min(answer.get("retry_after_ms", 1000) / 1000, 30))
        raise MatrixError(429, answer)

    async def wait_for_server(self, seconds: int = 180) -> None:
        for _ in range(seconds):
            try:
                async with self.http.get(self.homeserver + "/_matrix/client/versions") as r:
                    if r.status == 200:
                        return
            except (ClientError, asyncio.TimeoutError):
                pass
            await asyncio.sleep(1)
        raise SystemExit(f"No answer from the Matrix server at {self.homeserver}")

    async def ensure_boss(self) -> None:
        """Your own account, with the password setup.py made. An existing one is left as it is."""
        async with self.http.get(self.homeserver + "/_synapse/admin/v1/register") as r:
            nonce = (await r.json())["nonce"]
        password = self.keys["boss_password"]
        mac = hmac.new(self.keys["registration"].encode(), "\0".join([nonce, "boss", password, "notadmin"]).encode(), hashlib.sha1)
        body = {"nonce": nonce, "username": "boss", "password": password, "admin": False, "mac": mac.hexdigest()}
        async with self.http.post(self.homeserver + "/_synapse/admin/v1/register", json=body) as r:
            answer = await r.json()
            if r.status != 200 and answer.get("errcode") != "M_USER_IN_USE":
                raise MatrixError(r.status, answer)

    async def register(self, localpart: str) -> None:
        try:
            await self.request("POST", "/_matrix/client/v3/register",
                               {"type": "m.login.application_service", "username": localpart, "inhibit_login": True})
        except MatrixError as e:
            if e.errcode != "M_USER_IN_USE":
                raise

    async def send(self, room: str, sender: str, content: dict, kind: str = "m.room.message") -> str:
        path = f"/_matrix/client/v3/rooms/{seg(room)}/send/{kind}/{uuid.uuid4().hex}"
        return (await self.request("PUT", path, content, as_user=sender))["event_id"]

    async def upload(self, sender: str, filename: str, data: bytes, mime: str) -> str:
        return (await self.request("POST", "/_matrix/media/v3/upload", as_user=sender, data=data, content_type=mime,
                                   params={"filename": filename}))["content_uri"]

    async def alias(self, alias: str) -> str | None:
        try:
            return (await self.request("GET", f"/_matrix/client/v3/directory/room/{seg(alias)}"))["room_id"]
        except MatrixError as e:
            if e.errcode == "M_NOT_FOUND":
                return None
            raise

    # --- what the server sends us -----------------------------------------------------------------
    def app(self) -> web.Application:
        async def transaction(request: web.Request) -> web.Response:
            given = request.headers.get("Authorization", "")
            if not hmac.compare_digest(given.encode(), f"Bearer {self.keys['hs_token']}".encode()):
                return web.json_response({"errcode": "M_FORBIDDEN"}, status=403)
            txn = request.match_info["txn"]
            if txn not in self._seen:  # the server repeats a transaction until we have answered it
                events = (await request.json()).get("events", [])
                self._seen = [*self._seen[-500:], txn]
                for event in events:
                    if self.on_event:
                        self.on_event(event)
            return web.json_response({})

        app = web.Application(client_max_size=16 * 1024 * 1024)
        app.router.add_put("/_matrix/app/v1/transactions/{txn}", transaction)
        return app

    async def listen(self, host: str, port: int) -> None:
        self._runner = web.AppRunner(self.app(), access_log=None)
        await self._runner.setup()
        await web.TCPSite(self._runner, host, port).start()
