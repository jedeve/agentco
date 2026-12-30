"""The gate: the only neighbour the workshop has.

It has two doors. The office uses one (OFFICE_PORT) to hand in a job. The workshop uses the other (SHOP_PORT) to talk to Claude, and to nothing else:
the gate puts the real token on those calls, so nothing in the workshop ever holds it. It only does so while a job is running."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import os

from aiohttp import ClientError, ClientSession, ClientTimeout, web

log = logging.getLogger("gate")
OFFICE_PORT, SHOP_PORT = 8091, 8092
ALLOWED = ("/v1/messages", "/v1/messages/count_tokens")
MAX_BODY = 64 * 1024 * 1024
DROP = {"host", "authorization", "x-api-key", "cookie", "connection", "keep-alive", "proxy-authorization", "proxy-connection", "te", "trailer", "transfer-encoding",
        "upgrade", "content-length", "accept-encoding"}
DROP_BACK = {"connection", "keep-alive", "transfer-encoding", "content-length", "content-encoding", "set-cookie"}


def shared_key(secret: str) -> str:
    """The office and the gate both know the Claude token, so they need no other password. The same words are in engine/works.py."""
    return hashlib.sha256(b"agentco workshop\0" + secret.encode()).hexdigest()


class Gate:
    def __init__(self, backend: str, secret: str, shop: str, upstream: str = "https://api.anthropic.com"):
        if not secret:
            raise SystemExit("The gate needs the same Claude token (or API key) as the company: fill it in in .env")
        self.api = backend == "api"
        self.secret, self.shop, self.upstream = secret, shop.rstrip("/"), upstream.rstrip("/")
        self.key = shared_key(secret)
        self.running = 0
        self.http: ClientSession | None = None

    async def _open(self, app):
        self.http = ClientSession(timeout=ClientTimeout(total=None, connect=20), auto_decompress=True)
        yield
        await self.http.close()

    # --- the office's door ------------------------------------------------------
    def office(self) -> web.Application:
        app = web.Application(client_max_size=MAX_BODY)
        app.cleanup_ctx.append(self._open)
        app.router.add_post("/run", self._run)
        return app

    async def _run(self, request: web.Request) -> web.Response:
        if not hmac.compare_digest(request.headers.get("X-Key", ""), self.key):
            raise web.HTTPForbidden()
        body = await request.read()
        self.running += 1
        try:
            async with self.http.post(f"{self.shop}/run", data=body, headers={"Content-Type": "application/json"}) as r:
                return web.Response(body=await r.read(), status=r.status, content_type="application/json")
        except ClientError as e:
            log.warning("The workshop can't be reached: %s", e)
            return web.json_response({"error": "The workshop can't be reached."}, status=502)
        finally:
            self.running -= 1

    # --- the workshop's door ------------------------------------------------------
    def claude(self) -> web.Application:
        app = web.Application(client_max_size=MAX_BODY)
        for path in ALLOWED:
            app.router.add_post(path, self._forward)
        return app

    async def _forward(self, request: web.Request) -> web.StreamResponse:
        if not self.running:
            raise web.HTTPForbidden(text="No job is running.")
        headers = {k: v for k, v in request.headers.items() if k.lower() not in DROP}
        headers |= {"x-api-key": self.secret} if self.api else {"Authorization": f"Bearer {self.secret}"}
        url = self.upstream + request.path + (f"?{request.query_string}" if request.query_string else "")
        try:
            async with self.http.post(url, data=await request.read(), headers=headers, allow_redirects=False) as r:
                out = web.StreamResponse(status=r.status, headers={k: v for k, v in r.headers.items() if k.lower() not in DROP_BACK})
                await out.prepare(request)
                async for chunk in r.content.iter_any():
                    await out.write(chunk)
                await out.write_eof()
                return out
        except ClientError as e:
            log.warning("Claude can't be reached: %s", e)
            raise web.HTTPBadGateway(text="Claude can't be reached.") from None


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    backend = os.getenv("LLM_BACKEND") or "claude-cli"
    secret = os.getenv("ANTHROPIC_API_KEY" if backend == "api" else "CLAUDE_CODE_OAUTH_TOKEN", "").strip()
    gate = Gate(backend, secret, os.getenv("SHOP_URL") or "http://workshop:8093")
    for app, port in ((gate.office(), OFFICE_PORT), (gate.claude(), SHOP_PORT)):
        # when the office hangs up (a job is called off), the workshop has to notice
        runner = web.AppRunner(app, access_log=None, handler_cancellation=True)
        await runner.setup()
        await web.TCPSite(runner, "0.0.0.0", port).start()
    log.info("The gate is open")
    await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main())
