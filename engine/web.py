"""The office PC: a small password-protected web page with your mail, files, the employees, the company's figures, the calendar and what goes on behind the scenes.

It runs inside the bot (same event loop, same database), so there is nothing else to start. Without PC_PASSWORD it stays off."""
from __future__ import annotations

import hashlib
import hmac
import logging
import re
import secrets
import time
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote, urlsplit

from aiohttp import web

from .agenda import KEEP_DAYS
from .policy import clock
from .scenario import PLAYER

log = logging.getLogger("agentco.web")

PAGES = Path(__file__).parent / "pc"
FILES = {"/": "index.html", "/app.js": "app.js", "/style.css": "style.css", "/figtree.woff2": "figtree.woff2", "/figtree-ext.woff2": "figtree-ext.woff2"}
TYPES = {".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".woff2": "font/woff2"}
COOKIE = "office_pc"
STAY = 30 * 86400  # how long you stay logged in
MAX_WRONG, WRONG_WINDOW = 8, 600.0  # wrong passwords per address before it has to wait, and for how long
HEADERS = {
    "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


class OfficePC:
    def __init__(self, bot, password: str, host: str = "127.0.0.1", port: int = 8765, chat: str = ""):
        password = password.strip()
        if not password:
            raise ValueError("the office PC needs a password")
        self.bot = bot
        self.password = password
        self.host, self.port = host, port
        # Element, shown in the Chat window. Only its address may be framed, so it has to be a plain web address.
        url = urlsplit(chat.strip())
        ok = url.scheme in ("http", "https") and re.fullmatch(r"[A-Za-z0-9.\-]+(:\d+)?|\[[0-9A-Fa-f:]+\](:\d+)?", url.netloc)
        self.chat = chat.strip() if ok else ""
        self._headers = dict(HEADERS)
        if self.chat:
            self._headers["Content-Security-Policy"] += f"; frame-src {url.scheme}://{url.netloc}"
        elif chat.strip():
            log.warning("No Chat window: %r is not a web address", chat)
        self._wrong: dict[str, list[float]] = {}
        self._runner: web.AppRunner | None = None
        # The login cookie is signed with this. It is kept, so a restart doesn't log you out; a new password does.
        state = bot.offices[0].world.state
        if not (secret := state.get("web_secret")):
            state.put("web_secret", secret := secrets.token_hex(32))
        self._key = hashlib.sha256(f"{secret}:{password}".encode()).digest()

    # --- on and off ---------------------------------------------------------
    async def start(self) -> None:
        """A PC that can't start (the port is taken) must not keep the company closed."""
        self._runner = web.AppRunner(self.app(), access_log=None)
        await self._runner.setup()
        try:
            await web.TCPSite(self._runner, self.host, self.port).start()
        except OSError as e:
            log.error("The office PC could not start on %s:%s: %s", self.host, self.port, e)
            await self.stop()
            return
        for o in self.bot.offices:
            o.world.mail.open = True
        log.info("The office PC is on, port %s", self.port)

    async def stop(self) -> None:
        if self._runner:
            await self._runner.cleanup()
            self._runner = None

    def app(self) -> web.Application:
        app = web.Application(middlewares=[self._guard], client_max_size=64 * 1024)
        for path in FILES:
            app.router.add_get(path, self._page)
        app.router.add_post("/api/login", self._login)
        app.router.add_post("/api/logout", self._logout)
        app.router.add_get("/api/state", self._state)
        app.router.add_post("/api/mail", self._write)
        app.router.add_post("/api/mail/{id:[0-9]{1,15}}/{what:seen|delete}", self._mark)
        app.router.add_get("/api/mail/{id:[0-9]{1,15}}/file", self._file)
        app.router.add_get("/api/files/{place:chat|mail}/{id:[0-9]{1,15}}", self._any_file)
        app.router.add_get("/api/debug", self._calls)
        app.router.add_get("/api/debug/{id:[0-9]{1,15}}", self._call)
        app.router.add_post("/api/pause", self._pause)
        return app

    # --- who may in -----------------------------------------------------------
    def _sign(self, until: str) -> str:
        return hmac.new(self._key, until.encode(), hashlib.sha256).hexdigest()

    def _logged_in(self, request: web.Request) -> bool:
        until, _, sig = request.cookies.get(COOKIE, "").partition(".")
        return until.isascii() and until.isdigit() and len(until) < 15 and int(until) > time.time() and hmac.compare_digest(sig.encode(), self._sign(until).encode())

    @web.middleware
    async def _guard(self, request: web.Request, handler):
        try:
            if request.path.startswith("/api/"):
                if request.method == "POST" and request.content_type != "application/json":  # a form on another website can't send this
                    raise web.HTTPUnsupportedMediaType()
                if request.path != "/api/login" and not self._logged_in(request):
                    raise web.HTTPUnauthorized()
            response = await handler(request)
        except web.HTTPException as e:
            e.headers.update(self._headers)
            raise
        response.headers.update(self._headers)
        if request.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    async def _login(self, request: web.Request) -> web.Response:
        who, now = request.remote or "?", time.time()
        self._wrong = {k: kept for k, v in self._wrong.items() if (kept := [t for t in v if t > now - WRONG_WINDOW])}
        if len(self._wrong.get(who, [])) >= MAX_WRONG:
            return self._no("Too many wrong passwords. Wait ten minutes and try again.", 429)
        given = str((await self._json(request)).get("password") or "").strip()  # a space easily comes along when you copy it
        if not hmac.compare_digest(given.encode(), self.password.encode()):
            self._wrong.setdefault(who, []).append(now)
            return self._no("That password is not right.", 403)
        self._wrong.pop(who, None)
        until = str(int(now + STAY))
        response = web.json_response({"ok": True})
        response.set_cookie(COOKIE, f"{until}.{self._sign(until)}", max_age=STAY, httponly=True, samesite="Strict",
                            secure=request.secure or request.headers.get("X-Forwarded-Proto") == "https")
        return response

    async def _logout(self, request: web.Request) -> web.Response:
        response = web.json_response({"ok": True})
        response.del_cookie(COOKIE)
        return response

    # --- helpers ----------------------------------------------------------------
    @staticmethod
    def _no(text: str, status: int = 400) -> web.Response:
        return web.json_response({"error": text}, status=status)

    @staticmethod
    async def _json(request: web.Request) -> dict:
        try:
            d = await request.json()
        except ValueError:
            d = None
        if not isinstance(d, dict):
            raise web.HTTPBadRequest()
        return d

    def _world(self, request: web.Request):
        """The company asked for (?c=key), or the first one."""
        key = request.query.get("c")
        world = next((o.world for o in self.bot.offices if o.scenario.key == key), None if key else self.bot.offices[0].world)
        if world is None:
            raise web.HTTPNotFound()
        return world

    async def _page(self, request: web.Request) -> web.Response:
        f = PAGES / FILES[request.path]
        return web.Response(body=f.read_bytes(), content_type=TYPES[f.suffix], charset=None if f.suffix == ".woff2" else "utf-8", headers={"Cache-Control": "no-cache"})

    # --- what is on the screen -----------------------------------------------------
    async def _state(self, request: web.Request) -> web.Response:
        w = self._world(request)
        limits = w.s.stat_limits
        return web.json_response({
            "companies": [{"key": o.scenario.key, "name": o.scenario.company} for o in self.bot.offices],
            "chat": self.chat, "key": w.s.key, "company": w.s.company, "boss": w.s.player_full_name, "tz": getattr(w.tz, "key", "UTC"), "now": w.now(),
            "paused": w.paused, "notice": self._notice(w), "holiday": w.holiday_name(w.local_now().date()) or "",
            "stats": [{"name": k, "value": v, "max": limits[k][1] if k in limits and limits[k][0] == 0 and limits[k][1] <= 1000 else None} for k, v in w.state.stats().items()],
            "ongoing": w.story_lines(), "projects": w.projects.view(), "holidays": self._holidays(w),
            "out": [{"name": w.s.agent(i).name, "back": f"{datetime.fromtimestamp(w.absence(i)['until'], w.tz):%A}"} for i in sorted(w.absent_ids())],
            "people": [{"id": a.id, "name": a.name, "role": a.role} for a in w.s.agents],
            "calendar": self._calendar(w), "mails": w.mail.view(), "employees": self._employees(w),
            "files": [{"place": f["place"], "id": f["id"], "ts": f["ts"], "from": f["author"], "title": f["title"], "name": f["name"], "size": f["size"],
                       "outside": bool(f["outside"])} for f in w.state.files()],
            "groups": [{"id": f"group:{g}", "name": f"{g}@", "size": len(m)} for g, m in w.mail.groups().items()],
        })

    @staticmethod
    def _notice(w) -> str:
        if w.paused:
            return "The company is paused, so nobody answers. You can resume it from the start menu."
        return "Today's limit is reached. People answer again after midnight." if w.cap_reached() else ""

    @staticmethod
    def _employees(w) -> list[dict]:
        """What a boss would have on file. Who someone is inside (personality, memories, feelings) stays with them."""
        def channels(ids):
            return [c for c in ids if (ch := w.s.channel(c)) and not ch.private and not ch.agent]

        teams = w.s.settings.teams_enabled
        out = []
        for a in w.s.agents:
            r = w.state.person(a.id)
            presence, _, text = w.status_of(a.id)
            away = w.absence(a.id)
            hours = w.policy.hours_of(a.id)
            boss = w.s.agent(a.reports_to)
            out.append({
                "id": a.id, "name": a.name, "role": a.role, "manager": boss.name if boss else "You",
                "status": text or {"online": "At work", "away": "Away", "offline": "Not in"}[presence],
                "back": f"{datetime.fromtimestamp(away['until'], w.tz):%A}" if away else "",
                "salary": a.salary or None, "hired": r["hired_ts"] if r else None, "raised": r["last_raise_ts"] if r else None,
                "hours": [clock(h) for h in hours] if hours else None, "channels": channels(a.channels),
                "reports": [x.name for x in w.s.reports_of(a.id)],
                "team": w.teams.size(a) if teams else 0, "unnamed": w.teams.unnamed(a) if teams else 0, "team_about": a.team_about,
                "reviews": [{"ts": v["ts"], "rating": v["rating"], "strengths": v["strengths"], "improve": v["improve"]} for v in w.state.reviews(a.id, 3)],
                "proposals": [p["summary"] for p in w.state.pending_proposals() if p["agent_id"] == a.id],
                "mail": True,
            })
        for p in w.teams.all_staff() if teams else []:  # the named people on someone's team; they have no mail address
            m = w.teams.manager_of(p)
            out.append({"id": p.id, "name": p.name, "role": p.role, "manager": m.name, "salary": w.teams.pay(m) or None, "channels": channels(p.channels), "mail": False})
        return out

    @staticmethod
    def _calendar(w) -> list[dict]:
        """Every meeting that is on file, past ones too: the page shows them week by week."""
        if not w.cal.enabled:
            return []
        out = []
        for e in sorted(w.cal.entries(), key=lambda e: e.get("start", 0)):
            if e["kind"] != "event" or e["status"] == "cancelled":
                continue
            people = [a for a in (w.s.agent(i) for i in [e["agent"], *e["with"]]) if a]
            mine = bool((e.get("live") or {}).get("boss"))
            out.append({"id": e["id"], "title": e["title"].replace("@", ""), "start": e["start"], "end": e["end"], "mine": mine,
                        "ids": ([PLAYER] if mine else []) + [a.id for a in people], "who": (["You"] if mine else []) + [a.name for a in people]})
        return out

    @staticmethod
    def _holidays(w) -> dict[str, str]:
        today = w.local_now().date()
        days = (today + timedelta(days=i) for i in range(-KEEP_DAYS, 370))
        return {d.isoformat(): name for d in days if (name := w.holiday_name(d))}

    # --- behind the scenes: what the model was asked and what it said -------------------
    async def _calls(self, request: web.Request) -> web.Response:
        """`hidden`: you never saw it, or it held a note to the app that was taken out before you did."""
        return web.json_response({"calls": [
            {**{k: r[k] for k in ("id", "ts", "what", "who", "place", "error", "answer")}, "shown": bool(r["shown"]), "hidden": bool(not r["shown"] or r["notes"])}
            for r in self._world(request).state.calls()]})

    async def _call(self, request: web.Request) -> web.Response:
        if (r := self._world(request).state.call(int(request.match_info["id"]))) is None:
            raise web.HTTPNotFound()
        return web.json_response(dict(r))

    # --- what you can do ---------------------------------------------------------------
    async def _write(self, request: web.Request) -> web.Response:
        d, w = await self._json(request), self._world(request)
        reply_to = d.get("reply_to")
        if reply_to is not None and (not isinstance(reply_to, int) or not 0 < reply_to < 10**15):
            raise web.HTTPBadRequest()
        to, cc = d.get("to") or [], d.get("cc") or []
        to = [to] if isinstance(to, str) else to
        if not all(isinstance(x, list) and len(x) <= 50 and all(isinstance(i, str) for i in x) for x in (to, cc)):
            raise web.HTTPBadRequest()
        if not self.bot.is_ready():  # an answer can set things going in the chat
            return self._no("The office isn't connected to the chat yet. Try again in a moment.", 503)
        try:
            mid = w.mail.write(str(d.get("body") or ""), str(d.get("subject") or ""), to, reply_to, cc)
        except ValueError as e:
            return self._no(str(e))
        return web.json_response({"id": mid})

    async def _mark(self, request: web.Request) -> web.Response:
        w, mid = self._world(request), int(request.match_info["id"])
        if w.state.mail(mid) is None:
            raise web.HTTPNotFound()
        w.state.update_mail(mid, **({"seen": 1} if request.match_info["what"] == "seen" else {"deleted": 1}))
        return web.json_response({"ok": True})

    async def _file(self, request: web.Request) -> web.Response:
        return self._download(self._world(request).state.mail_file(int(request.match_info["id"])))

    async def _any_file(self, request: web.Request) -> web.Response:
        return self._download(self._world(request).state.file(request.match_info["place"], int(request.match_info["id"])))

    @staticmethod
    def _download(found: tuple[str, bytes] | None) -> web.Response:
        if found is None:
            raise web.HTTPNotFound()
        return web.Response(body=found[1], content_type="application/octet-stream", headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(found[0], safe='')}"})

    async def _pause(self, request: web.Request) -> web.Response:
        d, w = await self._json(request), self._world(request)
        if not isinstance(d.get("paused"), bool):
            raise web.HTTPBadRequest()
        w.set_paused(d["paused"])
        if not d["paused"]:
            w.mail.step()  # mails you wrote in the meantime
        return web.json_response({"ok": True})
