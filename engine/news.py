"""Reading the public web: RSS/Atom feeds, the title of a page, an encyclopedia article, an openly licensed picture.
Everything that comes back is untrusted text: it is cleaned here and only ever used as data."""
from __future__ import annotations

import html
import ipaddress
import json
import re
import socket
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote, quote_plus, urljoin, urlsplit

MAX_BYTES = 8_000_000  # some big sites put whole articles in their feed (PC Gamer: 6 MB)
PAGE_BYTES = 400_000  # enough for the <head> of a page
AGENT = "agentco-news/1.0"
MAX_URL = 400


def _clean(text: str | None, limit: int = 300) -> str:
    text = re.sub(r"<[^>]+>", " ", html.unescape(text or ""))
    text = re.sub(r"\[{2,}|\]{2,}", " ", text)  # [[...]] is how characters give the code instructions: never from outside
    return re.sub(r"\s+", " ", text).strip()[:limit]


def safe_link(url: str | None) -> str:
    """A link fit to post in chat, or ""."""
    url = (url or "").strip()
    return url if len(url) <= MAX_URL and re.fullmatch(r"https?://[^\s<>\"`|]+", url, re.I) else ""


# --- fetching -----------------------------------------------------------------------------------------------
def check_public(url: str) -> None:
    """Addresses from the model, a web page or the chat may only point at the public internet, never at your own network."""
    host = urlsplit(url).hostname
    if not host:
        raise ValueError("no host in address")
    for info in socket.getaddrinfo(host, None):
        if not ipaddress.ip_address(info[4][0].split("%")[0]).is_global:
            raise ValueError(f"{host} is not a public address")


