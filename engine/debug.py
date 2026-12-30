"""What the Debug window calls each thing the model is asked to do, and what came of it in one line. The calls themselves are kept by World.complete()."""
from __future__ import annotations

import json
import re

# The moments in which somebody speaks (the modes of World.speak)
MODES = {
    "reply": "Answers you", "callback": "Answers you later", "deliver": "Keeps a promise", "found": "Comes back after asking a colleague", "miss": "Missed a promise", "stall": "Too busy to answer now",
    "react": "Reacts to a colleague", "group": "Joins in", "chatter": "Small talk or work talk", "nudge": "Breaks the silence", "opening": "Opens a channel",
    "greeting": "Says good morning", "signoff": "Says goodbye for today", "ping": "Asks you something", "whisper": "Tells you something in private",
    "calendar": "Comes out of a meeting", "report": "Reports news", "share": "Shares a link", "photo": "Sends a promised photo", "arc": "Personal storyline", "ritual": "Starts a ritual",
    "ritual_answer": "Joins a ritual", "holiday": "Talks about a holiday", "sicknote": "Calls in sick", "relay": "Lets you know something",
    "meeting": "Speaks in a meeting", "meeting_boss": "Answers you in a meeting", "meeting_call": "Calls you into a meeting",
    "meeting_idea": "Considers calling a meeting", "project_ask": "Needs your decision", "hr_post": "HR announcement", "welcome": "Introduces themselves",
    "paytalk": "Talks about pay", "farewell": "Says farewell", "news": "Hears news about themselves", "teamnews": "News about their team", "taskwork": "Mentions their work",
}


def mode_name(mode: str) -> str:
    return MODES.get(mode, mode.replace("_", " ").capitalize())


def _strings(v, key: str = "") -> list[str]:
    """The readable parts of a JSON answer, in order. Ids and settings are left out."""
    if isinstance(v, dict):
        return [s for k, x in v.items() for s in _strings(x, k)]
    if isinstance(v, list):
        return [s for x in v for s in _strings(x, key)]
    return [v] if isinstance(v, str) and (" " in v.strip() or key in ("title", "name")) else []


def gist(answer: str) -> tuple[str, bool]:
    """What an answer comes down to, and whether it came to nothing ("I have nothing to say", an empty list)."""
    text = answer.strip()
    if re.match(r"\W*PASS\b", text) or re.fullmatch(r"\W*pass\W*", text, re.I):
        return "Had nothing to say.", True
    bare = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    if bare[:1] in "{[" and bare[:2] != "[[":
        try:
            found = _strings(json.loads(bare, strict=False))
        except ValueError:
            return text[:200], False
        return (" · ".join(found)[:300], False) if found else ("Nothing needed doing.", True)
    return re.sub(r"\s*\[\[.*?\]\]", "", text, flags=re.S).strip()[:300] or text[:200], False
