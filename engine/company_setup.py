"""`make setup`: answer a few questions, get a new company.

The model invents the people and channels; code checks and repairs the result, and the normal scenario loader has the last word.
An existing company is never overwritten, and in .env only the settings you confirm are changed."""
from __future__ import annotations

import asyncio
import getpass
import json
import os
import shutil
import tempfile
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml
from dotenv import dotenv_values

from .language import is_english, rule
from .scenario import Agent, ScenarioError, Settings, load_scenario
from .sheets import slug

SYSTEM = "You design a fictional company for a workplace roleplay in a team chat. Output ONLY a JSON object, no prose."
MIN_PEOPLE, MAX_PEOPLE = 3, 10


class SetupError(Exception):
    pass


# --- .env -------------------------------------------------------------------------------------------------
def set_env(path: Path, key: str, value: str) -> None:
    """Change one line of .env and leave everything else exactly as it is."""
    value = " ".join(value.split())
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    hits = [i for i, line in enumerate(lines) if line.split("=", 1)[0].strip() == key and "=" in line]
    for i in hits:
        lines[i] = f"{key}={value}"
    if not hits:
        lines.append(f"{key}={value}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def valid_tz(v: str) -> bool:
    try:
        ZoneInfo(v)
        return True
    except Exception:
        return False


def is_id(v: str) -> bool:
    return v.isdigit() and 15 <= len(v) <= 21


def ask(question: str, default: str = "", check=None, hint: str = "That doesn't look right, try again.", required: bool = False, secret: bool = False) -> str:
    while True:
        prompt = f"{question}{f' [{default}]' if default else ''}: "
        v = (getpass.getpass(prompt) if secret else input(prompt)).strip() or default
        if not v and required:
            print("  This one is needed.")
        elif v and check and not check(v):
            print(f"  {hint}")
        else:
            return v


def ask_env(path: Path) -> dict:
    """Only asks for what .env doesn't have yet."""
    have = {k: v for k, v in dotenv_values(path).items() if v} if path.exists() else {}
    api = have.get("LLM_BACKEND", "claude-cli") == "api"
    questions = [
        ("DISCORD_TOKEN", "Discord bot token (hidden while you type)", None, "", True),
        ("DISCORD_GUILD_ID", "Discord server ID (right-click the server > Copy Server ID)", is_id, "That should be a long number.", False),
        ("OWNER_ID", "Your own Discord user ID (right-click yourself > Copy User ID). Without it, anyone in the server is the boss", is_id, "That should be a long number.", False),
        ("ANTHROPIC_API_KEY", "Anthropic API key (hidden)", None, "", True) if api
        else ("CLAUDE_CODE_OAUTH_TOKEN", "Claude token from `claude setup-token` (hidden)", None, "", True),
        ("TZ", "Your time zone, for work hours and holidays (like Europe/Amsterdam)", valid_tz, "I don't know that one. It looks like Europe/Amsterdam or America/New_York.", False),
    ]
    if have.get("CHAT", "").lower() == "matrix":  # matrix/setup.py makes its keys
        questions = [q for q in questions if q[0] not in ("DISCORD_TOKEN", "DISCORD_GUILD_ID", "OWNER_ID")]
    missing = [q for q in questions if not have.get(q[0])]
    if missing:
        print("\nA few settings are missing in .env. Press Enter to skip one.")
    for key, text, check, hint, secret in missing:
        if v := ask(text, check=check, hint=hint, secret=secret):
            set_env(path, key, v)
            have[key] = v
    return have


# --- the company ------------------------------------------------------------------------------------------
def taken_companies(folder: Path) -> tuple[set[str], set[str]]:
    keys, names = set(), set()
    for f in folder.glob("*/scenario.yaml"):
        keys.add(f.parent.name)
        try:
            names.add(str((yaml.safe_load(f.read_text(encoding="utf-8")) or {}).get("company", "")).strip().lower())
        except yaml.YAMLError:
            pass
    return keys, names


def company_key(name: str) -> str:
    return slug(name, "company").replace("-", "_")


def taken(root: Path, name: str) -> bool:
    """Also when only the saved history is left: a new company must not inherit somebody else's past."""
    keys, names = taken_companies(root / "scenarios")
    key = company_key(name)
    return name.lower() in names or key in keys or (root / "data" / f"{key}.db").exists()


# Companies started from the office PC. The bot can't change .env from its container, so it keeps its own list, next to SCENARIO.
def added_file(root: Path) -> Path:
    return root / "data" / "companies.txt"


def added(root: Path) -> list[str]:
    f = added_file(root)
    keys = [line.strip() for line in f.read_text(encoding="utf-8").splitlines()] if f.exists() else []
    return [k for k in keys if k and (root / "scenarios" / k / "scenario.yaml").exists()]


def remember_added(root: Path, key: str) -> None:
    f = added_file(root)
    f.parent.mkdir(exist_ok=True)
    f.write_text("\n".join([*added(root), key]) + "\n", encoding="utf-8")


# SCENARIO in .env may still name a company you deleted. These are skipped, as long as their folder is really gone.
def deleted_file(root: Path) -> Path:
    return root / "data" / "deleted.txt"


def without_deleted(root: Path, names: str) -> list[str]:
    """The companies in SCENARIO, except the ones deleted from the office PC."""
    f = deleted_file(root)
    gone = {line.strip() for line in f.read_text(encoding="utf-8").splitlines()} if f.exists() else set()
    keys = [k for k in (n.strip() for n in names.split(",")) if k]
    return [k for k in keys if k not in gone or (root / "scenarios" / k / "scenario.yaml").exists()]


def erase(root: Path, key: str) -> None:
    """Removes a company for good: its folder, its saved history and its place in the list."""
    f = deleted_file(root)
    gone = f.read_text(encoding="utf-8").split("\n") if f.exists() else []
    f.write_text("\n".join([*(k for k in gone if k and k != key), key]) + "\n", encoding="utf-8")
    if (rest := added(root)) and key in rest:
        added_file(root).write_text("".join(f"{k}\n" for k in rest if k != key), encoding="utf-8")
    shutil.rmtree(root / "scenarios" / key)
    for name in (f"{key}.db", f"{key}.db-journal", f"{key}.db-wal", f"{key}.db-shm"):
        (root / "data" / name).unlink(missing_ok=True)


def save(folder: Path, key: str, data: dict) -> None:
    (folder / key).mkdir(parents=True)  # fails rather than overwrite
    f = folder / key / "scenario.yaml"
    f.write_text(to_yaml(data), encoding="utf-8")
    if hasattr(os, "geteuid") and os.geteuid() == 0:  # in the container: whoever owns the folder must be able to edit it
        owner = folder.stat()
        for path in (f.parent, f):
            os.chown(path, owner.st_uid, owner.st_gid)


def check_answers(d: dict, root: Path) -> dict:
    """The answers from the office PC, held to the same rules as those typed into `make setup`."""
    a = {k: _line(d.get(k), limit) for k, limit in (("company", 60), ("about", 1000), ("language", 40), ("tone", 100), ("first", 40), ("last", 60), ("title", 60), ("wishes", 1000))}
    for key, what in (("company", "the name of the company"), ("about", "what the company does"), ("first", "your first name")):
        if not a[key]:
            raise SetupError(f"Fill in {what}.")
    if taken(root, a["company"]):
        raise SetupError("You already have a company with that name; pick another one.")
    if " " in a["first"]:
        raise SetupError("Only your first name; the last name has its own field.")
    people = d.get("people")
    if type(people) is not int or not MIN_PEOPLE <= people <= MAX_PEOPLE:
        raise SetupError(f"Choose between {MIN_PEOPLE} and {MAX_PEOPLE} people.")
    return a | {"people": people, "language": a["language"] or "English", "tone": a["tone"] or "realistic with some humour", "title": a["title"] or "Founder & CEO"}


def ask_company(folder: Path) -> dict:
    print("\nNow the company. You can answer in any language.")
    return {
        "company": ask("Company name", required=True, check=lambda v: not taken(folder.parent, v),
                       hint="You already have a company with that name; pick another one."),
        "about": ask("What does it do, and what is its situation? (a sentence or two)", required=True),
        "language": ask("Language everyone speaks", "English", check=lambda v: len(v) <= 40, hint="Just the name of the language, please."),
        "tone": ask("Mood (realistic, light and funny, absurd...)", "realistic with some humour"),
        "first": ask("Your first name (what people call you)", required=True, check=lambda v: len(v.split()) == 1, hint="Only your first name; the last name comes next."),
        "last": ask("Your last name (for documents; Enter to skip)"),
        "title": ask("Your title", "Founder & CEO"),
        "people": int(ask(f"How many people work directly with you? ({MIN_PEOPLE}-{MAX_PEOPLE})", "6",
                          check=lambda v: v.isdigit() and MIN_PEOPLE <= int(v) <= MAX_PEOPLE, hint=f"A number from {MIN_PEOPLE} to {MAX_PEOPLE}.")),
        "wishes": ask("Anything you want to see? (certain people, channels, conflicts; Enter to skip)"),
    }


def draft_prompt(a: dict, previous: dict | None = None, change: str = "") -> str:
    text = (
        f"Company: {a['company']}\nWhat it does: {a['about']}\nMood: {a['tone']}\n"
        f"The boss (a real person, NOT one of the people you invent): {a['first']}, {a['title']}\n"
        f"Wishes: {a['wishes'] or 'none'}\n\n"
        f"Invent exactly {a['people']} people, one of whom runs HR, and 3 to 5 channels. Give people different ages, backgrounds and "
        "temperaments, and goals that clash: people who agree about everything are boring. Unique first names, none of them "
        f"{a['first']}. Exactly one channel is social (off-topic talk only); the others each cover one clear work subject. At most two "
        "people lead a team of unnamed staff (team_size 2-10); for everyone else it is 0. Salaries are per year and realistic for the "
        "role. Never use real people or real companies.\n"
        'Output: {"tagline": "one sentence", "setting": "4-6 sentences: what the company does, its situation, its rivals, what daily '
        'work is about", "cash": 500000, "reputation": 0-100, "channels": [{"id": "short-name", "topic": "what is discussed there", '
        '"social": false}], "people": [{"name": "First Last", "role": "...", "hr": false, "reports_to": "boss, or the first name of '
        'a colleague", "salary": 50000, "channels": ["ids"], "personality": "3-4 sentences, ending with their goal", "voice": "how '
        'they write, one sentence", "quirks": ["two small habits"], "team_size": 0, "team_salary": 0, "team_about": ""}]}'
    )
    if previous:
        text += f"\n\nYour previous version:\n{json.dumps(previous, ensure_ascii=False)}\nMake a full new version with this changed, and keep the rest: {change}"
    return text


def _num(v, low: float, high: float, default: float) -> float:
    try:
        return max(low, min(high, float(v)))
    except (TypeError, ValueError):
        return default


def _line(v, limit: int) -> str:
    return " ".join(str(v or "").split())[:limit]


def build(a: dict, d: dict) -> dict:
    """The model's draft as scenario data. Small mistakes are repaired here; what can't be repaired raises SetupError."""
    if not isinstance(d, dict):
        raise SetupError("the answer was not a JSON object")
    channels: list[dict] = []
    for c in (d.get("channels") or [])[:6]:
        cid = slug(c.get("id") or "", "")[:30].strip("-")
        if cid and cid != "backchannel" and not cid.startswith("dm-") and cid not in {x["id"] for x in channels}:
            social = bool(c.get("social")) and not any(x["social"] for x in channels)
            channels.append({"id": cid, "topic": _line(c.get("topic"), 200) or cid, "weight": 1.5 if social else 1.0, "social": social})
    if not any(not c["social"] for c in channels):
        raise SetupError("there must be at least one work channel")
    if not any(c["social"] for c in channels):
        raise SetupError("one channel must be social")
    ids = [c["id"] for c in channels]
    social_id = next(c["id"] for c in channels if c["social"])

    people: list[dict] = []
    first_names: dict[str, str] = {}
    for p in (d.get("people") or [])[: a["people"]]:
        name, role, personality = _line(p.get("name"), 60), _line(p.get("role"), 60), _line(p.get("personality"), 900)
        if not (name and role and personality):
            raise SetupError("every person needs a name, a role and a personality")
        handle = Agent(id="x", name=name, role=role, personality="x", reports_to="player", channels=[]).handle
        pid = slug(handle, "")
        if not pid or pid == "player" or handle.lower() == a["first"].lower() or pid in first_names.values():
            raise SetupError(f"first names must be unique, in Latin letters and different from the boss's; '{name}' is not")
        first_names[handle.lower()] = pid
        size = int(_num(p.get("team_size"), 0, 12, 0))
        person = {
            "id": pid, "name": name, "role": role, "reports_to": _line(p.get("reports_to"), 60),
            "salary": round(_num(p.get("salary"), 10000, 1000000, 50000)),
            "channels": [c for c in ids if c in [slug(x, "") for x in (p.get("channels") or [])] or c == social_id],
            "personality": personality, "voice": _line(p.get("voice"), 250), "quirks": [q for q in (_line(x, 150) for x in (p.get("quirks") or [])[:3]) if q],
        }
        if p.get("hr") is True and not any(x.get("hr") for x in people):
            person["hr"] = True
        if size:
            person |= {"team_size": size, "team_salary": round(_num(p.get("team_salary"), 10000, 300000, 40000)), "team_about": _line(p.get("team_about"), 250)}
        people.append(person)
    if len(people) != a["people"]:
        raise SetupError(f"there must be exactly {a['people']} people")
    if not any(p.get("hr") for p in people):
        raise SetupError("exactly one person must have hr: true")

    for p in people:
        up = p["reports_to"].lower()
        p["reports_to"] = next((pid for h, pid in first_names.items() if up and pid != p["id"] and up.split()[0] in (h, pid)), "player")
    boss_of = {p["id"]: p["reports_to"] for p in people}
    for p in people:  # break reporting circles
        seen, cur = {p["id"]}, boss_of[p["id"]]
        while cur != "player":
            if cur in seen:
                p["reports_to"] = boss_of[p["id"]] = "player"
                break
            seen.add(cur)
            cur = boss_of[cur]
    work = [c["id"] for c in channels if not c["social"]]
    for p in people:
        if not set(p["channels"]) & set(work):
            p["channels"].insert(0, work[0])
    for cid in work:  # nobody talks in a channel with fewer than two people
        for p in people:
            if sum(cid in x["channels"] for x in people) >= 2:
                break
            if cid not in p["channels"]:
                p["channels"].insert(0, cid)

    yearly = sum(p["salary"] + p.get("team_size", 0) * p.get("team_salary", 0) for p in people)
    out = {"company": a["company"], "tagline": _line(d.get("tagline"), 200), "setting": _line(d.get("setting") or a["about"], 1500)}
    if not is_english(a["language"]):
        out["language"] = a["language"]
    out["player"] = {"name": a["first"], **({"last_name": a["last"]} if a["last"] else {}), "title": a["title"]}
    # At least a year of salaries in the bank, so that a new company can't be broke within days.
    out["stats"] = {"cash": round(max(yearly, _num(d.get("cash"), 0, 1e9, 0))), "morale": 70, "reputation": round(_num(d.get("reputation"), 5, 95, 50))}
    out["stat_limits"] = {"morale": [0, 100], "reputation": [0, 100], "cash": [-1000000, 1000000000]}
    return out | {"channels": channels, "agents": people, "settings": {"payroll_stat": "cash"}}


def to_yaml(data: dict) -> str:
    return (
        "# Made by the setup script. Edit anything you like, then run `make restart`. docs/GUIDE.md explains every field.\n"
        + yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=110)
    )


