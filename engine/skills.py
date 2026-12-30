"""What people here can really make (engine/works.py), and how long it takes them.

Not everybody can do everything: a web developer makes websites, an engineer doesn't. What somebody can follows from their job and who they are. The model judges that once for each
person (a cheap call for everybody together, and again when somebody new comes or gets another job) and it is kept; `skills:` for a person in scenario.yaml goes before it.
An ordinary memo or table needs no skill. The code guards it: whatever the model promises, somebody without the skill can't start the job."""
from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import TYPE_CHECKING

from .projects import _json
from .scenario import SKILLS, Agent

if TYPE_CHECKING:  # pragma: no cover
    from .world import World

log = logging.getLogger("agentco.skills")

NONE, BASIC, GOOD = 0, 1, 2
# kind: (what it is, hours it takes somebody who is good at it)
KINDS = {
    "website": ("websites, web apps and browser games", 3.0),
    "design": ("posters, flyers, logos and drawings", 1.5),
    "presentation": ("presentations", 1.25),
    "program": ("programs and scripts", 2.5),
    "data": ("analysing files and figures", 1.0),
    "research": ("research on the internet", 1.5),
    "writing": ("longer pieces of writing, such as articles and stories", 1.0),
    "translation": ("translations", 0.75),
}
assert set(KINDS) == set(SKILLS)
CHANGE = 0.35  # a change to something that exists takes this part of the time
SLOWER = 1.5  # somebody who can just about do it
AT_ONCE = 25  # people judged in one call
RETRY = 600
GUESS = (("website", r"web|site\b|\bapp\b|\bgame"), ("design", r"poster|flyer|logo|drawing|banner|illustrat"), ("presentation", r"presentation|slide|pitch deck"), ("translation", r"translat"),
         ("program", r"program|script|\bcode|\btool\b"), ("research", r"research|find out|sources"), ("data", r"analy|figures|spreadsheet"))
SYSTEM = "You judge for a workplace roleplay which practical skills people have. Output ONLY a JSON object, no prose."


def guess(brief: str) -> str:
    """The kind of a job, when nobody said it."""
    return next((k for k, words in GUESS if re.search(words, brief, re.I)), "writing")


class Skills:
    def __init__(self, world: "World"):
        self.w = world
        self.s = world.s
        self.state = world.state
        self._lock = asyncio.Lock()
        self._again = 0.0

    def _file(self) -> dict[str, dict]:
        return json.loads(self.state.get("skills", "{}"))

    def of(self, a: Agent) -> dict[str, int] | None:
        """{kind: level}, only what they can. None: not judged yet."""
        if a.skills is not None:
            return {k: GOOD for k in a.skills}
        r = self._file().get(a.id)
        return r["can"] if r else None

    def level(self, a: Agent, kind: str) -> int:
        can = self.of(a)
        return BASIC if can is None else can.get(kind, NONE)  # not judged, because the model couldn't be reached: they give it a try

    def who(self, kind: str, among: list[Agent] | None = None) -> list[Agent]:
        """Whoever can do this, the best first, and whoever is out last."""
        able = [a for a in (self.s.agents if among is None else among) if self.of(a) and self.level(a, kind)]
        return sorted(able, key=lambda a: (self.w.absence(a.id) is not None, -self.level(a, kind)))

    def text(self, a: Agent) -> str:
        """In words, for a prompt and for the office PC."""
        can = self.of(a) or {}
        return "; ".join(KINDS[k][0] + ("" if n == GOOD else " (only simple ones)") for k, n in sorted(can.items(), key=lambda x: -x[1]) if k in KINDS)

    def hours(self, a: Agent, kind: str, change: bool = False) -> float:
        n = KINDS[kind][1] * (CHANGE if change else 1) * (1 if self.level(a, kind) == GOOD else SLOWER)
        return n * max(0.0, self.s.settings.work_time)

    # --- judging it -----------------------------------------------------------------------------------
    def _open(self) -> list[Agent]:
        on_file = self._file()
        return [a for a in self.s.agents if a.skills is None and (a.id not in on_file or on_file[a.id]["role"] != a.role)]

    def _prompt(self, people: list[Agent]) -> str:
        on_file = self._file()
        return (
            f"Company: {self.s.company}. {self.s.setting}\n\nWhat can these people really make, at the level of their job?\n"
            + "\n".join(f"- {k}: {what}" for k, (what, _) in KINDS.items()) + "\n\nPEOPLE\n"
            + "\n".join(f"- {a.id}: {a.name}, {a.role}. {' '.join(a.personality.split())[:350]}"
                        + (f" Before this job they were {on_file[a.id]['role']} and could: {', '.join(on_file[a.id]['can']) or 'none of these'}; they can still do that." if a.id in on_file else "")
                        for a in people)
            + "\n\nBe strict, as in a real company. What somebody was trained for and does in their job decides it; most people have one to three of these and some have none. 2 = this is their trade, "
            "1 = they can do it in a simple way because their job or a hobby that is mentioned touches it. Leave out everything else. A technical job is not enough for \"website\" or \"program\": an engineer "
            "who builds machines doesn't make websites. Working in PR or marketing is not enough for \"design\": many people there write and don't design. Managers mostly let others make things.\n"
            'Output {"people": {"<id>": {"<skill>": 2}}} with every person in it, and {} for somebody with none.')

    async def learn(self) -> None:
        """Before somebody answers you, and every tick: does nothing once everybody is known."""
        if not self._open() or self.w.now() < self._again:
            return
        async with self._lock:
            people = self._open()[:AT_ONCE]
            if not people or self.w.now() < self._again:
                return
            try:
                raw = await self.w.complete(self.s.settings.main_model, SYSTEM, self._prompt(people), 2000, what="Judges what people can make")
                got = _json(raw)["people"]
                assert isinstance(got, dict)
            except Exception:
                log.warning("Could not judge what people can make", exc_info=True)
                self._again = self.w.now() + RETRY
                return
            on_file = self._file()
            for a in people:
                given = got.get(a.id)
                if not isinstance(given, dict):
                    self._again = self.w.now() + RETRY  # forgotten: asked again later
                    continue
                on_file[a.id] = {"role": a.role, "can": {k: min(GOOD, int(n)) for k, n in given.items() if k in KINDS and isinstance(n, (int, float)) and n >= 1}}
            here = {a.id for a in self.s.agents}
            self.state.put("skills", json.dumps({k: v for k, v in on_file.items() if k in here}))
