"""Job postings as buying intent.

WHY THIS IS THE STRONGER SIGNAL

A company hiring for the role your product serves has done the thing a forum
post only talks about: got budget approved, written a spec, and named a
manager. It is public, it is meant to be found, and — the part that matters
architecturally — a careers page usually lives on the COMPANY'S OWN DOMAIN,
which is the identity this pipeline is keyed on. A Reddit post needs a bridge;
a careers page IS the bridge.

WHAT THIS DELIBERATELY DOES NOT DO

Job aggregators (Indeed, Naukri, LinkedIn, Glassdoor) forbid scraping and
block it. None are fetched here. The search backend is asked for job pages, and
only results that resolve to a company's own site are kept as leads.

Postings hosted on an ATS (greenhouse, lever, keka, darwinbox…) are recorded
but NOT resolved to a company domain, because doing so means guessing that
"boards.greenhouse.io/acmelabs" is "acmelabs.com". That guess is wrong often
enough to send a real email to an unrelated business, and guessing contact
details is the one thing this project refuses to do anywhere.
"""
from __future__ import annotations

import logging
import re
import time

from .config import SETTINGS
from .discovery import get_backend, registrable_domain
from .intent import NOT_A_COMPANY, IntentHit

log = logging.getLogger("jobs")

# Applicant tracking systems. A hit here is real intent but an unresolvable
# company, so it is reported and not pursued.
ATS_HOSTS = (
    "greenhouse.io", "lever.co", "workable.com", "ashbyhq.com", "teamtailor.com",
    "smartrecruiters.com", "recruitee.com", "bamboohr.com", "jobvite.com",
    "icims.com", "workday.com", "myworkdayjobs.com", "zohorecruit.com",
    "freshteam.com", "keka.com", "darwinbox.in", "darwinbox.com",
    "hirist.tech", "instahyre.com", "cutshort.io", "apna.co",
)

# Job boards, aggregators and staffing firms. Excluded because they are NOT
# the employer — the whole point of this source is that a careers page
# identifies the company hiring, and an aggregator identifies only itself.
#
# The first live run queued `bayt.com` as a lead for a role at MIRAL, which is
# the same failure as queueing `reddit.com` for a post: the platform mistaken
# for the party. Some of these also forbid scraping outright.
BLOCKED = (
    # aggregators / boards
    "indeed.", "naukri.", "linkedin.", "glassdoor.", "monster.", "shine.com",
    "timesjobs.", "simplyhired.", "ziprecruiter.", "bayt.com", "grabjobs.",
    "placementindia.", "internshala.", "freshersworld.", "iimjobs.",
    "foundit.", "jobsora.", "jooble.", "careerjet.", "talent.com", "adzuna.",
    "neuvoo.", "jobstreet.", "seek.com", "totaljobs.", "reed.co.uk",
    "brightnetwork.", "jobs.com", "careerbuilder.", "dice.com", "wellfound.",
    "angel.co", "workindia.", "updazz.", "jobhai.", "quikr.", "olx.",
    # staffing and executive search — they hire FOR someone else
    "michaelpage.", "roberthalf.", "randstad.", "adecco.", "manpower",
    "hays.", "kornferry.", "heidrick.", "spencerstuart.", "abcconsultants.",
    "careergroupcompanies.", "teamlease.", "quesscorp.",
)

# "400+ Brand Manager Jobs", "Top 20 Agencies Hiring" — a listing or a
# listicle, not one company's opening.
LISTING_RE = re.compile(r"\b\d{2,}\+?\s|\btop\s+\d+\b|\bjobs\s+in\b|\bvacancies\s+in\b", re.I)

CAREERS_HINTS = ("career", "careers", "jobs", "job", "openings", "vacancy",
                 "vacancies", "hiring", "join-us", "join_us", "work-with-us",
                 "we-are-hiring", "opportunities")


def _is_ats(domain: str) -> bool:
    return any(domain == h or domain.endswith("." + h) for h in ATS_HOSTS)


def _looks_like_a_posting(url: str, title: str, snippet: str) -> bool:
    """A careers PAGE, not an article about hiring trends.

    Cheap and shallow on purpose — the crawler will read the page properly
    later. This only avoids paying to fetch obvious noise.
    """
    blob = f"{url} {title} {snippet}".lower()
    return any(h in blob for h in CAREERS_HINTS)


def search(queries: list[str], per_query: int = 15,
           backend_name: str = "ddgs") -> list[IntentHit]:
    """Find job postings for the roles a profile cares about.

    Queries come from the ICP (`intent.job_queries`) so a market-research tool
    looks for "consumer insights manager" while a dental product looks for
    "practice manager" — the same retargeting story as everything else here.
    """
    backend = get_backend(backend_name)
    delay = float(SETTINGS.per_host_delay)
    out: dict[str, IntentHit] = {}

    for q in queries:
        try:
            results = backend.search(q, per_query)
        except Exception as e:
            log.warning("job search failed for %r: %s", q, e)
            results = []
        time.sleep(delay)

        kept = 0
        for r in results:
            url = r.get("url", "")
            dom = registrable_domain(url)
            if not dom or url in out:
                continue
            if any(b in dom for b in BLOCKED):
                continue                      # aggregators that forbid fetching
            if not _looks_like_a_posting(url, r.get("title", ""), r.get("snippet", "")):
                continue
            if LISTING_RE.search(r.get("title", "")):
                continue                      # a jobs INDEX, not one opening

            hit = IntentHit(
                source="jobs",
                url=url,
                title=r.get("title", ""),
                text=r.get("snippet", ""),
                channel=dom,
                # A posting is "now" in a way a forum post is not — search
                # engines surface current openings and drop filled ones — but
                # there is no timestamp to read, so it is left at 0 and the
                # recency multiplier is bypassed for this source.
                created_utc=0,
            )
            if _is_ats(dom):
                # Real intent, unresolvable employer. Reported, not pursued.
                hit.disqualified = f"posting on {dom} — employer not resolvable without guessing"
            elif any(dom == n or dom.endswith("." + n) for n in NOT_A_COMPANY):
                continue
            else:
                hit.company_domains = [dom]        # their own careers page
            out[url] = hit
            kept += 1
        log.info("jobs  %-45s -> %d kept", q[:45], kept)

    return list(out.values())
