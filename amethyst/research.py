"""Fetching and crawling a candidate's own site.

The brief says the company's own website is the source of truth, so this is
where nearly all evidence comes from. Two properties matter more than speed:

POLITENESS. These are small businesses on shared hosting. The crawler
identifies itself, honours robots.txt, sleeps between requests to the same
host, and never touches more than a handful of pages. Nothing here is urgent
enough to justify hammering someone's site.

CACHING. Every page is cached on disk by URL hash, so a resumed run costs
nothing and a re-score never re-fetches. This is also what makes the pipeline
debuggable: the exact HTML a fact came from is still on disk afterwards.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import logging
import os
import time
import urllib.robotparser as robotparser
from dataclasses import dataclass, field, asdict
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx

from .config import (CACHE, CANDIDATE_PATHS, MAX_PAGES_PER_SITE, MAX_RETRIES,
                     REQUEST_TIMEOUT, SETTINGS, USER_AGENT)

log = logging.getLogger("research")

PAGES = CACHE / "pages"
SITES = CACHE / "sites"
for _d in (PAGES, SITES):
    _d.mkdir(parents=True, exist_ok=True)

# The paths this process will probe. Defaults to the full historical list, so
# amethyst standalone is unchanged; a caller with an ICP narrows it.
_paths: list[str] = list(CANDIDATE_PATHS)


def set_candidate_paths(paths) -> None:
    """Narrow (or widen) the paths probed per site.

    Every entry costs per_host_delay seconds AND one request to a stranger's
    server, so probing /destination-weddings on a B2B consultancy is both slow
    and impolite. A profile that knows its vertical should say so.

    The home page is always kept: it is the one page that must be fetched.
    """
    global _paths
    wanted = [p for p in dict.fromkeys(paths or []) if isinstance(p, str)]
    if "" not in wanted:
        wanted.insert(0, "")
    _paths = wanted
    log.info("research: probing %d candidate paths", len(_paths))


def candidate_paths() -> list[str]:
    return list(_paths)


_last_hit: dict[str, float] = {}
_robots: dict[str, robotparser.RobotFileParser | None] = {}


@dataclass
class Page:
    url: str
    status: int
    html: str = ""
    error: str = ""


@dataclass
class SiteResearch:
    domain: str
    home_url: str = ""
    ok: bool = False
    pages: list[Page] = field(default_factory=list)
    error: str = ""
    fetched_at: str = ""


# ------------------------------------------------------------------ politeness

def _pace(host: str) -> None:
    now = time.time()
    wait = SETTINGS.per_host_delay - (now - _last_hit.get(host, 0.0))
    if wait > 0:
        time.sleep(wait)
    _last_hit[host] = time.time()


def _allowed(url: str) -> bool:
    """robots.txt, cached per host. Unreachable robots means allowed — that is
    the standard reading, and treating a timeout as a prohibition would skip
    half the small sites on slow hosting."""
    if not SETTINGS.respect_robots:
        return True
    host = urlparse(url).netloc
    if host not in _robots:
        rp = robotparser.RobotFileParser()
        rp.set_url(f"https://{host}/robots.txt")
        try:
            with httpx.Client(timeout=8, follow_redirects=True,
                              headers={"User-Agent": USER_AGENT}) as c:
                r = c.get(f"https://{host}/robots.txt")
                rp.parse(r.text.splitlines() if r.status_code == 200 else [])
        except Exception:
            rp.parse([])
        _robots[host] = rp
    try:
        return _robots[host].can_fetch(USER_AGENT, url)
    except Exception:
        return True


# ------------------------------------------------------------------ fetching

def _atomic_write(path: Path, data: bytes) -> None:
    """Write via a temp file in the same directory, then rename.

    os.replace is atomic on the same filesystem, so a crash or a kill leaves
    either the old file or the new one — never a half-written one. The cache is
    the expensive artefact here (hours of polite crawling); losing it to a
    truncated write during the 8 MB researched.json save would be the worst
    possible failure, and it is entirely avoidable.
    """
    tmp = path.with_suffix(path.suffix + f".tmp{os.getpid()}")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _cache_path(url: str) -> Path:
    """Gzipped, because HTML compresses about six-fold and this cache is the
    largest thing on disk by two orders of magnitude."""
    return PAGES / (hashlib.sha256(url.encode()).hexdigest()[:24] + ".json.gz")


def _legacy_cache_path(url: str) -> Path:
    return PAGES / (hashlib.sha256(url.encode()).hexdigest()[:24] + ".json")


def _read_page_record(path: Path) -> dict | None:
    """Reads either shape, and follows an alias.

    A redirected url gets a POINTER rather than a second copy of the html —
    303 redirect aliases were costing 133 MB of duplicated pages."""
    try:
        if path.suffix == ".gz":
            raw = gzip.decompress(path.read_bytes())
        else:
            raw = path.read_bytes()
        rec = json.loads(raw)
    except Exception:
        return None
    if "alias_of" in rec:
        target = PAGES / rec["alias_of"]
        return _read_page_record(target) if target.exists() else None
    return rec


def _save_page(url: str, rec: dict) -> None:
    _atomic_write(_cache_path(url), gzip.compress(json.dumps(rec).encode(), 6))


def _save_alias(alias_url: str, target_url: str) -> None:
    _atomic_write(_cache_path(alias_url),
                  gzip.compress(json.dumps(
                      {"alias_of": _cache_path(target_url).name}).encode(), 6))


def fetch(url: str, client: httpx.Client, use_cache: bool = True) -> Page:
    cp = _cache_path(url)
    for candidate in (cp, _legacy_cache_path(url)):
        if use_cache and candidate.exists():
            rec = _read_page_record(candidate)
            if rec is not None:
                return Page(**rec)
    if not _allowed(url):
        p = Page(url=url, status=0, error="disallowed by robots.txt")
        _save_page(url, asdict(p))
        return p

    last = ""
    for attempt in range(MAX_RETRIES + 1):
        try:
            _pace(urlparse(url).netloc)
            r = client.get(url)
            ct = r.headers.get("content-type", "")
            if "html" not in ct and "text" not in ct:
                p = Page(url=url, status=r.status_code, error=f"not html ({ct})")
                break
            p = Page(url=str(r.url), status=r.status_code,
                     html=r.text if r.status_code == 200 else "")
            break
        except Exception as e:
            last = f"{type(e).__name__}: {e}"
            if attempt < MAX_RETRIES:
                time.sleep(1.5 * (attempt + 1))       # transient failures get a second chance
            else:
                p = Page(url=url, status=0, error=last)
    _save_page(url, asdict(p))
    # Also reachable by the FINAL url. fetch() caches under the url it was asked
    # for, but the Page records where it landed after redirects, so a site file
    # listing final urls could not find its own html again — which silently
    # dropped pages, and with them 8 qualified leads. A pointer, not a copy.
    if p.url and p.url != url:
        _save_alias(p.url, url)
    return p


def research_site(domain: str, use_cache: bool = True) -> SiteResearch:
    """Home page, then the paths worth reading, then links the home page
    offers that look like about/contact/team. Capped hard."""
    sp = SITES / f"{domain}.json"
    if use_cache and sp.exists():
        try:
            d = json.loads(sp.read_text())
            pages = []
            for rec in d["pages"]:
                # tolerate both shapes: older site files embedded the html
                html = rec.get("html") or _load_page_html(rec["url"])
                pages.append(Page(url=rec["url"], status=rec["status"],
                                  html=html, error=rec.get("error", "")))
            return SiteResearch(domain=d["domain"], home_url=d["home_url"], ok=d["ok"],
                                pages=pages, error=d.get("error", ""),
                                fetched_at=d.get("fetched_at", ""))
        except Exception:
            pass

    site = SiteResearch(domain=domain, home_url=f"https://{domain}/",
                        fetched_at=time.strftime("%Y-%m-%dT%H:%M:%S"))
    headers = {"User-Agent": USER_AGENT,
               "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
               "Accept-Language": "en-US,en;q=0.9"}
    try:
        with httpx.Client(timeout=REQUEST_TIMEOUT, follow_redirects=True,
                          headers=headers, verify=True) as client:
            home = fetch(site.home_url, client, use_cache)
            site.pages.append(home)
            if home.status != 200 or not home.html:
                site.error = home.error or f"home status {home.status}"
                _save_site(sp, site)
                return site
            site.ok = True

            # links the site itself offers, preferred over guessed paths
            wanted = _links_worth_reading(home.html, site.home_url)
            guessed = [urljoin(site.home_url, p) for p in _paths if p]
            seen = {home.url.rstrip("/")}
            for u in list(wanted) + guessed:
                if len(site.pages) >= MAX_PAGES_PER_SITE:
                    break
                key = u.rstrip("/")
                if key in seen or urlparse(u).netloc.replace("www.", "") != domain:
                    continue
                seen.add(key)
                pg = fetch(u, client, use_cache)
                if pg.status == 200 and pg.html:
                    site.pages.append(pg)
    except Exception as e:
        site.error = f"{type(e).__name__}: {e}"
        log.warning("site failed %s: %s", domain, site.error)

    _save_site(sp, site)
    return site


def _save_site(path: Path, site: SiteResearch) -> None:
    """The crawl PLAN, not the content.

    The two cache layers answer different questions — pages/ is "have I fetched
    this URL", keyed by URL hash; sites/ is "which URLs did I decide to crawl
    for this domain, and did the site work at all", which pages/ cannot answer
    because you would need the URLs to look them up.

    This used to embed each page's full HTML as well, which stored every byte
    twice: 439 MB of pages against 431 MB of sites saying the same thing. The
    site file now records only URL and status, and _load_site rehydrates the
    HTML from pages/.
    """
    _atomic_write(path, json.dumps({
        "domain": site.domain, "home_url": site.home_url, "ok": site.ok,
        "error": site.error, "fetched_at": site.fetched_at,
        "pages": [{"url": p.url, "status": p.status, "error": p.error}
                  for p in site.pages],
    }).encode())


def _load_page_html(url: str) -> str:
    for candidate in (_cache_path(url), _legacy_cache_path(url)):
        if candidate.exists():
            rec = _read_page_record(candidate)
            if rec:
                return rec.get("html", "")
    return ""


def _links_worth_reading(html: str, base: str) -> list[str]:
    """Follow the site's own navigation rather than only guessing paths — a
    surprising number of these sites use /meet-jane or /planning rather than
    anything a fixed list would predict."""
    from bs4 import BeautifulSoup
    interesting = ("about", "contact", "team", "advisor", "honeymoon", "wedding",
                   "luxury", "group", "custom", "bespoke", "services", "story",
                   "who-we-are", "meet")
    out: list[str] = []
    try:
        soup = BeautifulSoup(html, "html.parser")
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            if href.startswith(("mailto:", "tel:", "#", "javascript:")):
                continue
            low = href.lower()
            if any(k in low for k in interesting):
                out.append(urljoin(base, href))
    except Exception:
        pass
    # stable order, no duplicates
    seen, uniq = set(), []
    for u in out:
        k = u.rstrip("/")
        if k not in seen:
            seen.add(k)
            uniq.append(u)
    return uniq[:12]