def check_loads(text: str) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "company" / "scenario.yaml"
        f.parent.mkdir()
        f.write_text(text, encoding="utf-8")
        try:
            load_scenario(f)
        except ScenarioError as e:
            raise SetupError(str(e)) from e


async def draft(llm, a: dict, previous: dict | None = None, change: str = "") -> tuple[dict, dict]:
    """(the model's draft, scenario data). One more try when the first draft can't be used."""
    prompt, problem = draft_prompt(a, previous, change), ""
    for _ in range(2):
        extra = f"\n\nA first attempt was rejected: {problem}. Avoid that." if problem else ""
        raw = await llm.complete(Settings().main_model, SYSTEM + rule(a["language"]), prompt + extra, 8000)
        try:
            d = json.loads(raw[raw.index("{") : raw.rindex("}") + 1])
            data = build(a, d)
            check_loads(to_yaml(data))
            return d, data
        except (ValueError, AttributeError, TypeError) as e:
            problem = f"not usable JSON ({_line(e, 100)})"
        except SetupError as e:
            problem = str(e)
    raise SetupError(f"the model's proposal could not be used: {problem}")


def summary(data: dict) -> str:
    names = {p["id"]: p["name"] for p in data["agents"]} | {"player": "you"}
    lines = [f"\n=== {data['company']} ===", data["tagline"], "", data["setting"], "", "People:"]
    for p in data["agents"]:
        team = f", team of {p['team_size']}" if p.get("team_size") else ""
        lines.append(f"  {p['name']}, {p['role']} (reports to {names[p['reports_to']]}{team}{', HR' if p.get('hr') else ''})\n      {p['personality']}")
    lines += ["", "Channels:"] + [f"  #{c['id']}: {c['topic']}{' (social)' if c['social'] else ''}" for c in data["channels"]]
    return "\n".join(lines + ["", f"Cash to start with: {data['stats']['cash']:,}"])


