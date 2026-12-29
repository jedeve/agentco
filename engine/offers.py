"""Job offers: between your yes and somebody's first day.

Your yes to an applicant only sends them the offer with the contract. Some working hours later they accept and name the day they
start (`offer_answer_hours`, `offer_start_days`), which HR passes on to you. Until the morning of that day they are not a colleague:
not on the roster or the payroll, in no channel, and nobody has been told. Code owns all the dates; people only talk about them."""
from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import TYPE_CHECKING

from .teams import first_name

if TYPE_CHECKING:  # pragma: no cover
    from .hr import HRDesk
    from .scenario import Agent

log = logging.getLogger("agentco.offers")
DAY = 86400


class Offers:
    def __init__(self, hr: "HRDesk"):
        self.hr = hr
        self.w = hr.w
        self.s = hr.s
        self.state = hr.state

    # --- storage (key/value, like the vacancies): only the offers that still have to lead to a first day ---
    def all(self) -> list[dict]:
        raw = self.state.get("offers")
        return json.loads(raw) if raw else []

    def _save(self, items: list[dict]) -> None:
        self.state.put("offers", json.dumps(items))

    @staticmethod
    def person(offer: dict) -> dict:
        p = offer["payload"]
        return p if offer["kind"] == "hire" else p["person"]

    def names(self) -> set[str]:
        """First names that are spoken for, so nobody new gets the same one."""
        return {first_name(self.person(o)["name"]).lower() for o in self.all()}

    def count(self, manager: "Agent | None" = None) -> int:
        """People on their way in: new colleagues, or new people for this supervisor's team."""
        if manager is None:
            return sum(o["kind"] == "hire" for o in self.all())
        return sum(o["kind"] == "teamhire" and self.w.teams.lead(o["payload"]["manager_id"]) is manager for o in self.all())

    # --- sending -------------------------------------------------------------------------------
    def send(self, kind: str, payload: dict) -> None:
        now = self.w.now()
        wait = max(0.0, self.s.settings.offer_answer_hours) * 3600 * self.w.rng.uniform(0.25, 1)
        self._save(self.all() + [{"kind": kind, "payload": payload, "sent": now, "answer": now + wait, "start": None}])
        who = payload if kind == "hire" else payload["person"]
        self.w.happened("hiring", f"An offer went out to {who['name']}, {who['role']}", who["name"])

    def _first_day(self) -> float:
        """Up to `offer_start_days` work days from now, never today."""
        start = self.w.now()
        for _ in range(self.w.rng.randint(1, max(1, int(self.s.settings.offer_start_days)))):
            start = self.w.cal.next_workday_start(start + DAY).timestamp()
        return start

    def day(self, offer: dict) -> str:
        return f"{datetime.fromtimestamp(offer['start'], self.w.tz):%A %d %B}"

    # --- the scheduler ---------------------------------------------------------------------------
    async def step(self) -> bool:
        """Work hours: answers come in, and whoever starts today walks in."""
        from .hr import HRError

        did = False
        for offer in self.all():
            now, who = self.w.now(), self.person(offer)
            rest = [o for o in self.all() if self.person(o)["id"] != who["id"]]
            home, hr = self.hr.dm(), self.hr.agent
            if offer["start"] is None:
                if now < offer["answer"] or self.w.absence(hr.id):  # HR handles the answer: it waits until they are back
                    continue
                offer["start"] = self._first_day()
                self._save(rest + [offer])
                facts = f"{who['name']} has accepted the offer and signed the contract. Their first day as {who['role']} is {self.day(offer)}."
                self.w.happened("hiring", facts, who["name"])
                if offer["kind"] == "teamhire" and self.hr.lead.on:  # their supervisor's business
                    if (m := self.w.teams.lead(offer["payload"]["manager_id"])):
                        self.hr.lead.note(m, facts)
                elif home:
                    self.state.add_message(home.id, "system", "HR", "system", facts, False, ts=now)
                    self.w.tell(home, hr, facts)
                did = True
            elif now >= offer["start"]:
                join = self.hr._join_hire if offer["kind"] == "hire" else self.hr._join_teamhire
                try:
                    after = join(offer["payload"])
                except HRError as e:
                    log.warning("%s could not start: %s", who["name"], e)
                    after = None
                    if home:
                        self.w.tell(home, hr, f"{who['name']} was going to start today as {who['role']}, but that can't go ahead: {e}.")
                self._save(rest)
                self.w.happened("hiring", f"{who['name']} started today as {who['role']}" if after else f"{who['name']} could not start as {who['role']}", who["name"])
                if after:
                    self.w.schedule(after)
                did = True
        return did

    # --- display ------------------------------------------------------------------------------------
    def text(self) -> str:
        return "\n".join(
            f"- {self.person(o)['name']}, {self.person(o)['role']}: "
            + (f"accepted, first day {self.day(o)}" if o["start"] else "offer and contract sent, no answer yet, so no start date yet")
            for o in self.all()
        )
