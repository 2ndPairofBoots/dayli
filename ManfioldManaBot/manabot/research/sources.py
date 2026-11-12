"""Evidence gathering from public sources.

Only fixed, well-known endpoints are queried (Google News RSS, the Wikipedia API,
Manifold's own comments). The system never follows URLs found inside content, so
retrieved text cannot redirect it to an attacker-controlled page.

Each source gets a reliability score from a static table. The table is deliberately
coarse: it separates wire services and primary sources from general press, and both
from user-generated content. Independence is counted by registrable domain.
"""
from __future__ import annotations

import asyncio
import email.utils
import json
import logging
import re
import time
from dataclasses import asdict, dataclass
from typing import Any
from urllib.parse import urlparse

import httpx
from defusedxml import ElementTree as SafeET

from ..discovery.categorize import content_tokens
from .sanitize import clean_text

log = logging.getLogger(__name__)

USER_AGENT = "manabot/2.0 (personal prediction-market research bot)"
MAX_BYTES = 1_500_000

_RELIABILITY: dict[str, float] = {
    # wire services, papers of record, primary/scientific sources
    **dict.fromkeys(
        ["reuters.com", "apnews.com", "bbc.com", "bbc.co.uk", "nytimes.com", "wsj.com", "ft.com", "bloomberg.com",
         "economist.com", "washingtonpost.com", "theguardian.com", "npr.org", "nature.com", "science.org",
         "afp.com", "pbs.org", "c-span.org", "sec.gov", "who.int", "un.org", "europa.eu"],
        0.9,
    ),
    # established general and trade press
    **dict.fromkeys(
        ["cnn.com", "cnbc.com", "nbcnews.com", "abcnews.go.com", "cbsnews.com", "politico.com", "axios.com",
         "thehill.com", "time.com", "theatlantic.com", "forbes.com", "fortune.com", "techcrunch.com", "theverge.com",
         "arstechnica.com", "wired.com", "technologyreview.com", "theinformation.com", "semafor.com", "espn.com",
         "variety.com", "hollywoodreporter.com", "deadline.com", "billboard.com", "rollingstone.com", "aljazeera.com",
         "dw.com", "france24.com", "usatoday.com", "latimes.com", "telegraph.co.uk", "independent.co.uk",
         "skynews.com", "marketwatch.com", "barrons.com", "spacenews.com", "statnews.com", "404media.co",
         "wikipedia.org", "arxiv.org", "businessinsider.com", "engadget.com", "venturebeat.com", "coindesk.com"],
        0.7,
    ),
    # user-generated or lightly edited
    **dict.fromkeys(["substack.com", "medium.com", "lesswrong.com", "news.ycombinator.com"], 0.4),
    **dict.fromkeys(
        ["reddit.com", "x.com", "twitter.com", "youtube.com", "tiktok.com", "facebook.com", "instagram.com",
         "threads.net", "bsky.app", "quora.com", "manifold.markets"],
        0.25,
    ),
}
DEFAULT_RELIABILITY = 0.45
RELIABLE_THRESHOLD = 0.6
_TWO_PART_TLDS = ("co.uk", "com.au", "co.jp", "co.in", "com.br", "co.nz", "org.uk", "gov.uk", "ac.uk", "go.com")


def registrable_domain(url_or_host: str) -> str:
    host = urlparse(url_or_host).hostname if "//" in url_or_host else url_or_host
    host = (host or "").lower().strip(".")
    if host.startswith("www."):
        host = host[4:]
    parts = host.split(".")
    if len(parts) >= 3 and ".".join(parts[-2:]) in _TWO_PART_TLDS:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


def reliability(domain: str) -> float:
    if domain in _RELIABILITY:
        return _RELIABILITY[domain]
    if domain.endswith((".gov", ".mil")) or ".gov." in domain:
        return 0.9
    if domain.endswith(".edu") or ".ac." in domain:
        return 0.75
    return DEFAULT_RELIABILITY


@dataclass
class Source:
    id: str
    kind: str  # news | wikipedia | comment
    title: str
    url: str
    domain: str
    reliability: float
    snippet: str = ""
    published_ts: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def build_query(question: str, max_terms: int = 8) -> str:
    """Keyword query from a market question, keeping capitalised names and rare terms."""
    words = re.findall(r"[A-Za-z0-9][A-Za-z0-9'&.+-]*", question or "")
    keep = content_tokens(question)
    picked: list[str] = []
    for word in words:
        norm = word.lower().strip(".'-+")
        if norm in keep and norm not in (w.lower() for w in picked):
            picked.append(word.strip(".'"))
    picked.sort(key=lambda w: (not w[0].isupper(), 0))  # proper nouns first, stable otherwise
    return " ".join(picked[:max_terms])


def sanitize_query(query: str) -> str:
    """Restrict a (possibly model-proposed) search query to plain words."""
    query = re.sub(r"[^\w\s\-'\".&]", " ", query or "", flags=re.UNICODE)
    return " ".join(query.split())[:120]


