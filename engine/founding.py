"""A new company from the office PC: the same questions as `make setup`, but the bot keeps running and the company opens right away.
Deleting one is here too.

One proposal at a time, kept in memory: nothing is saved until you start the company."""
from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path

from .company_setup import MAX_PEOPLE, MIN_PEOPLE, SetupError, check_answers, company_key, draft, erase, remember_added, save, taken
from .scenario import load_scenario
from .state import State

log = logging.getLogger("agentco.founding")


class Founder:
    def __init__(self, root: Path, bot, llm, tune=lambda scenario: None, forget=lambda key: None):
        self.root, self.bot, self.llm = root, bot, llm
        self.tune = tune  # applies .env and your settings
        self.forget = forget  # drops the settings of a deleted company
        self._task: asyncio.Task | None = None
        self._clear()

    def _clear(self) -> None:
        self.status = "form"  # form -> busy -> ready -> opening -> done
        self.error, self.key = "", ""
        self.answers: dict | None = None
        self.raw = self.data = None

    def view(self) -> dict:
        s = self.bot.offices[0].scenario
        d = self.data
        names = {p["id"]: p["name"] for p in d["agents"]} if d else {}
        return {
            "status": self.status, "error": self.error, "key": self.key, "min": MIN_PEOPLE, "max": MAX_PEOPLE,
            "answers": self.answers or {"language": s.language or "English", "tone": "realistic with some humour", "first": s.player_name, "last": s.player_last_name,
                                        "title": s.player_title, "people": 6},
            "draft": d and {
                "company": d["company"], "tagline": d["tagline"], "setting": d["setting"], "cash": d["stats"]["cash"],
                "people": [{"name": p["name"], "role": p["role"], "manager": names.get(p["reports_to"], "you"), "team": p.get("team_size", 0), "hr": bool(p.get("hr")),
                            "personality": p["personality"]} for p in d["agents"]],
                "channels": [{"id": c["id"], "topic": c["topic"], "social": c["social"]} for c in d["channels"]]},
        }

    def _start(self, status: str, work) -> None:
        self.status, self.error = status, ""
        self._task = asyncio.create_task(work)

    # --- what you can do ------------------------------------------------------------------
    def begin(self, given: dict) -> None:
        if self.status != "form":
            raise SetupError("There is already a new company in the making.")
        if not os.access(self.root / "scenarios", os.W_OK):  # before the minutes of waiting, not after
            raise SetupError("The scenarios folder can't be written to, so a new company can't be saved. See 'A new company' in docs/GUIDE.md.")
        self.answers = check_answers(given, self.root)
        self._start("busy", self._draft())

    def change(self, text: str) -> None:
        text = " ".join(text.split())[:1000]
        if self.status != "ready":
            raise SetupError("There is no proposal to change.")
        if not text:
            raise SetupError("Say what should be different.")
        self._start("busy", self._draft(text))

    def open(self) -> None:
        if self.status != "ready":
            raise SetupError("There is no proposal to start.")
        if not self.bot.is_ready():
            raise SetupError("The office isn't connected to the chat yet. Try again in a moment.")
        self._start("opening", self._open())

    def cancel(self) -> None:
        if self.status == "opening":
            raise SetupError("The company is already opening.")
        if self._task:
            self._task.cancel()
        self._clear()

    async def delete(self, key: str, typed: str) -> str:
        """Deletes a company for good. `typed`: its name, as you typed it to confirm. Returns what could not be cleaned up in the chat."""
        office = next((o for o in self.bot.offices if o.scenario.key == key), None)
        if office is None:
            raise SetupError("There is no such company.")
        name = office.scenario.company
        if " ".join(typed.split()) != " ".join(name.split()):
            raise SetupError(f"Type the name of the company exactly as it is written: {name}")
        if len(self.bot.offices) < 2:
            raise SetupError("This is your only company. Start another one first.")
        if not self.bot.is_ready():
            raise SetupError("The office isn't connected to the chat yet. Try again in a moment.")
        scenarios = self.root / "scenarios"
        if not all(os.access(p, os.W_OK) for p in (scenarios, scenarios / key, self.root / "data")):  # before anything is gone, not halfway
            raise SetupError("The files of this company can't be removed: the scenarios or data folder can't be written to.")
        left = await self.bot.remove(office)  # it is off the list before the first wait, so a second request can't delete the last one
        try:
            office.world.state.db.close()
            erase(self.root, key)
            self.forget(key)
        except (OSError, ValueError) as e:
            log.exception("Could not remove the files of %s", name)
            raise SetupError(f"{name} is closed, but not all of its files could be removed: {e}")
        log.info("%s is deleted", name)
        return left

    # --- the work ---------------------------------------------------------------------------
    async def _draft(self, change: str = "") -> None:
        try:
            self.raw, self.data = await draft(self.llm, self.answers, self.raw, change)
            self.status = "ready"
        except Exception as e:  # no login, limit reached, unusable answer
            log.warning("No proposal for a new company: %s", e)
            self.error = f"That didn't work: {e}"
            self.status = "ready" if self.data else "form"

    async def _open(self) -> None:
        saved = False
        try:
            if taken(self.root, self.answers["company"]):  # made with `make setup` in the meantime
                raise SetupError("you already have a company with that name")
            key = company_key(self.answers["company"])
            save(self.root / "scenarios", key, self.data)
            remember_added(self.root, key)
            self.key, saved = key, True
            scenario = load_scenario(self.root / "scenarios" / key)
            self.tune(scenario)
            await self.bot.add(scenario, State(str(self.root / "data" / f"{key}.db")))
            self.status = "done"
        except Exception as e:
            log.exception("Could not open the new company")
            if saved:
                self.status, self.error = "done", f"The company is saved, but it could not open completely: {e}. Restarting the bot tries again."
            else:
                self.status, self.error = "ready", f"That didn't work: {e}"
