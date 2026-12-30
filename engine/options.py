"""The Settings window of the office PC: limits and other choices you can change without editing a file.

The order is: scenario.yaml, then .env, then what you chose here. Only what differs from the files is kept, in data/settings.json, so a setting
you put back follows the files again. Changes count at once, without a restart. What you agree with HR (engine/policy.py) is shown here as well, and the
last word counts: HR changes what you see here, and what you change here replaces what you agreed. Tokens, passwords and the kind of chat stay in .env: the page never sees them."""
from __future__ import annotations

import json
import logging
import math
import os
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from .policy import MAX_RULES, RULE_CHARS

log = logging.getLogger("agentco.options")

ALL = "*"  # the settings that count for every company
MODELS = [["claude-haiku-5-5", "Haiku 5.5"], ["claude-sonnet-5-5", "Sonnet 5.5"], ["claude-opus-5-5", "Opus 5.5"], ["claude-fable-5-2", "Fable 5.2"]]
MAX_FEEDS = 20


@dataclass(frozen=True)
class Option:
    name: str  # as in Settings (engine/scenario.py), or on the scenario itself
    group: str
    label: str
    kind: str = "number"  # number | whole | switch | choice | hours | text | lines
    low: float = 0
    high: float = 0
    hint: str = ""
    shared: bool = False  # one value for all companies
    scale: float = 1  # what is shown times this is what is kept
    choices: tuple = ()
    needed: bool = False
    agreed: bool = False  # kept with the company policies (engine/policy.py), not in settings.json


def _o(group: str, *options: tuple, shared: bool = False) -> list[Option]:
    return [Option(name, group, label, kind, **{"shared": shared, **more}) for name, label, kind, more in options]


