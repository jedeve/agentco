"""E-mail addresses that look real. They only work in here: nothing is ever sent outside the program.

The domains end like real ones do in the company's country (.nl, .at, .co.uk, otherwise .com), so one can happen to exist in real life.
Colleagues are first.last@ the company's domain, group mail is <channel>@ it, and info@ is the address of the company itself."""
from __future__ import annotations

import re
import unicodedata

from .place import country_for_timezone

INFO = "info"
EMAIL_RE = re.compile(r"[a-z0-9._%+-]{1,64}@(?:[a-z0-9-]{1,63}\.)+[a-z]{2,24}")


def slug(text: str, sep: str = "-") -> str:
    plain = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode().lower()
    return sep.join(re.findall(r"[a-z0-9]+", plain))[:40].strip(sep)


ENDINGS = {"US": "com", "GB": "co.uk", "AU": "com.au", "NZ": "co.nz", "ZA": "co.za", "BR": "com.br", "JP": "co.jp"}  # elsewhere the country's own two letters


def ending(world) -> str:
    code = world.s.settings.country or world.country or country_for_timezone(getattr(world.tz, "key", "UTC")) or ""
    return ENDINGS.get(code) or (code.lower() if len(code) == 2 else "com")


def domain(world) -> str:
    s = world.s
    return s.domain or f"{slug(s.company) or slug(s.key) or 'company'}.{ending(world)}"


def unique(local: str, taken: set[str]) -> str:
    out, n = local, 2
    while out in taken:
        out, n = f"{local}{n}", n + 1
    return out


def locals_of(scenario) -> dict[str, str]:
    """Agent id -> the part before the @. Two people with the same name: the later one gets a number."""
    out: dict[str, str] = {}
    taken = {INFO, "all", *(c.id for c in scenario.channels)}
    for a in scenario.agents:
        out[a.id] = unique(slug(a.name, ".") or a.id, taken)
        taken.add(out[a.id])
    return out


def outside(name: str, org: str, own: str, tld: str, taken: set[str]) -> str:
    """An address for somebody outside the company that nobody has yet."""
    host = f"{slug(org) or 'mail'}.{tld}"
    host = f"mail.{tld}" if host == own else host
    local = slug(name, ".") or "contact"
    return unique(local, {t.split("@")[0] for t in taken if t.endswith("@" + host)}) + "@" + host
