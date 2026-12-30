"""The language a company works in (`language:` in scenario.yaml).

One rule is added to every model call, so chat, memories, storylines and documents all follow it. The few fixed words that
code puts in documents ("Prepared for", "Total"...) are translated by the model once and then kept in the database."""
from __future__ import annotations

import json
import logging
import re
from typing import Callable

log = logging.getLogger("agentco.language")

DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")
LABELS = (
    "Prepared for {recipient}", "Company figures when this was written",
    "These are the company's recorded figures. Any other number in this document is the author's estimate.",
    "Fictional document generated for the {company} simulation. The sender, names and amounts are invented.",
    "To: {boss}", "INVOICE", "Reference: {reference}", "Description", "Qty", "Unit price", "Amount", "Subtotal", "Tax ({percent}%)",
    "TOTAL", "Payment due within {days} days.",
    "Prepared by {author}. {when}", "Prepared by {author} for {recipient}. {when}",
    "Sections marked REAL come from the live company state. Anything marked ESTIMATE is illustrative.",
    "Summary", "Company stats (REAL, right now)", "Stat", "Value", "Ongoing situations (REAL)",
    "Allocation", "How the current {stat} is planned to be used", "Base: {stat} (REAL)",
    "The split is an ESTIMATE; amounts are the shares applied to the real figure, so they add up exactly.",
    "Item", "Share %", "Note", "Total", "{name} (ESTIMATE, illustrative)",
    "Changes", "Recent changes to the company stats (REAL)", "When", "Change", "New value", "Why",
    "Hm, the file didn't come out right. Ask me again in a bit?", "Hm, the document didn't come out right. Ask me again in a bit?",
    "I'll message {name} in private.",
    "That file is too long for me to write out again in full. Tell me which part should change and I'll do that part.",
    "I've updated {name} on the shared drive.",
    *DAYS, *MONTHS,
)
Translate = Callable[..., str]


def is_english(language: str) -> bool:
    return language.strip().lower() in ("", "en", "english", "engels")


def rule(language: str) -> str:
    if is_english(language):
        return ""
    return (
        f"\n\nLANGUAGE: this company works in {language}. Write everything a person will read (messages, notes, titles, descriptions, "
        f"documents) in natural, idiomatic {language}, the way native speakers write to each other at work, even when the instructions, "
        "examples or earlier messages are in English. Use another language only if the boss asks for it. Machine-read parts stay "
        "exactly as instructed, in English: JSON keys, ids, option words you must choose from, the word PASS, everything about "
        "[[...]] markers that has a fixed form (the marker word, action words, times such as 'tomorrow 09:30'), and @handles. Write "
        "people's names in Latin letters."
    )


def english(text: str, **values) -> str:
    return text.format(**values)


def translator(table: dict[str, str]) -> Translate:
    return lambda text, **values: table.get(text, text).format(**values)


def date_text(d, t: Translate, weekday: bool = False) -> str:
    return (f"{t(DAYS[d.weekday()])} " if weekday else "") + f"{d.day:02d} {t(MONTHS[d.month - 1])} {d.year}"


def _fields(s: str) -> list[str]:
    return sorted(re.findall(r"\{[^{}]*\}", s)) if s.count("{") == s.count("}") == len(re.findall(r"\{[a-z]+\}", s)) else ["broken"]


def clean_labels(raw: str) -> dict[str, str]:
    """A label whose {placeholders} did not survive the translation stays English."""
    got = json.loads(raw[raw.index("{") : raw.rindex("}") + 1])
    out = {}
    for i, src in enumerate(LABELS):
        new = str(got.get(str(i)) or "").strip()
        out[src] = new if new and len(new) <= 4 * len(src) + 20 and _fields(new) == _fields(src) else src
    return out


async def labels(world) -> Translate:
    """The fixed words for documents, in the company's language. English when a translation can't be made right now."""
    language = world.s.language
    if is_english(language):
        return english
    key = f"labels:{language.lower()}"
    table = json.loads(world.state.get(key, "{}"))
    if not set(LABELS) <= set(table):
        try:
            raw = await world.complete(
                world.s.settings.main_model,
                "You translate short labels for office documents. Output ONLY a JSON object, no prose.",
                f"Translate each value into {language}. Keep every {{placeholder}} exactly as it is, and keep the keys. Weekdays and "
                f"months: as written in the middle of a date. Translate REAL and ESTIMATE too (keep the capitals, and use the same two words everywhere).\n{json.dumps({str(i): s for i, s in enumerate(LABELS)}, ensure_ascii=False)}",
                4000, what="Translates words for documents",
            )
            table = clean_labels(raw)
            world.state.put(key, json.dumps(table, ensure_ascii=False))
        except Exception:
            log.warning("Could not translate the document labels to %s; using English this time", language, exc_info=True)
            return english
    return translator(table)
