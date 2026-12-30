"""The workshop: one job at a time, a Claude Code session with real tools makes files in an empty folder.

This runs in a container of its own without internet, passwords or any of the company's data (see docker-compose.yml). A job comes in through the gate with
everything it needs, and only the files in out/ go back. Afterwards the folder is thrown away."""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import shutil
import signal
import tempfile
from pathlib import Path, PurePosixPath

from aiohttp import web

log = logging.getLogger("workshop")
PORT = 8093
WORK = Path(os.getenv("WORK_DIR") or "/work")
CLAUDE_URL = os.getenv("CLAUDE_URL") or "http://gate:8092"
TOOLS = "Bash,Read,Write,Edit,Glob,Grep,WebSearch"
MAX_BODY = 64 * 1024 * 1024
MAX_OUT = 8 * 1024 * 1024  # bytes that go back, all files together
MAX_FILES = 300
MAX_MINUTES = 120
SKIP = {"node_modules", ".git", "__pycache__", ".venv"}


def safe(name) -> PurePosixPath | None:
    """A path inside the folder, or None."""
    p = PurePosixPath(str(name).replace("\\", "/"))
    parts = [x for x in p.parts if x not in ("", ".")]
    if not parts or p.is_absolute() or ".." in parts or any("\0" in x or len(x.encode()) > 200 for x in parts):
        return None
    return PurePosixPath(*parts)


def unpack(folder: Path, files) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for f in files or []:
        if (name := safe(f.get("name"))) is None:
            continue
        to = folder / name
        to.parent.mkdir(parents=True, exist_ok=True)
        to.write_bytes(base64.b64decode(f["data"]))


def collect(folder: Path) -> tuple[list[dict], str]:
    """(the files, what is wrong with them or "")."""
    out, total = [], 0
    for at, dirs, names in os.walk(folder):  # doesn't follow links
        dirs[:] = sorted(d for d in dirs if d not in SKIP and not Path(at, d).is_symlink())
        for n in sorted(names):
            p = Path(at, n)
            if p.is_symlink() or not p.is_file():
                continue
            total += p.stat().st_size
            if len(out) >= MAX_FILES or total > MAX_OUT:
                return [], f"The result is too big: at most {MAX_FILES} files and {MAX_OUT // 1024 // 1024} MB together."
            out.append({"name": p.relative_to(folder).as_posix(), "data": base64.b64encode(p.read_bytes()).decode()})
    return out, ""


def command(job: dict) -> list[str]:
    return ["claude", "-p", "--model", str(job["model"]), "--append-system-prompt", str(job["system"]), "--tools", TOOLS,
            "--permission-mode", "bypassPermissions",  # nobody is there to ask; the container is what keeps it in
            "--setting-sources", "user", "--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence", "--output-format", "json"]


def environment(home: Path) -> dict[str, str]:
    env = {k: os.environ[k] for k in ("PATH", "LANG", "TZ", "NODE_PATH", "CHROME") if k in os.environ}
    env |= {"HOME": str(home), "ANTHROPIC_BASE_URL": CLAUDE_URL, "DISABLE_AUTOUPDATER": "1", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            "API_TIMEOUT_MS": "600000"}
    # not a real one: the gate puts the token on
    return env | ({"ANTHROPIC_API_KEY": "at-the-gate"} if os.getenv("LLM_BACKEND") == "api" else {"CLAUDE_CODE_OAUTH_TOKEN": "at-the-gate"})


def end(proc) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)  # also whatever it started
    except ProcessLookupError:
        pass


def last_words(raw: str) -> tuple[str, str]:
    """(what the session said at the end, the error or "")."""
    for line in reversed(raw.strip().splitlines()):
        try:
            d = json.loads(line)
        except ValueError:
            continue
        for x in reversed(d if isinstance(d, list) else [d]):
            if isinstance(x, dict) and x.get("type") == "result":
                text = str(x.get("result") or "")
                return ("", text[:500] or str(x.get("subtype") or "it failed")) if x.get("is_error") else (text, "")
    return "", "the session ended without a result"


async def run(job: dict) -> dict:
    root = Path(tempfile.mkdtemp(prefix="job-", dir=WORK))
    try:
        here, home = root / "desk", root / "home"
        home.mkdir()
        unpack(here / "given", job.get("given"))
        unpack(here / "out", job.get("current"))
        proc = await asyncio.create_subprocess_exec(
            *command(job), cwd=here, env=environment(home), start_new_session=True,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        late, text, error = False, "", ""
        try:
            minutes = min(MAX_MINUTES, max(1, float(job.get("minutes") or 30)))
            out, err = await asyncio.wait_for(proc.communicate(str(job["prompt"]).encode()), minutes * 60)
            text, error = last_words(out.decode(errors="replace"))
            if error and err:
                log.warning("claude: %s", err.decode(errors="replace").strip()[-500:])
        except asyncio.TimeoutError:
            late, error = True, f"it was not finished after {minutes:.0f} minutes"
        finally:
            end(proc)
            await proc.wait()
        files, wrong = await asyncio.to_thread(collect, here / "out")
        shown = here / "preview.png"
        preview = base64.b64encode(shown.read_bytes()).decode() if shown.is_file() and not shown.is_symlink() and shown.stat().st_size < 4 * 1024 * 1024 else ""
        return {"text": text, "error": wrong or error, "late": late, "files": files, "preview": preview}
    finally:
        await asyncio.to_thread(shutil.rmtree, root, True)


def app() -> web.Application:
    one = asyncio.Semaphore(1)

    async def handle(request: web.Request) -> web.Response:
        job = await request.json()
        async with one:
            return web.json_response(await run(job))
    a = web.Application(client_max_size=MAX_BODY)
    a.router.add_post("/run", handle)
    return a


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    web.run_app(app(), port=PORT, access_log=None, handler_cancellation=True)