OPTIONS = [
    *_o("Limits",
        ("daily_message_cap", "Messages a day", "whole", dict(low=1, high=5000, hint="When this is reached, everybody is quiet until midnight.")),
        ("daily_call_cap", "Calls to Claude a day", "whole", dict(high=50000, hint="Also counts calls that never become a message. 0 = four times the messages.")),
        ("max_works_per_day", "Big jobs a day", "whole", dict(high=100, hint="Websites, posters, research. One job uses far more than a chat message.")),
        ("work_minutes", "Longest time for one big job (minutes)", "whole", dict(low=5, high=110)),
        ("work_model", "Model for big jobs", "choice", dict(choices=(("", "The main model of the company"), *map(tuple, MODELS)))),
        shared=True),
    *_o("Place and time",
        ("timezone", "Time zone", "text", dict(high=60, hint="Like Europe/Amsterdam. Empty = the one in .env.")),
        ("country", "Country for public holidays", "text", dict(high=2, hint="Two letters, like NL or US. Empty = the country of the time zone.")),
        ("holidays_enabled", "Closed on public holidays", "switch", {}),
        shared=True),
    *_o("You and the company",
        ("player_name", "Your first name", "text", dict(high=40, needed=True, hint="What everyone calls you.")),
        ("player_last_name", "Your last name", "text", dict(high=60, hint="Only used in documents and mail.")),
        ("player_title", "Your title", "text", dict(high=60, needed=True)),
        ("language", "Language everyone writes in", "text", dict(high=40, hint="Empty = English.")),
        ("work_hours", "Working hours", "hours", dict(hint="When everybody is in.")),
        ("flex_hours", "Earliest start and latest end", "hours", dict(agreed=True, hint="Wider than the working hours = everybody has hours of their own around them.")),
        ("rules", "House rules", "lines", dict(high=MAX_RULES, agreed=True, hint="Everybody is told these. One on each line; you can also agree them with HR."))),
    *_o("Chat",
        ("chatter_interval_seconds", "Minutes between two moments of small talk", "number", dict(low=0.5, high=240, scale=60, hint="Longer is quieter, and uses less.")),
        ("max_agent_streak", "Messages in a row without you", "whole", dict(low=1, high=50, hint="Then small talk in that channel waits until you say something.")),
        ("human_latency", "People take a moment before they answer", "switch", {}),
        ("latency_scale", "How long that moment is", "choice", dict(choices=((0.5, "Short"), (1.0, "Normal"), (2.0, "Long")))),
        ("reactions_enabled", "Emoji reactions", "switch", {}),
        ("links_enabled", "Links and pictures", "switch", {}),
        ("rituals_enabled", "Regular things in a channel, like a weekly question", "switch", {})),
    *_o("Mail and people from outside",
        ("mail_enabled", "Colleagues mail you by themselves", "switch", {}),
        ("max_mails_per_day", "Mails a day they start themselves", "whole", dict(high=50)),
        ("contacts_enabled", "People from outside, such as customers and reporters", "switch", {}),
        ("max_contacts", "How many of them at a time", "whole", dict(low=1, high=30)),
        ("contact_mails_per_day", "Mails a day that they start", "whole", dict(high=30))),
    *_o("Work",
        ("projects_enabled", "Projects", "switch", {}),
        ("max_projects", "Projects at a time", "whole", dict(low=1, high=10, hint="You can always ask for a few more.")),
        ("project_decide_hours", "Hours they wait for your decision", "number", dict(low=1, high=336, hint="After that they choose themselves.")),
        ("tasks_enabled", "Supervisors divide work among their people", "switch", {}),
        ("max_tasks", "Pieces of work at a time", "whole", dict(low=1, high=50)),
        ("meetings_enabled", "Meetings are really held", "switch", {}),
        ("meetings", "How often there are meetings", "choice", dict(agreed=True, choices=(("fewer", "Less often"), ("normal", "Normal"), ("more", "More often")))),
        ("max_own_meetings", "Meetings a day they call themselves", "whole", dict(high=20)),
        ("everyday_enabled", "Everyday work in the calendars", "switch", {}),
        ("everyday_results", "Everyday meetings have an outcome", "switch", dict(hint="Such as stand-ups and one-on-ones. At most one AI call an hour, for all of them together.")),
        ("works_enabled", "Big jobs, such as websites and posters", "switch", {}),
        ("work_time", "How long people take for a big job", "choice", dict(choices=((0.0, "No time at all"), (0.5, "Short"), (1.0, "Normal"), (2.0, "Long")), hint="Normal: a poster an hour and a half, a website three hours."))),
    *_o("Staff",
        ("max_staff", "Most people in the company", "whole", dict(low=1, high=60, hint="Hiring stops here. People on a supervisor's team are not counted.")),
        ("supervisors_decide", "Supervisors hire and fire on their own team", "switch", dict(hint="Off = they ask you.")),
        ("vacancy_days", "Days a vacancy stays open", "number", dict(low=0.5, high=30)),
        ("review_interval_days", "Days between two reviews of a person", "whole", dict(low=1, high=365)),
        ("pto_enabled", "People take days off", "switch", {}),
        ("pto_days", "Days off a year for each person", "whole", dict(high=60)),
        ("max_absent", "People sick at the same time", "whole", dict(high=10, hint="0 = nobody gets sick."))),
    *_o("Life at the office",
        ("social_enabled", "Friendships, irritations and running jokes", "switch", {}),
        ("private_talks_enabled", "Private talks you don't see", "switch", {}),
        ("max_active_storylines", "Storylines at a time", "whole", dict(high=5, hint="0 = no new ones."))),
    *_o("News",
        ("news_defaults", "General world news", "switch", {}),
        ("channel_news", "New channels follow news on their subject", "switch", {}),
        ("news_feeds", "News feeds of this company", "lines", dict(high=MAX_FEEDS, hint="Web addresses of RSS or Atom feeds, one on each line."))),
    *_o("Models",
        ("main_model", "Answers to you", "choice", dict(choices=tuple(map(tuple, MODELS)))),
        ("chatter_model", "Talk among themselves", "choice", dict(choices=tuple(map(tuple, MODELS)), hint="This is most of the calls.")),
        ("check_model", "Keeping memories in order", "choice", dict(choices=tuple(map(tuple, MODELS))))),
]
BY_NAME = {o.name: o for o in OPTIONS}
OF_PLACE = {"timezone", "country", "holidays_enabled"}
OF_POLICY = {"work_hours": "hours", "flex_hours": "hours", "chatter_interval_seconds": "chat", "meetings": "meetings", "rules": "rules"}  # what you can agree with HR


