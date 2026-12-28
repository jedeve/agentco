"""Where in the world a company is, so it can follow real public holidays.
The country comes from COUNTRY in .env, else it is derived from the timezone."""
from __future__ import annotations

import functools
import importlib.resources
from pathlib import Path


@functools.lru_cache(maxsize=1)
def _zone_table() -> dict[str, str]:
    """timezone name -> ISO country code, from the tz database's zone.tab"""
    texts = []
    try:
        texts.append(importlib.resources.files("tzdata.zoneinfo").joinpath("zone.tab").read_text(encoding="utf-8"))
    except Exception:
        pass
    p = Path("/usr/share/zoneinfo/zone.tab")
    if p.exists():
        texts.append(p.read_text(encoding="utf-8"))
    table: dict[str, str] = {}
    for text in texts:
        for line in text.splitlines():
            parts = line.split("\t")
            if not line.startswith("#") and len(parts) >= 3:
                table.setdefault(parts[2], parts[0])
    return table


def country_for_timezone(name: str) -> str | None:
    return _zone_table().get(name)
