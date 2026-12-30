"""The office PC: a small password-protected web page with your mail, files, the employees, the company's figures, the calendar and what goes on behind the scenes.

It runs inside the bot (same event loop, same database), so there is nothing else to start. Without PC_PASSWORD it stays off."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import re
import secrets
import time
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote, urlsplit

from aiohttp import web

from .agenda import KEEP_DAYS
from .company_setup import SetupError
from .grid import can_grid, grid, picture
from .matrix_commands import overview
from .pages import as_pdf, can_show, page_png, page_sizes
from .policy import clock
from .reading import MAX_FILE, Unreadable, file_name, read_file
from .scenario import PLAYER
from .tasks import OPEN
from .works import contents, entry, is_page, media_type

log = logging.getLogger("agentco.web")

PAGES = Path(__file__).parent / "pc"
FILES = {"/": "index.html", "/app.js": "app.js", "/style.css": "style.css", "/favicon.svg": "favicon.svg", "/figtree.woff2": "figtree.woff2", "/figtree-ext.woff2": "figtree-ext.woff2"}
TYPES = {".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".woff2": "font/woff2", ".svg": "image/svg+xml"}
COOKIE = "office_pc"
STAY = 30 * 86400  # how long you stay logged in
MAX_WRONG, WRONG_WINDOW = 8, 600.0  # wrong passwords per address before it has to wait, and for how long
MAX_PEOPLE = 4  # colleagues in one meeting; with more, nobody gets a word in
HEADERS = {
    "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


class OfficePC:
    def __init__(self, bot, password: str, host: str = "127.0.0.1", port: int = 8765, chat: str = "", founder=None, options=None):
        password = password.strip()
        if not password:
            raise ValueError("the office PC needs a password")
        self.bot = bot
        self.founder = founder  # makes new companies (engine/founding.py)
        self.options = options  # what you can change in the Settings window (engine/options.py)
        self.password = password
        self.host, self.port = host, port
        # Element, shown in the Chat window. Only its address may be framed, so it has to be a plain web address.
        url = urlsplit(chat.strip())
        ok = url.scheme in ("http", "https") and re.fullmatch(r"[A-Za-z0-9.\-]+(:\d+)?|\[[0-9A-Fa-f:]+\](:\d+)?", url.netloc)
        self.chat = chat.strip() if ok else ""
        self._headers = dict(HEADERS)
        if self.chat:
            self._headers["Content-Security-Policy"] += f"; frame-src 'self' {url.scheme}://{url.netloc}"
        elif chat.strip():
            log.warning("No Chat window: %r is not a web address", chat)
        self._wrong: dict[str, list[float]] = {}
        self._opened: dict[tuple, dict[str, bytes]] = {}  # the last things made here that were opened, unpacked
        self._shown: dict[str, bytes] = {}  # the last files that were opened, as PDF
        self._runner: web.AppRunner | None = None
        # The login cookie is signed with this. It is kept, so a restart doesn't log you out; a new password does.
        state = bot.offices[0].world.state
        if not (secret := state.get("web_secret")):
            state.put("web_secret", secret := secrets.token_hex(32))
        self._secret = secret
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
        app.router.add_get("/api/files/{place:chat|mail}/{id:[0-9]{1,15}}/pages", self._pages)
        app.router.add_get("/api/files/{place:chat|mail}/{id:[0-9]{1,15}}/pages/{page:[0-9]{1,4}}", self._page_picture)
        app.router.add_post("/api/files/{place:chat|mail}/{id:[0-9]{1,15}}/{what:share|replace}", self._change_file)
        app.router.add_get("/api/files/{place:chat|mail}/{id:[0-9]{1,15}}/live", self._live)
        app.router.add_get("/made/{key}/{place:chat|mail}/{id:[0-9]{1,15}}/{until:[0-9]{1,12}}/{sig:[0-9a-f]{64}}/{path:.*}", self._made)
        app.router.add_post("/api/calendar", self._plan)
        app.router.add_post("/api/calendar/{id:(?:c|leave)[0-9]{1,15}}/delete", self._unplan)
        app.router.add_get("/api/calendar/{id:c[0-9]{1,20}}/notes", self._notes)
        app.router.add_get("/api/debug", self._calls)
        app.router.add_get("/api/debug/{id:[0-9]{1,15}}", self._call)
        app.router.add_post("/api/dm", self._open_dm)
        app.router.add_post("/api/pause", self._pause)
        app.router.add_post("/api/away", self._away)
        if self.options:
            app.router.add_get("/api/settings", self._settings)
            app.router.add_post("/api/settings", self._change_settings)
        if self.founder:
            app.router.add_get("/api/setup", self._setup)
            app.router.add_post("/api/setup/{what:begin|change|open|cancel}", self._set_up)
            app.router.add_post("/api/company/delete", self._delete_company)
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
        if not request.path.startswith("/made/"):  # those have stricter ones of their own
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
        live = w.works.places()
        answer = web.json_response({
            "companies": [{"key": o.scenario.key, "name": o.scenario.company} for o in self.bot.offices],
            "setup": self.founder.status if self.founder else None, "settings": self.options is not None,
            "commands": overview(w.s.agents) if getattr(self.bot, "typed_commands", False) else [],
            "chat": self.chat, "key": w.s.key, "company": w.s.company, "boss": w.s.player_full_name, "tz": getattr(w.tz, "key", "UTC"), "now": w.now(),
            "paused": w.paused, "notice": self._notice(w), "plans": w.cal.enabled, "holiday": w.holiday_name(w.local_now().date()) or "",
            "stats": [{"name": k, "value": v, "max": limits[k][1] if k in limits and limits[k][0] == 0 and limits[k][1] <= 1000 else None} for k, v in w.state.stats().items()],
            "ongoing": w.story_lines(), "projects": w.projects.view(), "holidays": self._holidays(w), "leave": w.leave.view(),
            "out": [{"name": w.s.agent(i).name, "back": w.back_day(w.absence(i)['until'])} for i in sorted(w.absent_ids())],
            "people": [{"id": a.id, "name": a.name, "role": a.role, "email": w.mail.email(a.id)} for a in w.s.agents],
            "email": w.mail.email("player"), "company_email": w.mail.company_email(),
            "away": w.away.view(), "can_away": w.s.settings.contacts_enabled, "days_off": w.leave.coming(),
            "contacts": w.contacts.view(), "press": w.contacts.press() if w.s.settings.contacts_enabled else [], "money": w.projects.money(),
            "calendar": self._calendar(w), "mails": w.mail.view(), "employees": self._employees(w), "tree": self._tree(w),
            "files": [{"place": f["place"], "id": f["id"], "ts": f["ts"], "from": f["author"] or w.s.player_full_name, "title": f["title"], "name": f["name"], "size": f["size"],
                       "live": (f["place"], f["id"]) in live, "outside": bool(f["outside"]), "root": f["root"], "shared": f["shared"],
                       "versions": [{**v, "by": v["by"] or w.s.player_full_name} for v in f["versions"]]} for f in w.state.files()],
            "sites": [{"address": j["address"], "title": j["title"], "place": j["place"], "id": j["file"], "ts": j["ended"], "by": a.name if (a := w.s.agent(j["who"])) else "A former colleague"}
                      for j in w.works.sites()],
            "groups": [{"id": f"group:{g}", "name": f"{g}@", "email": w.mail.email(f"group:{g}"), "size": len(m)} for g, m in w.mail.groups().items()],
        })
        answer.enable_compression()  # it is asked for every ten seconds, and full calendars are long
        return answer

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
                "id": a.id, "name": a.name, "role": a.role, "email": w.mail.email(a.id), "manager": boss.name if boss else "You",
                "status": text or {"online": "At work", "away": "Away", "offline": "Not in"}[presence],
                "back": w.back_day(away["until"]) if away else "",
                "salary": a.salary or None, "hired": r["hired_ts"] if r else None, "raised": r["last_raise_ts"] if r else None,
                "hours": [clock(h) for h in hours] if hours else None, "channels": channels(a.channels),
                "reports": [x.name for x in w.s.reports_of(a.id)],
                "pto": w.leave.file(a), "skills": (w.works.skills.text(a) or "Ordinary documents and tables only") if w.works.on and w.works.skills.of(a) is not None else "",
                "team": w.teams.size(a) if teams else 0, "unnamed": w.teams.unnamed(a) if teams else 0, "team_about": a.team_about,
                "reviews": [{"ts": v["ts"], "rating": v["rating"], "strengths": v["strengths"], "improve": v["improve"]} for v in w.state.reviews(a.id, 3)],
                "proposals": [p["summary"] for p in w.state.pending_proposals() if p["agent_id"] == a.id],
                "mail": True, "dm": not w.s.settings.dm_channels or w.s.channel(f"dm-{a.id}") is not None,
            })
        for p in w.teams.all_staff() if teams else []:  # the named people on someone's team; they have no mail address
            m = w.teams.manager_of(p)
            out.append({"id": p.id, "name": p.name, "role": p.role, "manager": m.name, "salary": w.teams.pay(m) or None, "channels": channels(p.channels), "mail": False})
        return out

    @staticmethod
    def _tree(w) -> list[dict]:
        """Who reports to whom, what everyone is working on and for whom. Whatever somebody has divided among others counts for them too."""
        tasks = [t for t in w.tasks.all() if t["status"] in OPEN] if w.tasks.on else []
        projects = w.projects.active()
        vacancies = w.hr.vac.open_ones() if w.hr.enabled else []
        offers = w.hr.offers.all() if w.hr.enabled else []
        teams = w.s.settings.teams_enabled

        def coming(aid: str | None) -> list[str]:
            """Positions that are open below this person (None: below you), and people about to start."""
            def under(i) -> bool:
                m = w.teams.lead(i)
                return (m.id if m else None) == aid
            out = [f"Looking for {n} x {v['role']}" if (n := v["count"] - v["filled"]) > 1 else f"Looking for: {v['role']}" for v in vacancies if v["count"] > v["filled"] and under(v["manager"])]
            for o in offers:
                p = w.hr.offers.person(o)
                if under(o["payload"].get("manager_id") or o["payload"].get("reports_to")):
                    out.append(f"{p['name']}, {p['role']}: " + (f"starts {w.hr.offers.day(o)}" if o["start"] else "has an offer"))
            return out

        def work(a) -> list[dict]:
            out = [{"kind": "project", "id": p["id"], "title": p["title"], "by": p["customer"] or "the company", "own": False, "status": "waiting" if p["ask"] else "active", "progress": round(p["progress"]),
                    "due": p["deadline"], "late": w.now() > p["deadline"], "last": p["last"], "problem": p["ask"]["question"] if p["ask"] else "", "shared": bool(p["team"])}
                   for p in projects if p["owner"] == a.id]
            for t in tasks:
                if t["owner"] == a.id:
                    out.append({"kind": "task", "id": t["id"], "title": t["title"], "by": "you" if t["by"] == PLAYER else w.tasks.name(t["by"]), "own": t["by"] == a.id, "status": t["status"],
                                "progress": round(t["progress"]), "due": t["due"], "late": bool(t["due"] and w.now() > t["due"]), "last": t["last"], "problem": t["problem"],
                                "shared": any(k["parent"] == t["id"] for k in tasks)})
            return out
        rows = [{"id": None, "coming": coming(None)}]
        for a in w.s.agents + (w.teams.all_staff() if teams else []):
            away = w.absence(a.id)
            rows.append({"id": a.id, "name": a.name, "role": a.role, "up": a.reports_to if w.s.agent(a.reports_to) else None, "out": w.back_day(away["until"]) if away else "",
                         "work": work(a), "coming": coming(a.id), "unnamed": w.teams.unnamed(a) if teams and w.s.agent(a.id) else 0})
        return rows

    @staticmethod
    def _calendar(w) -> list[dict]:
        """Every meeting that is on file, past ones too: the page shows them week by week."""
        if not w.cal.enabled:
            return []
        out = []
        for e in sorted(w.cal.entries() + w.everyday.view(), key=lambda e: e.get("start", 0)):
            if e["kind"] != "event" or e["status"] == "cancelled":
                continue
            people = [a for a in (w.s.agent(i) for i in [e["agent"], *e["with"]]) if a]
            mine = PLAYER in w.cal.attending(e)
            past = {k: e[k] for k in ("result", "action", "todo") if e.get(k)} if e["end"] <= w.now() or e["status"] == "done" else {}
            if e.get("notes") or e["status"] == "done" and e.get("live"):
                past["held"] = True  # the page asks for the notes when you open it
            out.append({**past, "id": e["id"], "title": e["title"].replace("@", ""), "start": e["start"], "end": e["end"], "mine": mine, "allday": bool(e.get("allday")), "yours": w.cal.yours(e),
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
        w = self._world(request)
        st = w.s.settings
        return web.json_response({
            "calls": [{**{k: r[k] for k in ("id", "ts", "what", "who", "place", "error", "answer")}, "shown": bool(r["shown"]), "idle": bool(r["idle"]), "hidden": bool(not r["shown"] or r["notes"])}
                      for r in w.state.calls()],
            "happened": [dict(r) for r in w.state.happened()], "tasks": w.tasks.view() if w.tasks.on else [],
            "used": w.calls_today(), "limit": st.daily_call_cap or 4 * st.daily_message_cap})

    async def _call(self, request: web.Request) -> web.Response:
        if (r := self._world(request).state.call(int(request.match_info["id"]))) is None:
            raise web.HTTPNotFound()
        return web.json_response(dict(r))

    # --- what you can do ---------------------------------------------------------------
    async def _write(self, request: web.Request) -> web.Response:
        d, w = await self._json(request.clone(client_max_size=MAX_FILE * 4 // 3 + 64 * 1024)), self._world(request)  # room for one attachment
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
            file = await self._attached(w, d["file"]) if d.get("file") else None
            mid = w.mail.write(str(d.get("body") or ""), str(d.get("subject") or ""), to, reply_to, cc, file)
        except ValueError as e:
            return self._no(str(e))
        return web.json_response({"id": mid})

    @staticmethod
    async def _attached(w, d) -> dict:
        """What you put on a mail: a new file (name and base64 data), or one from the Files window (place and id). Raises ValueError with words for the boss."""
        if not isinstance(d, dict):
            raise web.HTTPBadRequest()
        old = None
        if d.get("place") in ("chat", "mail") and isinstance(d.get("id"), int) and 0 < d["id"] < 10**15:
            if (found := w.state.file(d["place"], d["id"])) is None:
                raise ValueError("That file isn't there any more.")
            name, data = found
            old = w.state.paper_of(d["place"], d["id"])
            if old is not None and old["version"] != w.state.latest_paper(old["root"])["version"]:
                old = None  # an earlier version: that must not become the newest one again
        else:
            try:
                name, data = file_name(d.get("name")), base64.b64decode(str(d.get("data") or ""), validate=True)
            except ValueError:
                raise web.HTTPBadRequest() from None
        text, cut = await asyncio.to_thread(read_file, name, data)
        return {"name": name, "data": data, "text": text, "cut": cut, "old": old if old is not None and old["text"] == text else None}

    async def _plan(self, request: web.Request) -> web.Response:
        """Your own calendar entry: a new one, or a changed one (`id`). Times are in the company's time zone."""
        d, w = await self._json(request), self._world(request)
        ids, eid = d.get("people") or [], d.get("id")
        if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids) or not (eid is None or isinstance(eid, str)):
            raise web.HTTPBadRequest()
        allday = d.get("allday") is True
        try:
            day = datetime.strptime(str(d.get("date") or ""), "%Y-%m-%d")
            start, end = (day, day + timedelta(days=1)) if allday else (datetime.combine(day, datetime.strptime(str(d.get(k) or ""), "%H:%M").time()) for k in ("start", "end"))
        except (ValueError, OverflowError):
            return self._no("Fill in the day and the times.")
        if not allday and end == day:  # until midnight
            end += timedelta(days=1)
        people = [a for a in w.s.agents if a.id in ids]
        if len(people) != len(set(ids)):
            return self._no("Somebody you chose no longer works here.")
        if len(people) > MAX_PEOPLE:
            return self._no(f"Choose at most {MAX_PEOPLE} colleagues.")
        if people and not allday and not self.bot.is_ready():  # it may have to open in the chat right away
            return self._no("The office isn't connected to the chat yet. Try again in a moment.", 503)
        try:
            e = w.cal.plan(str(d.get("title") or ""), start.replace(tzinfo=w.tz), end.replace(tzinfo=w.tz), people, allday, eid)
        except ValueError as problem:
            return self._no(str(problem))
        busy = w.cal.busy(e)
        if e.get("live"):
            w.meetings.soon(e)
        return web.json_response({"id": e["id"], "busy": (["You"] if PLAYER in busy else []) + [a.name for a in w.s.agents if a.id in busy]})

    async def _notes(self, request: web.Request) -> web.Response:
        w = self._world(request)
        if (e := w.cal.entry(request.match_info["id"])) is None:
            return self._no("That meeting is no longer in the calendar.", 404)
        return web.json_response({"notes": w.meetings.notes(e)})

    async def _unplan(self, request: web.Request) -> web.Response:
        w, eid = self._world(request), request.match_info["id"]
        if not (w.leave.remove(int(eid[5:])) if eid.startswith("leave") else w.cal.remove(eid)):
            return self._no("That can't be removed any more.")
        return web.json_response({"ok": True})

    async def _mark(self, request: web.Request) -> web.Response:
        w, mid = self._world(request), int(request.match_info["id"])
        if w.state.mail(mid) is None:
            raise web.HTTPNotFound()
        w.state.update_mail(mid, **({"seen": 1} if request.match_info["what"] == "seen" else {"deleted": 1}))
        return web.json_response({"ok": True})

    async def _file(self, request: web.Request) -> web.Response:
        return self._download(self._world(request).state.mail_file(int(request.match_info["id"])))

    async def _any_file(self, request: web.Request) -> web.Response:
        state, place, fid = self._world(request).state, request.match_info["place"], int(request.match_info["id"])
        found, p = state.file(place, fid), state.paper_of(place, fid)
        if found and p and p["version"] < state.latest_paper(p["root"])["version"]:  # an earlier version must not be taken for the file as it is now
            stem, dot, ext = found[0].rpartition(".")
            found = (f"{stem or ext} (version {p['version']}){dot}{ext if stem else ''}", found[1])
        return self._download(found)

    # --- what was made here: a website simply opens (engine/works.py) ---------------------------
    # It is code nobody checked, so it runs in a sandbox: it isn't the office PC, has no login, and can fetch nothing but its own files. A sandboxed page sends no cookie, so
    # the address itself is the key: signed, for one file, for a day.
    def _made_sig(self, *what) -> str:
        return hmac.new(self._key, ("made\0" + "\0".join(map(str, what))).encode(), hashlib.sha256).hexdigest()

    async def _live(self, request: web.Request) -> web.Response:
        w, place, fid = self._world(request), request.match_info["place"], int(request.match_info["id"])
        if (place, fid) not in w.works.places() or (found := w.state.file(place, fid)) is None:
            raise web.HTTPNotFound()
        try:
            names = [n for n, _ in await asyncio.to_thread(contents, *found)]
        except (Unreadable, zipfile.BadZipFile):
            return self._no("This file can't be opened. Download it instead.")
        until = int(time.time()) + 86400
        return web.json_response({"base": f"/made/{quote(w.s.key, safe='')}/{place}/{fid}/{until}/{self._made_sig(w.s.key, place, fid, until)}/", "entry": entry(names), "files": names})

    async def _made(self, request: web.Request) -> web.Response:
        m = request.match_info
        key, place, fid, until = m["key"], m["place"], int(m["id"]), int(m["until"])
        w = next((o.world for o in self.bot.offices if o.world.s.key == key), None)
        if w is None or until < time.time() or not hmac.compare_digest(m["sig"], self._made_sig(key, place, fid, until)) or (place, fid) not in w.works.places():
            raise web.HTTPNotFound()
        if (got := self._opened.get((key, place, fid))) is None:
            try:
                got = dict(await asyncio.to_thread(contents, *w.state.file(place, fid)))
            except (TypeError, Unreadable, zipfile.BadZipFile):
                raise web.HTTPNotFound() from None
            self._opened[(key, place, fid)] = got
            while len(self._opened) > 4:
                self._opened.pop(next(iter(self._opened)))
        path = m["path"]
        if path not in got and (path == "" or path.endswith("/")):
            path += "index.html"
        if path not in got:
            raise web.HTTPNotFound()
        host = request.host if re.fullmatch(r"[A-Za-z0-9.\-]+(:\d+)?|\[[0-9A-Fa-f:]+\](:\d+)?", request.host or "") else "invalid.invalid"
        own = f"{host}{request.path[:request.path.index(m['sig']) + 65]}"
        kind, body = media_type(path), got[path]
        if is_page(path):  # the browser of the office PC can't look into a sandbox, so the page tells it where it is
            where = json.dumps(path).replace("<", "\\u003c")
            body += f"\n<script>if (parent !== window) parent.postMessage({{ madePage: {where} }}, '*');</script>".encode()
        return web.Response(body=body, content_type=kind, charset="utf-8" if kind.startswith("text/") or kind == "image/svg+xml" else None, headers={
            "Content-Security-Policy": f"sandbox allow-scripts allow-forms allow-modals allow-popups allow-pointer-lock allow-downloads; default-src {own} 'unsafe-inline' 'unsafe-eval' data: blob:; "
                                       "form-action 'none'; base-uri 'none'; frame-ancestors 'self'",
            "Access-Control-Allow-Origin": "*",  # a sandboxed page is a stranger to its own files; whoever has the address may read them anyway
            "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "Cache-Control": "private, no-cache"})

    async def _as_pdf(self, request: web.Request) -> tuple[str, bytes]:
        """(a mark that is different for every content, the file as PDF). Raises Unreadable."""
        found = self._world(request).state.file(request.match_info["place"], int(request.match_info["id"]))
        if found is None:
            raise web.HTTPNotFound()
        if not can_show(found[0]):
            raise Unreadable("This kind of file can't be shown here. Download it to open it on your own computer.")
        mark = hashlib.sha256(found[0].encode() + b"\0" + found[1]).hexdigest()[:16]
        if (pdf := self._shown.pop(mark, None)) is None:
            pdf = await asyncio.to_thread(as_pdf, *found)
        self._shown[mark] = pdf  # the last one used is the last to go
        while len(self._shown) > 6:
            self._shown.pop(next(iter(self._shown)))
        return mark, pdf

    async def _pages(self, request: web.Request) -> web.Response:
        """How many pages a file has and how big they are, for the document window. Of a spreadsheet: what is in it."""
        found = self._world(request).state.file(request.match_info["place"], int(request.match_info["id"]))
        try:
            if found and can_grid(found[0]):
                return web.json_response({"mark": hashlib.sha256(found[1]).hexdigest()[:16], **await asyncio.to_thread(grid, *found)})
            mark, pdf = await self._as_pdf(request)
            return web.json_response({"mark": mark, "pages": await asyncio.to_thread(page_sizes, pdf)})
        except Unreadable as e:
            return self._no(str(e))

    async def _page_picture(self, request: web.Request) -> web.Response:
        found = self._world(request).state.file(request.match_info["place"], int(request.match_info["id"]))
        if found and can_grid(found[0]):  # the logo on that tab
            if (png := await asyncio.to_thread(picture, found[1], int(request.match_info["page"]))) is None:
                raise web.HTTPNotFound()
            return web.Response(body=png, content_type="image/png", headers={"Cache-Control": "private, max-age=86400"})
        width = request.query.get("w", "")
        if not (width.isascii() and width.isdigit() and len(width) < 6):
            raise web.HTTPBadRequest()
        try:
            _, pdf = await self._as_pdf(request)
            png = await asyncio.to_thread(page_png, pdf, int(request.match_info["page"]), int(width))
        except (Unreadable, IndexError):
            raise web.HTTPNotFound() from None
        return web.Response(body=png, content_type="image/png", headers={"Cache-Control": "private, max-age=86400"})  # the address has the mark in it

    async def _change_file(self, request: web.Request) -> web.Response:
        """The shared drive: let the whole company in a file (or not any more), or put your own new version in its place."""
        w, what = self._world(request), request.match_info["what"]
        d = await self._json(request.clone(client_max_size=MAX_FILE * 4 // 3 + 64 * 1024) if what == "replace" else request)
        if (p := w.state.paper_of(request.match_info["place"], int(request.match_info["id"]))) is None:
            return self._no("Nobody can read that file, so it can't be shared or changed.")
        p = w.papers.latest(p["id"])
        if what == "share":
            if not isinstance(d.get("shared"), bool):
                raise web.HTTPBadRequest()
            w.state.update_paper(p["id"], shared=int(d["shared"]))
            return web.json_response({"ok": True})
        try:
            name, data = file_name(d.get("name")), base64.b64decode(str(d.get("data") or ""), validate=True)
        except ValueError:
            raise web.HTTPBadRequest() from None
        try:
            pid = await w.papers.replace(p, name, data)
        except ValueError as e:  # also Unreadable
            return self._no(str(e))
        w.schedule(w.papers.sum_up(pid))
        return web.json_response({"ok": True})

    @staticmethod
    def _download(found: tuple[str, bytes] | None) -> web.Response:
        if found is None:
            raise web.HTTPNotFound()
        return web.Response(body=found[1], content_type="application/octet-stream", headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(found[0], safe='')}"})

    async def _open_dm(self, request: web.Request) -> web.Response:
        d, w = await self._json(request), self._world(request)
        if (a := w.s.agent(str(d.get("person")))) is None:
            raise web.HTTPBadRequest()
        if not self.bot.is_ready():
            return self._no("The office isn't connected to the chat yet. Try again in a moment.", 503)
        text = await w.chans.open_dm(a)
        return web.json_response({"text": text}) if w.s.channel(f"dm-{a.id}") else self._no(text)

    async def _pause(self, request: web.Request) -> web.Response:
        d, w = await self._json(request), self._world(request)
        if not isinstance(d.get("paused"), bool):
            raise web.HTTPBadRequest()
        w.set_paused(d["paused"])
        if not d["paused"]:
            w.mail.step()  # mails you wrote in the meantime
        return web.json_response({"ok": True})

    async def _away(self, request: web.Request) -> web.Response:
        """Your automatic reply and who stands in, or (`on` is false) you are back."""
        d, w = await self._json(request), self._world(request)
        if not all(isinstance(d.get(k) or "", str) for k in ("start", "back", "text", "who")) or not isinstance(d.get("on"), bool):
            raise web.HTTPBadRequest()
        try:
            w.away.set(d.get("back") or "", d.get("text") or "", d.get("who") or "", d.get("decide") is True, d.get("start") or "") if d["on"] else w.away.off()
        except ValueError as e:
            return self._no(str(e))
        return web.json_response({"ok": True})

    # --- settings ------------------------------------------------------------------------------
    async def _settings(self, request: web.Request) -> web.Response:
        return web.json_response(self.options.view(self._world(request)))

    async def _change_settings(self, request: web.Request) -> web.Response:
        w = self._world(request)
        try:
            self.options.change(w, (await self._json(request)).get("changes"), [o.world for o in self.bot.offices])
        except ValueError as e:
            return self._no(str(e))
        return web.json_response(self.options.view(w))

    # --- a new company ---------------------------------------------------------------------
    async def _setup(self, request: web.Request) -> web.Response:
        return web.json_response(self.founder.view())

    async def _delete_company(self, request: web.Request) -> web.Response:
        """The company in ?c=, which has to be there: this must never fall back on the first one."""
        d, key = await self._json(request), request.query.get("c")
        if not key:
            raise web.HTTPBadRequest()
        try:
            left = await self.founder.delete(key, str(d.get("name") or ""))
        except SetupError as e:
            return self._no(str(e))
        finally:  # the first company keeps the secret of the login cookie, and that may be another one now
            self.bot.offices[0].world.state.put("web_secret", self._secret)
        return web.json_response({"ok": True, "left": left})

    async def _set_up(self, request: web.Request) -> web.Response:
        d, f, what = await self._json(request), self.founder, request.match_info["what"]
        try:
            if what == "begin":
                f.begin(d)
            elif what == "change":
                f.change(str(d.get("change") or ""))
            elif what == "open":
                f.open()
            else:
                f.cancel()
        except SetupError as e:
            return self._no(str(e))
        return web.json_response(f.view())