def _hour(text) -> float:
    m = re.fullmatch(r"(\d{1,2}):([0-5]\d)", str(text).strip())
    if not m or int(m[1]) > 23:
        raise ValueError
    return int(m[1]) + int(m[2]) / 60


def _clock(h: float) -> str:
    m = min(round(h * 60), 23 * 60 + 59)  # a time field knows no 24:00
    return f"{m // 60:02d}:{m % 60:02d}"


def shown(o: Option, value):
    """As the page shows it."""
    if o.kind == "hours":
        return [_clock(h) for h in value]
    if o.kind == "lines":
        return "\n".join(value)
    if o.kind in ("number", "whole"):
        v = round(value / o.scale, 3)
        return int(v) if v == int(v) else v
    return value


def clean(o: Option, given):
    """What the page sent (or settings.json holds), as the engine wants it. Raises ValueError with words for the boss."""
    if o.kind == "switch":
        if not isinstance(given, bool):
            raise ValueError(f"{o.label}: choose on or off.")
        return given
    if o.kind in ("number", "whole"):
        if isinstance(given, bool) or not isinstance(given, (int, float)) or not math.isfinite(given) or not o.low <= given <= o.high or o.kind == "whole" and given != int(given):
            raise ValueError(f"{o.label}: fill in a {'whole ' if o.kind == 'whole' else ''}number from {o.low:g} to {o.high:g}.")
        return int(given) if o.kind == "whole" else float(given * o.scale)
    if o.kind == "choice":
        for value, _ in o.choices:
            if type(given) in (int, float) and type(value) is float and given == value or type(given) is type(value) and given == value:
                return value
        raise ValueError(f"{o.label}: choose one from the list.")
    if o.kind == "hours":
        try:
            lo, hi = (_hour(x) for x in given)
        except (TypeError, ValueError):
            raise ValueError(f"{o.label}: fill in two times.") from None
        if hi - lo < 2:
            raise ValueError(f"{o.label}: the day has to last at least two hours, and end before midnight.")
        return (lo, hi)
    if not isinstance(given, str):
        raise ValueError(f"{o.label}: fill in some text.")
    if o.kind == "lines":
        lines = list(dict.fromkeys(" ".join(x.split()) if o.name == "rules" else x.strip() for x in given.splitlines() if x.strip()))
        if len(lines) > o.high:
            raise ValueError(f"{o.label}: at most {o.high:g}.")
        if o.name == "rules":
            if (long := next((x for x in lines if len(x) > RULE_CHARS), None)):
                raise ValueError(f"{o.label}: at most {RULE_CHARS} letters for one rule. This one is too long: {long[:60]}...")
            return lines
        for x in lines:
            try:
                ok = urlsplit(x).scheme in ("http", "https") and urlsplit(x).hostname
            except ValueError:
                ok = False
            if not ok or len(x) > 500 or re.search(r"\s", x):
                raise ValueError(f"{o.label}: this is not a web address: {x[:80]}")
        return lines
    text = " ".join(given.split())
    if len(text) > o.high or o.needed and not text:
        raise ValueError(f"{o.label}: fill in at most {o.high:g} letters." if text else f"{o.label}: this one is needed.")
    if o.name == "player_name" and " " in text:
        raise ValueError(f"{o.label}: only your first name.")
    if o.name == "timezone" and text:
        try:
            ZoneInfo(text)
        except Exception:
            raise ValueError(f"{o.label}: I don't know {text}. It looks like Europe/Amsterdam or America/New_York.") from None
    if o.name == "country" and text:
        import holidays

        text = text.upper()
        if text not in holidays.list_supported_countries():
            raise ValueError(f"{o.label}: there is no holiday calendar for {text}. Use two letters, like NL or US.")
    return text


