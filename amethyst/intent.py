"""Buying intent: someone SAYING they need this, rather than merely fitting.

WHY THIS IS A SEPARATE IDEA FROM DISCOVERY

The website pipeline finds businesses that LOOK like a fit — they do the thing,
they are the right size, they publish a contact. That is capability, and
capability is timeless: a site that qualifies today qualified last year.

Intent is the opposite. It is a person saying "we need an agency for this, we
have budget, this month" — worth far more per unit, and worthless three weeks
later. Everything here is shaped by that asymmetry:

  * recency is a MULTIPLIER on the score, not a tiebreak
  * a post nobody has answered beats a post with forty replies
  * a thread where the poster already said "thanks, going with X" is dead,
    however well it matches

WHY IT STILL ENDS IN A DOMAIN

Intent sources yield PEOPLE. This pipeline is keyed on registrable domains all
the way through (see discovery.py) and, more importantly, only knows how to
contact a business at an address that business published. A Reddit username is
neither. So intent is a BRIDGE, not a channel: a post earns attention, and the
poster is resolved to a real company with a real website, which then goes
through the ordinary crawl → extract → score → draft path unchanged.

A post that resolves to no company is dropped rather than pursued. That loses
most posts, and it is the correct trade — the alternative is DMing strangers,
which violates the platform's terms, gets the domain blacklisted, and produces
a lead nobody can follow up through a legitimate channel.

NOTHING HERE WRITES TO A PLATFORM. It reads public content and produces rows.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

# Hosts that are never a company's own site. A poster linking their Instagram
# has not told us who they are in a way the crawler can use.
NOT_A_COMPANY = {
    "reddit.com", "redd.it", "imgur.com", "youtube.com", "youtu.be",
    "twitter.com", "x.com", "instagram.com", "facebook.com", "fb.com",
    "linkedin.com", "tiktok.com", "threads.net", "pinterest.com",
    "medium.com", "substack.com", "notion.so", "notion.site",
    "docs.google.com", "drive.google.com", "forms.gle", "bit.ly", "t.co",
    "github.com", "gitlab.com", "stackoverflow.com", "wikipedia.org",
    "amazon.in", "amazon.com", "flipkart.com", "myntra.com",
    "whatsapp.com", "wa.me", "t.me", "discord.gg", "discord.com",
    "gmail.com", "google.com", "bing.com", "duckduckgo.com",
    "indeed.com", "naukri.com", "glassdoor.com", "wellfound.com",
}

URL_RE = re.compile(r"https?://[^\s<>\])\"']+", re.I)


# How people ask to buy something. This vocabulary is PRODUCT-INDEPENDENT — a
# dentist and a D2C brand write "can anyone recommend" identically — which is
# why it ships as a default instead of being a field every profile must fill.
#
# What IS product-specific is the topic, and every ICP already carries that in
# `relevance`. Requiring both (asking language AND topic) is what stops
# "looking for" matching the entire internet, so an ICP needs no intent block
# at all to get a usable first pass.
DEFAULT_INTENT_PHRASES = [
    "looking for", "recommendations for", "can anyone recommend",
    "any recommendations", "suggest a", "suggestions for", "need help with",
    "need a", "we need", "looking to hire", "want to hire", "help me find",
    "does anyone know a", "anyone know a", "in search of", "shortlisting",
    "evaluating vendors", "request for proposal", "rfp", "looking to work with",
    "any agency that", "any agencies", "which agency", "best agency for",
    "who do you use for", "how do you handle",
]

# The wrong side of the table, and the noise that outnumbers buyers on business
# subreddits by a wide margin. Job seekers and students are the dominant false
# positive; competitors are the dangerous one.
DEFAULT_INTENT_EXCLUDE = [
    "i run an", "i own an", "we are an agency", "our agency", "my agency",
    "i am a freelancer", "i'm a freelancer", "dm me for", "hire me",
    "looking for a job", "looking for job", "need a job", "job hunting",
    "fresher", "freshers", "internship", "intern position", "campus placement",
    "resume review", "cv review", "salary", "ctc", "notice period",
    "am i underpaid", "career advice", "should i switch",
    "promoting my", "check out my", "i built", "launched my",
]

# Evidence that money exists. Also product-independent.
DEFAULT_BUYING_PHRASES = [
    "budget", "retainer", "quote", "quotation", "proposal", "pricing",
    "dm me", "send me", "share your portfolio", "portfolio", "case studies",
    "this quarter", "this month", "asap", "urgently", "deadline",
    "we are hiring", "we're hiring", "paid", "per month", "lakh", "crore",
]


# --------------------------------------------------------------- the signals

@dataclass
class IntentHit:
    """One public post/listing that suggests someone is in the market."""
    source: str                       # "reddit" | "jobs"
    url: str                          # permalink — the evidence, always kept
    title: str
    text: str = ""
    author: str = ""
    created_utc: int = 0
    replies: int = 0                  # comments / applicants — crowdedness
    upvotes: int = 0
    channel: str = ""                 # subreddit, or job board
    author_age_days: int = 0
    author_karma: int = 0
    matched_phrases: list[str] = field(default_factory=list)
    company_domains: list[str] = field(default_factory=list)
    disqualified: str = ""            # non-empty = why it is not a lead

    @property
    def age_hours(self) -> float:
        if not self.created_utc:
            return 1e9
        return max(0.0, (time.time() - self.created_utc) / 3600.0)


# Freshness bands. Deliberately coarse: the difference between 3 and 5 hours is
# noise, the difference between 2 days and 3 weeks is the whole signal.
def recency_multiplier(age_hours: float) -> float:
    if age_hours <= 48:
        return 1.0
    if age_hours <= 24 * 7:
        return 0.8
    if age_hours <= 24 * 21:
        return 0.5
    # Older than three weeks: whatever they needed, they have it or gave up.
    return 0.15


def crowding_multiplier(replies: int) -> float:
    """A busy thread is a worse opportunity, not a better one.

    Forty comments on a "recommend me an agency" post means the poster already
    has forty pitches. The unanswered two-hour-old post is the opening, which
    is the opposite of how engagement is usually read.
    """
    if replies <= 3:
        return 1.0
    if replies <= 15:
        return 0.85
    if replies <= 40:
        return 0.6
    return 0.4


# Accounts too new or too empty to be a real business person. This is the
# dominant false positive on Indian subreddits — throwaway accounts and
# students outnumber buyers heavily.
def author_problem(age_days: int, karma: int) -> str:
    if age_days and age_days < 30:
        return f"account is {age_days}d old"
    if karma and karma < 50:
        return f"only {karma} karma"
    return ""


def _phrase_hits(text: str, phrases: list[str]) -> list[str]:
    """Word-boundary phrase matching.

    The same lesson as the ICP relevance gate: a bare substring match on a
    short word wrecks precision ('cati' matched 'communication' and threw away
    185 of 217 candidates). Multi-word phrases can match plainly; single words
    need boundaries.
    """
    low = text.lower()
    out = []
    for p in phrases:
        p = p.lower().strip()
        if not p:
            continue
        if " " in p:
            if p in low:
                out.append(p)
        elif re.search(rf"\b{re.escape(p)}\b", low):
            out.append(p)
    return out


def company_domains(*texts: str) -> list[str]:
    """Registrable domains that could be the poster's own company.

    Deterministic and deliberately dumb: every URL in the text, minus the hosts
    that are never a company. No guessing a domain from a company NAME — that
    is exactly the fabrication this project refuses to do everywhere else, and
    a wrong guess here would send a real email to a real stranger.
    """
    from .discovery import registrable_domain

    seen: list[str] = []
    for t in texts:
        for raw in URL_RE.findall(t or ""):
            d = registrable_domain(raw.rstrip(".,);"))
            if not d or d in seen:
                continue
            if any(d == n or d.endswith("." + n) for n in NOT_A_COMPANY):
                continue
            seen.append(d)
    return seen


# ------------------------------------------------------------------ scoring

def score_hit(hit: IntentHit, profile) -> int:
    """0-100. Multiplicative, because these factors gate each other.

    An additive score lets a perfect keyword match on a dead three-week-old
    thread outrank a live one, which is precisely backwards for intent.
    """
    intent_phrases = getattr(profile, "intent_phrases", []) or DEFAULT_INTENT_PHRASES
    buying_phrases = getattr(profile, "buying_phrases", []) or DEFAULT_BUYING_PHRASES
    exclude_phrases = (getattr(profile, "intent_exclude", []) or []) + DEFAULT_INTENT_EXCLUDE
    topic_terms = getattr(profile, "relevance", []) or []

    blob = f"{hit.title}\n{hit.text}"
    hit.matched_phrases = _phrase_hits(blob, intent_phrases)

    # A JOB POSTING IS ALREADY THE ASK. Requiring forum language of it was a
    # category error, caught by running the thing: a posting says "Consumer
    # Insights Manager", never "can anyone recommend", so ten of eleven live
    # hits scored zero on "no intent phrase". For this source the posting's
    # existence IS the intent, and the topic gate below does the filtering.
    if hit.source != "jobs" and not hit.matched_phrases:
        hit.disqualified = "no intent phrase"
        return 0

    # Asking about SOMETHING ELSE. "Looking for a good CA" is perfect buying
    # language for a service this profile does not sell, and without this gate
    # the default phrase list matches most of the business internet.
    if topic_terms:
        topic = _phrase_hits(blob, topic_terms)
        if not topic:
            hit.disqualified = "asking, but not about this"
            return 0
        hit.matched_phrases += [t for t in topic if t not in hit.matched_phrases]

    wrong = _phrase_hits(blob, exclude_phrases)
    if wrong:
        # "I run an AI agency, AMA" is the other side of the table. Same idiom
        # as the ICP's `disqualify`: the wrong SHAPE, not a weak fit.
        hit.disqualified = f"wrong side of the table ({wrong[0]})"
        return 0

    prob = author_problem(hit.author_age_days, hit.author_karma)
    if prob:
        hit.disqualified = prob
        return 0

    base = 45
    base += min(25, 10 * len(hit.matched_phrases))          # asking, clearly
    base += 20 if _phrase_hits(blob, buying_phrases) else 0  # budget/timeline
    base += 10 if hit.company_domains else 0                 # resolvable

    # A job posting carries no timestamp we can read, but it is implicitly
    # current: search engines surface open roles and drop filled ones. Applying
    # the recency curve to created_utc=0 would treat every posting as ancient
    # and crush it to 0.15, which is the opposite of the truth.
    fresh = 1.0 if not hit.created_utc else recency_multiplier(hit.age_hours)
    score = base * fresh * crowding_multiplier(hit.replies)
    return max(0, min(100, round(score)))