def run(root: Path, llm_factory=None) -> int:
    env, folder = root / ".env", root / "scenarios"
    try:
        print("Let's set up a company. Ctrl+C stops at any moment; the company is only saved at the end.")
        have = ask_env(env)
        for key in ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY"):
            if have.get(key):
                os.environ[key] = have[key]
        a = ask_company(folder)
        if llm_factory:
            llm = llm_factory()
        else:
            from .llm import make_llm

            llm = make_llm(have.get("LLM_BACKEND", "claude-cli"), have.get("ANTHROPIC_API_KEY"))
            if hasattr(llm, "timeout"):
                llm.timeout = 400  # much longer than a chat message
        raw = data = None
        change = ""
        while True:
            print("\nInventing your company, this can take a few minutes..." if data is None else "\nChanging it...")
            try:
                raw, data = asyncio.run(draft(llm, a, raw, change))
            except Exception as e:  # no login, no network, limit reached, unusable answer
                print(f"That didn't work: {e}")
                if ask("Try again? (y/n)", "y").lower().startswith("n"):
                    print("Stopped. No company was saved.")
                    return 1
                continue
            print(summary(data))
            change = ask("\nPress Enter to save it, type what you want changed, or q to stop")
            if change.lower() in ("q", "quit"):
                print("Stopped. No company was saved.")
                return 1
            if change.lower() in ("", "y", "yes", "ok"):
                break
        key = company_key(a["company"])
        save(folder, key, data)
        print(f"\nSaved scenarios/{key}/scenario.yaml")
        current = [k for k in (n.strip() for n in have.get("SCENARIO", "").split(",")) if k and (folder / k / "scenario.yaml").exists()]
        current = list(dict.fromkeys([*current, *added(root)]))
        choice = "instead"
        if current:
            # Next to a company you have really been running; the untouched example in a fresh .env is simply replaced.
            played = any((root / "data" / f"{k}.db").exists() for k in current)
            choice = ask(f"{', '.join(current)} is active now. Run the new one next to it, instead of it, or not yet? (next/instead/no)",
                         "next" if played else "instead", check=lambda v: v.lower() in ("next", "instead", "no"), hint="Type next, instead or no.").lower()
        if choice == "no":
            print(f"To use it later: add {key} to SCENARIO in .env, then run `make start`.")
        else:
            set_env(env, "SCENARIO", ",".join([*current, key] if choice == "next" else [key]))
            added_file(root).unlink(missing_ok=True)  # .env has the whole list now
            print("Now run `make start`.")
        return 0
    except (KeyboardInterrupt, EOFError):
        print("\nStopped.")
        return 1
