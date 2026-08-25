"""Finding candidate companies.

The search layer is behind a small interface so it can be swapped — the brief
asks for that explicitly, and it matters here because search backends are the
least stable part of a scraper. Today it is `ddgs` (which ships with
ScrapeGraphAI and needs no key); tomorrow it might be an API. Nothing
downstream of `discover()` knows the difference.

Discovery yields DOMAINS, not pages. A company is identified by its
registrable domain throughout the pipeline, which is what makes deduplication
across five directories tractable.
"""
from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, asdict
from typing import Iterable, Protocol
from urllib.parse import urlparse

from .config import (CACHE, EXCLUDE_DOMAIN_SUBSTRINGS, SETTINGS,
                      TRAVEL_RELEVANCE_WORDS)

log = logging.getLogger("discovery")


@dataclass
class Candidate:
    domain: str
    url: str
    title: str = ""
    snippet: str = ""
    query: str = ""
    source: str = "search"
    # Provenance when this candidate came from an intent source rather than a
    # keyword search. Defaulted so an existing candidates.json still loads —
    # Candidate(**c) fills what an older cache does not have.
    intent_url: str = ""
    intent_ts: int = 0
    intent_quote: str = ""
    intent_score: int = 0


# ------------------------------------------------------------------ helpers

def registrable_domain(url: str) -> str:
    """Host without www, lowercased. The pipeline's identity key.

    Deliberately not public-suffix-aware: these are almost all .com, and
    pulling in a PSL dependency to handle .co.uk on a US-only brief would be
    weight for nothing. Rare mis-splits cost one duplicate row, which the
    dedup pass catches by name similarity anyway.
    """
    try:
        host = urlparse(url if "//" in url else f"https://{url}").netloc.lower()
    except Exception:
        return ""
    host = host.split(":")[0]
    return host[4:] if host.startswith("www.") else host


def _blocks(domain: str, pattern: str) -> bool:
    """Match on a LABEL boundary, not a bare substring.

    `x.com` was excluding `adzynix.com` and `digibrandx.com` — real agencies
    lost to the Twitter entry. A pattern must match the whole host, a suffix
    beginning at a dot, or (for the "yelp." style entries that end in a dot) a
    prefix at the start.
    """
    d = domain.lower()
    p = pattern.lower().strip()
    if not p:
        return False
    if p.endswith("."):                      # "yelp." style: a prefix match
        return d.startswith(p) or f".{p}" in d
    return d == p or d.endswith("." + p) or d.startswith(p + ".")


def is_excluded(domain: str) -> bool:
    from .locales import get as _get
    extra = set(_get(SETTINGS.locale).exclude)
    profile = getattr(SETTINGS, "profile", None)
    if profile:
        extra |= set(profile.exclude_domains)
    return any(_blocks(domain, bad) for bad in EXCLUDE_DOMAIN_SUBSTRINGS | extra)


def looks_relevant(domain: str, title: str, snippet: str) -> bool:
    """Cheap relevance gate before spending a crawl.

    Words come from the ACTIVE ICP. This was hardcoded to travel vocabulary,
    which silently discarded 15 of 19 results on a marketing-agency profile —
    agencies do not say "trip" or "tour", so every one of them failed a filter
    that had nothing to do with the market being searched. A gate that cannot
    see the profile is a gate for the wrong product.
    """
    profile = getattr(SETTINGS, "profile", None)
    words = profile.relevance if (profile and profile.relevance) else TRAVEL_RELEVANCE_WORDS
    hay = f"{domain} {title} {snippet}".lower()
    return any(w in hay for w in words)



# ------------------------------------------------------------------ backends

class SearchBackend(Protocol):
    name: str
    def search(self, query: str, limit: int) -> list[dict]: ...


class DDGSBackend:
    """DuckDuckGo via `ddgs`, which ScrapeGraphAI already depends on.

    No API key, no quota to leak into a config file. It rate-limits by IP, so
    the caller paces itself; a burst gets you empty results rather than an
    error, which is why `discover` sleeps between queries and logs zero-result
    rounds loudly.
    """
    name = "ddgs"

    def __init__(self) -> None:
        from ddgs import DDGS
        self._DDGS = DDGS

    def search(self, query: str, limit: int) -> list[dict]:
        out: list[dict] = []
        with self._DDGS() as ddgs:
            for r in ddgs.text(query, region="us-en", max_results=limit):
                out.append({
                    "url": r.get("href") or r.get("url") or "",
                    "title": r.get("title", ""),
                    "snippet": r.get("body", "") or r.get("snippet", ""),
                })
        return out


def get_backend(name: str = "ddgs") -> SearchBackend:
    if name == "ddgs":
        return DDGSBackend()
    raise ValueError(f"unknown search backend: {name}")


# ------------------------------------------------------------------ the pass

CANDIDATES_FILE = CACHE / "candidates.json"


def load_candidates() -> list[Candidate]:
    if not CANDIDATES_FILE.exists():
        return []
    return [Candidate(**c) for c in json.loads(CANDIDATES_FILE.read_text())]


def save_candidates(cands: list[Candidate]) -> None:
    from .research import _atomic_write
    _atomic_write(CANDIDATES_FILE, json.dumps([asdict(c) for c in cands], indent=1).encode())


def discover(count: int, queries: Iterable[str] | None = None,
             backend: str = "ddgs", per_query: int = 40) -> list[Candidate]:
    """Run every query, keep one entry per domain, stop at `count` domains.

    Resumable: existing candidates are loaded first and re-running only adds.
    That matters because search backends throttle, so a run that returns
    nothing should cost you nothing.
    """
    be = get_backend(backend)
    found: dict[str, Candidate] = {c.domain: c for c in load_candidates()}
    started = len(found)
    qs = list(queries or SETTINGS.queries)

    for i, q in enumerate(qs, 1):
        if len(found) >= count:
            break
        try:
            results = be.search(q, per_query)
        except Exception as e:                       # a dead query must not end the run
            log.warning("query failed (%s): %s", q, e)
            continue
        if not results:
            log.warning("query returned nothing (throttled?): %s", q)

        new_here = 0
        for r in results:
            dom = registrable_domain(r["url"])
            if not dom or dom in found or is_excluded(dom):
                continue
            if not looks_relevant(dom, r["title"], r["snippet"]):
                continue
            found[dom] = Candidate(domain=dom, url=f"https://{dom}/", title=r["title"],
                                   snippet=r["snippet"], query=q, source=be.name)
            new_here += 1
        log.info("[%2d/%d] %-58s +%-3d total %d", i, len(qs), q[:58], new_here, len(found))
        save_candidates(list(found.values()))
        time.sleep(2.0)                              # pace: throttling returns empties, not errors

    log.info("discovery: %d new, %d total", len(found) - started, len(found))
    return list(found.values())