class Options:
    def __init__(self, root: Path, env=lambda scenario: None):
        self.file = Path(root) / "data" / "settings.json"
        self.env = env  # applies .env to a scenario
        self.files: dict[str, dict] = {}  # company -> what scenario.yaml and .env say
        self.chosen = self._read()

    # --- on file ------------------------------------------------------------------------------------------
    def _read(self) -> dict[str, dict]:
        """Whatever makes no sense (any more) is skipped: a bad line must not keep the company closed."""
        try:
            d = json.loads(self.file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as e:
            log.warning("Can't read %s, so the settings are those of the files: %s", self.file, e)
            return {}
        out: dict[str, dict] = {}
        for key, values in (d.items() if isinstance(d, dict) else ()):
            for name, value in (values.items() if isinstance(values, dict) else ()):
                try:
                    o = BY_NAME[name]
                    if o.agreed or o.shared != (key == ALL):
                        raise ValueError("in the wrong place")
                    clean(o, value)
                    out.setdefault(key, {})[name] = value
                except (KeyError, ValueError) as e:
                    log.warning("Skipped the setting %s of %s: %s", name, key, e)
        return out

    def _write(self, chosen: dict[str, dict]) -> None:
        text = json.dumps({k: v for k, v in chosen.items() if v}, indent=2, ensure_ascii=False) + "\n"
        try:
            self.file.parent.mkdir(exist_ok=True)
            tmp = self.file.with_suffix(".tmp")
            tmp.write_text(text, encoding="utf-8")
            os.replace(tmp, self.file)
        except OSError as e:
            log.error("Could not save the settings: %s", e)
            raise ValueError("The settings could not be saved: the data folder can't be written to.") from None

    def forget(self, key: str) -> None:
        """The company is deleted: a later one with the same name starts clean."""
        self.files.pop(key, None)
        if key in self.chosen:
            left = {k: v for k, v in self.chosen.items() if k != key}
            self._write(left)
            self.chosen = left

    # --- into the companies ---------------------------------------------------------------------------------
    @staticmethod
    def _home(scenario, name: str):
        return scenario.settings if hasattr(scenario.settings, name) else scenario

    def tune(self, scenario) -> None:
        """Before a company opens: .env, and then your choices."""
        self.env(scenario)
        self.files[scenario.key] = {o.name: getattr(self._home(scenario, o.name), o.name) for o in OPTIONS if not o.agreed}
        self._set(scenario)

    def _set(self, scenario) -> None:
        mine = {**self.chosen.get(ALL, {}), **self.chosen.get(scenario.key, {})}
        for name, value in self.files[scenario.key].items():
            setattr(self._home(scenario, name), name, clean(BY_NAME[name], mine[name]) if name in mine else value)

    # --- the page ---------------------------------------------------------------------------------------------
    @staticmethod
    def _agreed(w) -> dict:
        """What counts now for everything you can agree with HR."""
        st, p = w.s.settings, w.policy.get()
        return {"work_hours": st.work_hours, "chatter_interval_seconds": st.chatter_interval_seconds, "meetings": p.get("meetings", "normal"),
                "flex_hours": tuple(p["hours"]["span"]) if p.get("hours") else st.work_hours, "rules": [r["text"] for r in p.get("rules", [])]}

    def _usual(self, w, o: Option):
        """What "back" goes back to: the files, or for what is only agreed: nothing agreed."""
        if o.agreed:
            return shown(o, {"flex_hours": w.s.settings.work_hours, "meetings": "normal", "rules": []}[o.name])
        return shown(o, self.files[w.s.key][o.name])

    def view(self, w) -> dict:
        key = w.s.key
        now, policy, groups = self._agreed(w), w.policy.get(), {}
        for o in OPTIONS:
            mine = self.chosen.get(ALL if o.shared else key, {})
            usual = self._usual(w, o)
            value = shown(o, now[o.name]) if o.name in now else mine.get(o.name, usual)
            choices = [list(c) for c in o.choices]
            if o.kind == "choice" and usual not in [c[0] for c in choices]:
                choices.append([usual, str(usual)])  # something else in the files stays possible
            agreed = OF_POLICY.get(o.name)
            groups.setdefault((o.group, o.shared), []).append({
                "name": o.name, "label": o.label, "hint": o.hint, "kind": o.kind, "low": o.low, "high": o.high, "needed": o.needed, "choices": choices,
                "value": value, "usual": usual, "changed": value != usual,
                "note": "Agreed with HR; you can change it here." if agreed and not o.agreed and policy.get(agreed, "normal") != "normal" else ""})
        st = w.s.settings
        return {
            "groups": [{"name": name, "shared": shared, "options": options} for (name, shared), options in groups.items()],
            "used": {"messages": sum(x.messages_today() for x in w.sharing), "message_cap": st.daily_message_cap,
                     "calls": sum(x.calls_today() for x in w.sharing), "call_cap": st.daily_call_cap or 4 * st.daily_message_cap}}

    def _policy(self, w, new: dict) -> dict | None:
        """The company policies after these changes: what you fill in here replaces what you agreed. None = they stay as they are."""
        if not new:
            return None
        p, now = w.policy.get(), self._agreed(w)
        if "chatter_interval_seconds" in new:
            p.pop("chat", None)
        if "meetings" in new:
            p["meetings"] = new["meetings"]
        if "rules" in new:
            ids = {r["text"]: r["id"] for r in p.get("rules", [])}
            for text in new["rules"]:
                if text not in ids:
                    p["next"] = ids[text] = p.get("next", 0) + 1
            p["rules"] = [{"id": ids[text], "text": text} for text in new["rules"]]
        if "work_hours" in new or "flex_hours" in new:
            core, span = new.get("work_hours", now["work_hours"]), new.get("flex_hours")
            if span and (span[0] > core[0] or span[1] < core[1]):
                raise ValueError(f"{BY_NAME['flex_hours'].label}: the working hours, {_clock(core[0])} to {_clock(core[1])}, have to fit in it.")
            if not span:  # fixed hours stay fixed, and flexible ones make room for the new working hours
                old = now["flex_hours"]
                span = core if tuple(old) == tuple(now["work_hours"]) else (min(old[0], core[0]), max(old[1], core[1]))
            p.pop("hours", None)
            if tuple(span) != tuple(core):
                p["hours"] = {"core": core, "span": span}
            elif "work_hours" not in new and tuple(core) != tuple(w.policy.usual_hours):  # fixed hours that were agreed with HR
                p["hours"] = {"core": core, "span": core}
        return p

    def change(self, w, changes, worlds) -> None:
        """All of it or nothing. `worlds`: every company that is open. Raises ValueError with words for the boss."""
        if not isinstance(changes, dict) or not changes or not all(name in BY_NAME for name in changes):
            raise ValueError("There is nothing to save.")
        key, agreed = w.s.key, {}
        chosen = {k: dict(v) for k, v in self.chosen.items()}
        for name, given in changes.items():
            o, usual = BY_NAME[name], self._usual(w, BY_NAME[name])
            if name in OF_POLICY:
                agreed[name] = clean(o, usual if given is None else given)
            if o.agreed:
                continue
            mine = chosen.setdefault(ALL if o.shared else key, {})
            if given is None or given == usual and isinstance(given, bool) == isinstance(usual, bool):  # as in the files
                mine.pop(name, None)
                continue
            value = clean(o, given)
            if name == "player_name" and value.lower() in {x.lower() for a in w.s.agents for x in re.findall(r"\w+", a.name)}:
                raise ValueError(f"{o.label}: somebody here is already called {value}, and people would mix you up.")
            mine[name] = shown(o, value)
        policy = self._policy(w, agreed)
        self._write(chosen)
        self.chosen = chosen
        for x in worlds:
            if x.s.key in self.files and (x is w or any(BY_NAME[name].shared for name in changes)):
                self._set(x.s)
                x.policy.renew(policy if x is w else None)
                if OF_PLACE & set(changes):
                    x.set_place()
        log.info("Settings changed: %s", ", ".join(changes))