class SourceFetcher:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None, timeout: float = 15.0):
        self._http = httpx.AsyncClient(
            timeout=timeout, transport=transport, headers={"User-Agent": USER_AGENT}, follow_redirects=True, max_redirects=3
        )

    async def close(self) -> None:
        await self._http.aclose()

    async def _get(self, url: str, params: dict[str, Any]) -> bytes | None:
        try:
            async with self._http.stream("GET", url, params=params) as resp:
                if resp.status_code != 200:
                    log.info("source fetch %s -> HTTP %s", urlparse(url).hostname, resp.status_code)
                    return None
                chunks, size = [], 0
                async for chunk in resp.aiter_bytes():
                    size += len(chunk)
                    if size > MAX_BYTES:
                        break
                    chunks.append(chunk)
                return b"".join(chunks)
        except (httpx.HTTPError, asyncio.TimeoutError) as exc:
            log.info("source fetch %s failed: %s", urlparse(url).hostname, type(exc).__name__)
            return None

    async def news(self, query: str, *, limit: int = 12, days: int | None = 30) -> list[Source]:
        """Headlines from Google News RSS. Titles and snippets only; articles are not fetched."""
        query = sanitize_query(query)
        if not query:
            return []
        q = f"{query} when:{days}d" if days else query
        body = await self._get("https://news.google.com/rss/search", {"q": q, "hl": "en-US", "gl": "US", "ceid": "US:en"})
        if not body:
            return []
        try:
            root = SafeET.fromstring(body)
        except Exception:  # defusedxml raises several exception types on hostile XML
            log.warning("news feed for %r was not parseable", query)
            return []
        out: list[Source] = []
        for item in root.iter("item"):
            title = clean_text(item.findtext("title"), 300)
            link = (item.findtext("link") or "").strip()
            source_el = item.find("source")
            publisher_url = source_el.get("url", "") if source_el is not None else ""
            domain = registrable_domain(publisher_url) if publisher_url else registrable_domain(link)
            published = None
            try:
                published = email.utils.parsedate_to_datetime(item.findtext("pubDate") or "").timestamp()
            except (TypeError, ValueError):
                pass
            snippet = clean_text(item.findtext("description"), 400)
            if not title or not link.startswith("http"):
                continue
            out.append(Source("", "news", title, link, domain, reliability(domain), snippet if snippet != title else "", published))
            if len(out) >= limit:
                break
        return out

    async def wikipedia(self, query: str, *, limit: int = 2) -> list[Source]:
        """Background context: intro extracts of the best-matching Wikipedia articles."""
        query = sanitize_query(query)
        if not query:
            return []
        api = "https://en.wikipedia.org/w/api.php"
        body = await self._get(api, {"action": "query", "list": "search", "srsearch": query, "srlimit": limit, "format": "json"})
        if not body:
            return []
        try:
            titles = [hit["title"] for hit in json.loads(body)["query"]["search"]][:limit]
        except (ValueError, KeyError, TypeError):
            return []
        if not titles:
            return []
        body = await self._get(
            api,
            {"action": "query", "prop": "extracts", "exintro": 1, "explaintext": 1, "titles": "|".join(titles), "format": "json", "redirects": 1},
        )
        if not body:
            return []
        try:
            pages = json.loads(body)["query"]["pages"].values()
        except (ValueError, KeyError, TypeError, AttributeError):
            return []
        out = []
        for page in pages:
            title, extract = page.get("title", ""), clean_text(page.get("extract"), 900)
            if title and extract:
                url = "https://en.wikipedia.org/wiki/" + title.replace(" ", "_")
                out.append(Source("", "wikipedia", clean_text(title, 150), url, "wikipedia.org", reliability("wikipedia.org"), extract))
        return out


def comment_sources(comments: list[dict[str, Any]], market_url: str, limit: int = 15) -> list[Source]:
    """Recent market comments as low-reliability sources."""
    out: list[Source] = []
    for c in comments[: limit * 2]:
        text = _comment_text(c.get("content"))
        if len(text) < 25:
            continue
        created = c.get("createdTime")
        out.append(
            Source(
                "", "comment", f"Comment by {clean_text(str(c.get('userUsername') or 'trader'), 40)}", market_url, "manifold.markets",
                reliability("manifold.markets"), clean_text(text, 500), created / 1000 if isinstance(created, (int, float)) else None,
            )
        )
        if len(out) >= limit:
            break
    return out


def _comment_text(node: Any, depth: int = 0) -> str:
    """Flatten TipTap rich-text JSON to plain text."""
    if depth > 12 or node is None:
        return ""
    if isinstance(node, str):
        return node
    if isinstance(node, dict):
        text = node.get("text") if isinstance(node.get("text"), str) else ""
        return (text + " " + _comment_text(node.get("content"), depth + 1)).strip()
    if isinstance(node, list):
        return " ".join(filter(None, (_comment_text(child, depth + 1) for child in node)))
    return ""


def assign_ids(sources: list[Source]) -> list[Source]:
    """Deduplicate by URL+title and assign stable ids S1..Sn."""
    seen: set[tuple[str, str]] = set()
    out: list[Source] = []
    for src in sources:
        key = (src.url, src.title.lower()) if src.kind != "comment" else (src.snippet[:80], src.title)
        if key in seen:
            continue
        seen.add(key)
        src.id = f"S{len(out) + 1}"
        out.append(src)
    return out


def independent_reliable_domains(sources: list[Source]) -> set[str]:
    return {s.domain for s in sources if s.reliability >= RELIABLE_THRESHOLD}


def age_days(source: Source, now: float | None = None) -> float | None:
    if source.published_ts is None:
        return None
    return max(0.0, ((now or time.time()) - source.published_ts) / 86400)