class _PublicRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_public(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _get(url: str, timeout: float = 10, public: bool = True, limit: int = MAX_BYTES, cut: bool = False) -> tuple[bytes, str]:
    """(body, final address). `cut`: a longer body is cut off instead of refused."""
    if not re.match(r"^https?://", url, re.I):
        raise ValueError("only http(s) addresses are allowed")
    if public:
        check_public(url)
    opener = urllib.request.build_opener(_PublicRedirects) if public else urllib.request.build_opener()
    with opener.open(urllib.request.Request(url, headers={"User-Agent": AGENT}), timeout=timeout) as r:
        data, final = r.read(limit + 1), r.geturl()
    if len(data) > limit and not cut:
        raise ValueError("too large")
    return data[:limit], final


# --- feeds --------------------------------------------------------------------------------------------------
def _root(data: bytes) -> ET.Element:
    if b"<!ENTITY" in data:  # no entity tricks in untrusted XML
        raise ValueError("feed rejected")
    return ET.fromstring(data.lstrip())


def _name(el: ET.Element) -> str:
    return el.tag.rsplit("}", 1)[-1] if isinstance(el.tag, str) else ""


def _items(root: ET.Element) -> list[dict]:
    items = []
    for el in root.iter():
        if _name(el) not in ("item", "entry"):
            continue
        d: dict[str, str] = {}
        for child in el:
            name = _name(child)
            if name == "title" and "title" not in d:  # (a later media:title is the picture's)
                d["title"] = _clean(child.text, 200)
            elif name in ("description", "summary") and "summary" not in d:
                d["summary"] = _clean(child.text)
            elif name == "link" and "link" not in d and child.get("rel", "alternate") == "alternate":
                if (link := (child.get("href") or child.text or "").strip()):
                    d["link"] = link
            elif name in ("pubDate", "published", "updated", "date") and "published" not in d:
                d["published"] = (child.text or "").strip()
        if d.get("title"):
            items.append({"title": d["title"], "summary": d.get("summary", ""), "link": d.get("link", ""), "published": d.get("published", "")})
    return items


def parse_feed(data: bytes) -> list[dict]:
    """RSS 2.0 <item> and Atom <entry>, newest first as the feed lists them."""
    return _items(_root(data))


def published_ts(item: dict) -> float | None:
    raw = item.get("published") or ""
    for parse in (parsedate_to_datetime, lambda s: datetime.fromisoformat(s.replace("Z", "+00:00"))):
        try:
            t = parse(raw)
            return (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).timestamp()
        except (ValueError, TypeError, IndexError, OverflowError):
            continue
    return None


def fetch_feed(url: str, timeout: float = 10, public: bool = False) -> list[dict]:
    return parse_feed(_get(url, timeout, public)[0])


def fetch_public_feed(url: str) -> list[dict]:
    return fetch_feed(url, public=True)


def find_feed(url: str) -> dict:
    """The feed at this address, or the one this website announces: {"url", "name", "items"}. Raises if there is none."""
    data, final = _get(url)
    try:
        root = _root(data)
        items = _items(root)
    except (ET.ParseError, ValueError):
        root, items = None, []
    if not items:
        page = data.decode("utf-8", "replace")
        for tag in re.findall(r"<link\b[^>]*>", page, re.I)[:200]:
            href = re.search(r"""href\s*=\s*["']([^"']+)""", tag, re.I)
            if href and re.search(r"application/(rss|atom)\+xml", tag, re.I) and "comments" not in tag.lower():
                data, final = _get(urljoin(final, html.unescape(href.group(1))))
                root = _root(data)
                items = _items(root)
                break
    if not items:
        raise ValueError("no feed found there")
    title = next((t.text for el in [root, *root] for t in el if _name(t) == "title" and t.text), "")
    return {"url": final, "name": _clean(title, 60) or urlsplit(final).hostname, "items": items}


def search_feed(words: str) -> str:
    """Google News as a feed, for a subject no site was found for. Their terms allow personal, non-commercial use only."""
    return f"https://news.google.com/rss/search?q={quote_plus(words + ' when:14d')}&hl=en-US&gl=US&ceid=US:en"


# --- links and pictures ---------------------------------------------------------------------------------------
def page_info(url: str) -> str:
    """What a page is about, from its own title and description: for a link the boss posts."""
    page = _get(url, 8, limit=PAGE_BYTES, cut=True)[0].decode("utf-8", "replace")
    meta = {}
    for tag in re.findall(r"<meta\b[^>]*>", page, re.I):
        key = re.search(r"""(?:property|name)\s*=\s*["']?([\w:.-]+)""", tag, re.I)
        value = re.search(r"""content\s*=\s*(?:"([^"]*)"|'([^']*)')""", tag, re.I)
        if key and value:
            meta.setdefault(key.group(1).lower(), value.group(1) or value.group(2) or "")
    title = re.search(r"<title[^>]*>(.*?)</title>", page, re.I | re.S)
    title = _clean(meta.get("og:title") or (title.group(1) if title else ""), 150)
    about = _clean(meta.get("og:description") or meta.get("description"), 250)
    return f"{title}: {about}" if title and about else title or about


def find_article(words: str) -> dict | None:
    """{"url", "title"} of the Wikipedia article that fits best."""
    data = json.loads(_get(
        "https://en.wikipedia.org/w/api.php?action=query&format=json&prop=info&inprop=url&generator=search&gsrlimit=1&gsrsearch=" + quote(words)
    )[0])
    page = next(iter(data.get("query", {}).get("pages", {}).values()), None)
    link = safe_link(page and page.get("fullurl"))
    return {"url": link, "title": _clean(page["title"], 150)} if link else None


def get_picture(url: str) -> tuple[bytes, str]:
    """(bytes, extension) of a picture to upload. Only what really is one, and small enough for the chat."""
    data = _get(url, 15)[0]
    for magic, ext in ((b"\xff\xd8\xff", "jpg"), (b"\x89PNG\r\n", "png"), (b"GIF8", "gif")):
        if data.startswith(magic):
            return data, ext
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return data, "webp"
    raise ValueError("not a picture")


def find_pictures(words: str) -> list[dict]:
    """Openly licensed pictures from Openverse: [{"url", "title", "credit"}]. The licences ask for the credit to be shown."""
    data = json.loads(_get("https://api.openverse.org/v1/images/?page_size=10&mature=false&q=" + quote(words))[0])
    out = []
    for r in data.get("results", []):
        link = safe_link(r.get("url"))
        if not link or r.get("mature") or r.get("unstable__sensitivity"):
            continue
        plain = lambda s, n: re.sub(r"[\[\]()*_`~|<>@\\]", " ", _clean(s, n)).strip()  # noqa: E731
        licence = f"{r.get('license', '')} {r.get('license_version') or ''}".strip().upper()
        licence = licence if licence.startswith(("CC0", "PDM")) else f"CC {licence}"
        source = safe_link(r.get("foreign_landing_url"))
        out.append({
            "url": link, "title": plain(r.get("title"), 80) or "picture",
            "credit": f"{plain(r.get('creator'), 60) or 'unknown'}, {licence}" + (f", <{source}>" if source else ""),
        })
    return out
