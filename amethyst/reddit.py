"""Reading Reddit, and only reading it.

THE LINE THIS MODULE DOES NOT CROSS

Reddit's terms permit reading public content through the API. They prohibit
using that content to send unsolicited messages, and essentially every
subreddit worth watching bans vendor promotion outright. So there is no post,
no comment and no DM anywhere in this file, and there must never be one: an
automated pitch gets the account banned and can get the sending DOMAIN
blacklisted sitewide — a permanent cost for a handful of leads.

What this produces is IntentHits. A human decides what, if anything, happens
next, and the intended next step is not a Reddit reply at all but the ordinary
pipeline: resolve the poster's company, crawl its site, draft to the address it
published. See intent.py.

AUTH

A registered script app (reddit.com/prefs/apps) gives ~100 requests/minute:

    export REDDIT_CLIENT_ID=...
    export REDDIT_CLIENT_SECRET=...

Without them this falls back to the public .json endpoints, which are heavily
rate-limited and refuse datacenter IPs outright. The fallback is honest about
being a fallback rather than silently returning nothing.
"""
from __future__ import annotations

import logging
import os
import time

import httpx

from .config import SETTINGS, USER_AGENT
from .intent import IntentHit, company_domains

log = logging.getLogger("reddit")

API = "https://oauth.reddit.com"
PUBLIC = "https://www.reddit.com"
TOKEN_URL = "https://www.reddit.com/api/v1/access_token"

# Reddit rejects the default httpx agent outright and rate-limits generic ones
# hard. Identifying properly is both required and the polite thing.
UA = os.getenv("REDDIT_USER_AGENT") or USER_AGENT

_token: tuple[str, float] | None = None      # (token, expires_at)


def _access_token() -> str | None:
    """Application-only OAuth. Returns None when no credentials are set."""
    global _token
    cid, secret = os.getenv("REDDIT_CLIENT_ID"), os.getenv("REDDIT_CLIENT_SECRET")
    if not (cid and secret):
        return None
    if _token and _token[1] > time.time() + 60:
        return _token[0]
    try:
        r = httpx.post(TOKEN_URL, auth=(cid, secret),
                       data={"grant_type": "client_credentials"},
                       headers={"User-Agent": UA}, timeout=20)
        r.raise_for_status()
        d = r.json()
        _token = (d["access_token"], time.time() + int(d.get("expires_in", 3600)))
        return _token[0]
    except Exception as e:
        log.warning("reddit auth failed (%s); falling back to public JSON", e)
        return None


def _get(path: str, params: dict) -> dict | None:
    tok = _access_token()
    if tok:
        url, headers = f"{API}{path}", {"Authorization": f"bearer {tok}", "User-Agent": UA}
    else:
        url, headers = f"{PUBLIC}{path}.json", {"User-Agent": UA}
    try:
        r = httpx.get(url, params=params, headers=headers, timeout=25,
                      follow_redirects=True)
        if r.status_code == 429:
            log.warning("rate limited; backing off")
            time.sleep(5)
            return None
        if r.status_code == 403 and not tok:
            log.warning("reddit refused the public endpoint (403). Set "
                        "REDDIT_CLIENT_ID/REDDIT_CLIENT_SECRET for the API.")
            return None
        r.raise_for_status()
        return r.json()
    except Exception as e:
        log.warning("reddit %s failed: %s", path, e)
        return None


def _hit(child: dict) -> IntentHit:
    d = child.get("data", {})
    text = d.get("selftext", "") or ""
    return IntentHit(
        source="reddit",
        url=f"https://www.reddit.com{d.get('permalink', '')}",
        title=d.get("title", "") or "",
        text=text,
        author=d.get("author", "") or "",
        created_utc=int(d.get("created_utc") or 0),
        replies=int(d.get("num_comments") or 0),
        upvotes=int(d.get("score") or 0),
        channel=d.get("subreddit", "") or "",
        # The poster's own links are the bridge to a real company.
        company_domains=company_domains(text, d.get("url_overridden_by_dest", "")),
    )


def _author_facts(hit: IntentHit) -> None:
    """Account age and karma, which is how throwaways are filtered.

    One extra request per author. Worth it: on Indian business subreddits the
    dominant false positive is a three-day-old account, and no amount of
    keyword tuning separates that from a real buyer.
    """
    if not hit.author or hit.author in ("[deleted]", "AutoModerator"):
        hit.disqualified = "no author"
        return
    d = _get(f"/user/{hit.author}/about", {})
    if not d:
        return
    a = d.get("data", {})
    created = int(a.get("created_utc") or 0)
    if created:
        hit.author_age_days = int((time.time() - created) / 86400)
    hit.author_karma = int(a.get("link_karma") or 0) + int(a.get("comment_karma") or 0)


def search(subreddits: list[str], queries: list[str], window: str = "month",
           per_query: int = 25, want_author: bool = True) -> list[IntentHit]:
    """Recent posts matching the profile's intent queries.

    sort=new throughout, deliberately. Reddit's "relevance" sort buries a
    two-hour-old post under a popular year-old one, and for intent the old post
    is worthless however relevant — whoever wrote it has long since hired
    someone.
    """
    delay = float(SETTINGS.per_host_delay)
    out: dict[str, IntentHit] = {}
    scope = "+".join(s.strip().lstrip("r/") for s in subreddits if s.strip())
    for q in queries:
        d = _get(f"/r/{scope}/search", {
            "q": q, "restrict_sr": "on", "sort": "new", "t": window,
            "limit": per_query, "raw_json": 1,
        })
        time.sleep(delay)
        if not d:
            continue
        for child in d.get("data", {}).get("children", []):
            h = _hit(child)
            if not h.url or h.url in out:
                continue
            if child.get("data", {}).get("removed_by_category"):
                continue                        # removed by mods; not actionable
            out[h.url] = h
        log.info("r/%s  %-45s -> %d", scope[:20], q[:45], len(out))

    hits = list(out.values())
    if want_author:
        for h in hits:
            _author_facts(h)
            time.sleep(delay / 2)
    return hits


def resolved_author_sites(hits: list[IntentHit]) -> None:
    """Second chance at a company: the author's profile description.

    Many people who ask for a vendor do not link their company in the post but
    do have it on their profile. One request per author who is otherwise a dead
    end, and it materially changes how many posts become usable leads.
    """
    delay = float(SETTINGS.per_host_delay)
    for h in hits:
        if h.company_domains or h.disqualified or not h.author:
            continue
        d = _get(f"/user/{h.author}/about", {})
        time.sleep(delay / 2)
        if not d:
            continue
        sub = d.get("data", {}).get("subreddit", {}) or {}
        h.company_domains = company_domains(
            sub.get("public_description", ""), sub.get("description", ""))
