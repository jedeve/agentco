"""Real-world headlines from public RSS/Atom feeds. Public text only; nothing about you is sent."""
from __future__ import annotations

import html
import re
import urllib.request
import xml.etree.ElementTree as ET

MAX_BYTES = 2_000_000


def _clean(text: str | None, limit: int = 300) -> str:
    text = re.sub(r"<[^>]+>", " ", html.unescape(text or ""))
    return re.sub(r"\s+", " ", text).strip()[:limit]


def parse_feed(data: bytes) -> list[dict]:
    """RSS 2.0 <item> and Atom <entry>, newest first as the feed lists them."""
    if b"<!ENTITY" in data:  # no entity tricks in untrusted XML
        raise ValueError("feed rejected")
    items = []
    for el in ET.fromstring(data).iter():
        if el.tag.rsplit("}", 1)[-1] not in ("item", "entry"):
            continue
        d: dict[str, str] = {}
        for child in el:
            name = child.tag.rsplit("}", 1)[-1]
            if name == "title":
                d["title"] = _clean(child.text, 200)
            elif name in ("description", "summary") and "summary" not in d:
                d["summary"] = _clean(child.text)
            elif name == "link":
                d["link"] = (child.get("href") or child.text or "").strip()
            elif name in ("pubDate", "published", "updated"):
                d["published"] = (child.text or "").strip()
        if d.get("title"):
            items.append({"title": d["title"], "summary": d.get("summary", ""), "link": d.get("link", ""), "published": d.get("published", "")})
    return items


def fetch_feed(url: str, timeout: float = 10) -> list[dict]:
    if not re.match(r"^https?://", url, re.I):
        raise ValueError("only http(s) feeds are allowed")
    req = urllib.request.Request(url, headers={"User-Agent": "agentco-news/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("feed too large")
    return parse_feed(data)
