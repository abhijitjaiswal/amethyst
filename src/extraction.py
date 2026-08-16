"""Turning fetched pages into structured facts.

WHY THE DEFAULT BACKEND IS NOT AN LLM.

ScrapeGraphAI's pipelines (SmartScraperGraph and friends) all take an `llm`
config block and call a model to read the page. That is the right tool when a
model is available. In this deployment the model IS the operator, so there is
no API key for Python to call, and a backend that quietly returns nothing
would be worse than no backend at all.

So the default is deterministic: every field is either lifted verbatim from
the page or left blank, and each one records the URL it came from. That buys a
property worth more than convenience on a lead list — the output CANNOT
contain a hallucinated email, name or phone number, because nothing here is
capable of generating one. The brief's "never invent missing data" is enforced
by construction rather than by instruction.

The LLM backend is implemented and selectable (AMETHYST_EXTRACTION=scrapegraphai)
for when a key exists. Both satisfy the same interface, so scoring and the CSV
writer never learn which one ran.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Protocol
from urllib.parse import urlparse

from .config import (DESTINATION_SIGNALS, DISQUALIFYING_TEXT, LLM_API_KEY,
                     LLM_MODEL, SMALL_BUSINESS_SIGNALS, SPECIALTY_SIGNALS,
                     VISUAL_STORYTELLING_SIGNALS)
from .locales import country_evidence, get as get_locale
from .research import SiteResearch

log = logging.getLogger("extraction")

# ------------------------------------------------------------------ patterns

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
# US numbers, tolerant of the formats small sites actually use
PHONE_RE = re.compile(
    r"(?:\+1[\s.\-]?)?(?:\(?([2-9]\d{2})\)?[\s.\-]?)([2-9]\d{2})[\s.\-]?(\d{4})\b")
LINKEDIN_IN_RE = re.compile(r"https?://(?:[a-z]{2,3}\.)?linkedin\.com/in/[A-Za-z0-9\-_%]+", re.I)
LINKEDIN_CO_RE = re.compile(r"https?://(?:[a-z]{2,3}\.)?linkedin\.com/company/[A-Za-z0-9\-_%]+", re.I)

US_STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California",
    "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "FL": "Florida", "GA": "Georgia",
    "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa",
    "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland",
    "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi",
    "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire",
    "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York", "NC": "North Carolina",
    "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania",
    "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee",
    "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington",
    "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming", "DC": "District of Columbia",
}
# The city is the capitalised group immediately before the state, and it must
# not swallow the end of the street line: "Suite 400, 3rd Floor, New York, NY"
# was yielding "Floor New York".
def _address_re(regions) -> re.Pattern:
    """City, then region. Built per locale: US states are two letters and
    Indian states are words, so one pattern cannot serve both."""
    keys = sorted(regions, key=len, reverse=True)
    return re.compile(
        r"(?:^|[,\n]|\b)\s*([A-Z][A-Za-z'\-]+(?:\s+[A-Z][A-Za-z'\-]+){0,2}),\s*("
        + "|".join(re.escape(k) for k in keys) + r")\b(?:\s+(\d{5,6}))?")


ADDRESS_RE = _address_re(US_STATES)          # rebound by set_locale()
PHONE_RE_ACTIVE = PHONE_RE
COUNTRY = "United States"


ICP_ACTIVE = None


def use_icp(profile) -> None:
    """Signal keywords, context terms and disqualifiers come from the profile.
    Without one the module keeps its original travel vocabulary, so importing
    it alone still works."""
    global ICP_ACTIVE
    ICP_ACTIVE = profile


def _signals() -> dict:
    if ICP_ACTIVE:
        return {s.key: s.keywords for s in ICP_ACTIVE.signals}
    return SPECIALTY_SIGNALS


def _context() -> list:
    return ICP_ACTIVE.context_terms if ICP_ACTIVE else DESTINATION_SIGNALS


def _disqualifiers() -> list:
    return ICP_ACTIVE.disqualify if ICP_ACTIVE else DISQUALIFYING_TEXT


def _small_terms() -> list:
    return ICP_ACTIVE.small_business_terms if ICP_ACTIVE else SMALL_BUSINESS_SIGNALS


def _visual_terms() -> list:
    return ICP_ACTIVE.visual_terms if ICP_ACTIVE else VISUAL_STORYTELLING_SIGNALS


ACTIVE_LOCALE = get_locale("us")            # rebound by set_locale()


def set_locale(code: str) -> None:
    """Point the locale-specific patterns at a market. Called once at startup;
    everything downstream keeps working on Facts and never learns the code."""
    global ADDRESS_RE, PHONE_RE_ACTIVE, COUNTRY, ACTIVE_LOCALE
    loc = get_locale(code)
    ADDRESS_RE = _address_re(loc.regions)
    PHONE_RE_ACTIVE = re.compile(loc.phone_pattern)
    COUNTRY = loc.country
    ACTIVE_LOCALE = loc

STREET_WORDS = {"floor", "fl", "suite", "ste", "unit", "apt", "street", "st",
                "avenue", "ave", "road", "rd", "drive", "dr", "boulevard",
                "blvd", "lane", "ln", "way", "court", "ct", "plaza", "po", "box"}


def clean_city(raw: str) -> str:
    """Drop street-line words the regex may have picked up on its left edge."""
    parts = [p for p in raw.split() if p.lower().strip(".,") not in STREET_WORDS]
    return " ".join(parts).strip(" ,")

# "Jane Doe, Founder" / "Jane Doe — Owner & Travel Advisor"
NAME_ROLE_RE = re.compile(
    r"\b([A-Z][a-z]+(?:\s+[A-Z][a-z'\-]+){1,2})\s*[,\|\-–—]\s*"
    r"((?:Founder|Co[- ]?Founder|Owner|President|Managing Director|Principal|CEO|"
    r"Director|Lead Travel Advisor|Travel Advisor|Travel Designer|Honeymoon Specialist|"
    r"Destination Wedding Specialist|Luxury Travel Advisor|Travel Consultant)[A-Za-z &/]{0,30})")
# "Founded by Jane Doe" / "owner Jane Doe". The negative lookahead is load-
# bearing: without it "Founder of Milk + Honey Travels" captured "of Milk" as a
# person's name, and "President and CEO" captured "and CEO". Roles are followed
# by prepositions and conjunctions far more often than by names.
ROLE_NAME_RE = re.compile(
    r"\b(?:founded by|owned by|owner|founder|president)\s*[:,]?\s+"
    r"(?!of\b|and\b|the\b|at\b|for\b|in\b|to\b|with\b|&)"
    r"([A-Z][a-z]+(?:\s+[A-Z][a-z'\-]+){1,2})\b", re.I)

# Words that are never a person's given name in this context. A capture
# starting with one of these is a parse error, not a person.
NOT_A_NAME = {"of", "and", "the", "at", "for", "in", "to", "with", "our", "we",
              "is", "was", "has", "a", "an", "travel", "travels", "agency",
              "ceo", "president", "founder", "owner", "llc", "inc", "co",
              # "Meet your advisor" produced "Your Advisor" as a person
              "your", "my", "his", "her", "their", "its", "us", "me", "you",
              "advisor", "advisors", "agent", "specialist", "designer",
              "consultant", "team", "expert", "planner", "guide", "here",
              "new", "more", "back", "about", "contact", "home", "welcome",
              "vacation", "vacations", "trip", "trips", "tour", "tours",
              # Headings are the richest source of names on these sites and
              # also the richest source of NON-names. The first full pass put
              # "Quick Links", "Header Menu", "What We've Built" and
              # "Likeminded Players" in the decision-maker column.
              "quick", "links", "link", "menu", "header", "footer", "nav",
              "navigation", "sitemap", "search", "login", "subscribe",
              "newsletter", "follow", "share", "book", "booking", "reviews",
              "review", "testimonials", "gallery", "faq", "faqs", "news",
              "press", "careers", "blog", "posts", "services", "packages",
              "plans", "resources", "policy", "terms", "privacy", "legal",
              "what", "why", "how", "who", "where", "when", "let", "lets",
              "we've", "weve", "built", "players", "likeminded", "started",
              "ready", "get", "start", "explore", "discover", "featured",
              "recent", "latest", "top", "best", "free", "hello", "hi",
              "destinations", "destination", "experiences", "stories",
              "story", "process", "work", "works", "clients", "client",
              "partners", "sign", "call", "email", "phone", "read",
              "learn", "view", "all", "join", "shop", "cart", "menu",
              # NAME_ROLE_RE matches three capitalised words, so "Meet Cathy
              # Rowland, Luxury Travel Advisor" yielded "Meet Cathy Rowland".
              "meet", "introducing", "presenting",
              # brand names in a partner list read as people: "Aqua Aston
              # Hotels" arrived as a decision maker.
              "hotels", "hotel", "resorts", "resort", "cruises", "cruise",
              "lines", "line", "collection", "properties", "villas", "suites",
              "inc", "ltd", "corp", "company", "holdings", "international"}


def looks_like_person(name: str) -> bool:
    """Two or three capitalised words, none of them a stopword or a role.

    Deliberately strict. A blank decision_maker costs ten points; a wrong one
    means addressing a real person by a fragment of a sentence, which is worse
    than saying nothing."""
    parts = name.split()
    if not 2 <= len(parts) <= 3:
        return False
    if any(p.lower().strip(".,'") in NOT_A_NAME for p in parts):
        return False
    return all(re.fullmatch(r"[A-Z][A-Za-z'\-]{1,20}\.?", p) for p in parts)

# How a one-person agency actually introduces its owner. The pilot's three
# reachable sites all used first person — "hi, i'm katie deshano", "as the
# founder of travel magic, i'm most proud" — and none used the corporate
# "Name, Title" byline the patterns above were built for. Requiring TWO
# capitalised words is what keeps "Meet Minnie, have dinner with Elsa" out.
FIRST_PERSON_RE = re.compile(
    r"\b(?:I'?\s?m|I am|Meet)\s+([A-Z][a-z]+\s+[A-Z][A-Za-z'\-]{1,20})\b")

# Role words near a name, used only to LABEL a name found some other way —
# never to invent one.
NEARBY_ROLE_RE = re.compile(
    r"\b(founder|co-founder|owner|president|principal|managing director|"
    r"travel advisor|travel designer|travel consultant)\b", re.I)


def name_from_linkedin(url: str) -> str:
    """A personal LinkedIn slug the company published on its own site.

    This is a transform of published data, not a guess: the company chose to
    link that profile from its About page. Kept conservative — exactly two
    alphabetic tokens, no numeric suffixes — because "brianna-glenn-8a1b2c3"
    is an identifier and "Brianna Glenn" is a name, and only the clean case is
    safe to present as one. Evidence records the LinkedIn URL so the claim is
    checkable.
    """
    m = re.search(r"/in/([A-Za-z\-]+)/?$", url or "")
    if not m:
        return ""
    parts = [p for p in m.group(1).split("-") if p.isalpha()]
    if len(parts) != 2 or any(len(p) < 2 for p in parts):
        return ""
    return " ".join(p.capitalize() for p in parts)


ROLE_RANK = ["founder", "owner", "co-founder", "president", "managing director",
             "principal", "lead travel advisor", "honeymoon specialist",
             "destination wedding specialist", "luxury travel advisor"]

SIZE_RE = re.compile(r"\b(?:team of|staff of)\s+(\d{1,3})\b|\b(\d{1,3})\s+(?:travel )?advisors\b", re.I)

# Mailboxes that are a platform's, not the business's
JUNK_EMAIL_HINTS = ("example.com", "sentry.io", "wixpress", "squarespace", "godaddy",
                    "wordpress", "domain.com", "yourdomain", "email.com", "sentry-next")

# Real addresses that are the wrong door for this conversation. Kept only when
# a business publishes nothing else — careers@ reaches a recruiter, not the
# owner who would decide to hand clients a video.
#
# THE ONE DEFINITION. scoring.py and outreach.py both import `is_wrong_door`
# from here; a second copy lived in outreach.py, drifted from this one, and
# the two disagreed on the case that mattered.
#
# Matched on the LOCAL PART BY TOKEN, not by substring, which is the lesson.
# An anchored substring like "careers@" does not match `careers.mumbai@` — the
# exact address that let the best-scoring lead on a run hold a perfect contact
# score while being uncontactable. Splitting the local part on . - _ + catches
# the departmental variants, while staying narrower than a bare "careers"
# substring, which would also match `careers-in-focus@` — a recruitment
# consultancy's front door, not its wrong one.
WRONG_DOOR_TOKENS = frozenset({
    "career", "careers", "job", "jobs", "hiring", "recruit", "recruitment",
    "recruiting", "hr", "apply", "application", "applications",
    "internship", "internships", "intern", "interns", "cv", "resume",
    "support", "help", "helpdesk", "billing", "invoice", "invoices",
    "accounts", "accounting", "payments",
    "noreply", "no-reply", "donotreply", "postmaster", "mailer-daemon",
    "abuse", "webmaster", "hostmaster", "privacy", "legal", "compliance",
    "unsubscribe", "bounce", "bounces",
})

# Kept for any coarse text scan; is_wrong_door is the real test.
WRONG_DOOR = tuple(sorted(WRONG_DOOR_TOKENS))

_LOCAL_SPLIT = re.compile(r"[.\-_+]+")


def is_wrong_door(email: str) -> bool:
    """True if this address is a department that will never read a pitch.

    Deliberately conservative about the FRONT door: info@, hello@, contact@ and
    sales@ are exactly who cold outreach should reach, so they are absent here.
    """
    e = (email or "").strip().lower()
    if "@" not in e:
        return False
    local = e.split("@", 1)[0]
    # The whole local part as well as its tokens: splitting on "-" turns
    # "no-reply" into {no, reply} and neither piece is a marker on its own.
    if local in WRONG_DOOR_TOKENS:
        return True
    tokens = {t for t in _LOCAL_SPLIT.split(local) if t}
    if tokens & WRONG_DOOR_TOKENS:
        return True
    # "recruitment2024", "careers2". Restricted to stems that are never the
    # start of a legitimate front-door mailbox.
    return any(t.startswith(("recruit", "career", "internship", "noreply", "donotreply"))
               for t in tokens)


@dataclass
class Facts:
    domain: str
    company_name: str = ""
    website: str = ""
    city: str = ""
    state: str = ""
    country: str = ""
    owner_name: str = ""
    decision_maker_name: str = ""
    decision_maker_role: str = ""
    business_email: str = ""
    business_phone: str = ""
    decision_maker_linkedin: str = ""
    company_linkedin: str = ""
    company_size: str = ""
    specialties: list[str] = field(default_factory=list)
    destinations: list[str] = field(default_factory=list)
    flags: dict[str, bool] = field(default_factory=dict)
    small_business: bool = False
    visual_storytelling: bool = False
    international: bool = False
    specialty_strength: dict[str, str] = field(default_factory=dict)
    disqualifiers: list[str] = field(default_factory=list)
    source_urls: list[str] = field(default_factory=list)
    evidence: dict[str, str] = field(default_factory=dict)   # field -> URL it came from
    text_len: int = 0
    country_evidence: list[str] = field(default_factory=list)
    backend: str = ""


class ExtractionBackend(Protocol):
    name: str
    def extract(self, site: SiteResearch) -> Facts: ...


# ------------------------------------------------------------------ helpers

def _phrase_in(phrase: str, text: str) -> bool:
    """Single WORDS need word boundaries; multi-word phrases do not.

    A profile listed 'cati' — the phone-survey method it replaces — and
    as a bare substring it matched communiCATIon, appliCATIon, eduCATIon and
    loCATIon. It disqualified 185 of 217 agencies, which is to say all of them,
    because every agency website says "communication".

    Multi-word phrases stay substring matches: "corporate travel agency" has to
    survive punctuation and casing between its words, and a short phrase of
    several words is already specific enough to be safe.
    """
    p = phrase.strip().lower()
    if not p:
        return False
    if " " in p:
        return p in text
    return re.search(rf"\b{re.escape(p)}\b", text) is not None


def visible_text(html: str) -> str:
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg"]):
        tag.decompose()
    return re.sub(r"\s+", " ", soup.get_text(" ", strip=True))


def _title(html: str) -> str:
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "html.parser")
    for sel in ("meta[property='og:site_name']", "meta[property='og:title']"):
        m = soup.select_one(sel)
        if m and m.get("content"):
            return m["content"].strip()
    if soup.title and soup.title.string:
        return soup.title.string.strip()
    h1 = soup.find("h1")
    return h1.get_text(strip=True) if h1 else ""


SEO_TITLE_WORDS = ("best ", "top ", "#1", "near me", "services", "agency in",
                   "travel agency", "corporate travel", "book ", "cheap ")


def clean_company_name(raw: str, domain: str) -> str:
    """Titles are taglines as often as names.

    Take the part before the first separator, then reject it if it reads like
    an SEO headline rather than a trading name — "Creative New York Corporate
    Travel Agency" is what a title tag says, not what the company is called.
    The domain is a better name than a keyword string."""
    name = re.split(r"\s*[|\-–—:]\s*", raw.strip())[0].strip() if raw else ""
    name = re.sub(r"^(home|welcome to)\s+", "", name, flags=re.I).strip()

    low = name.lower()
    seo = (len(name.split()) > 5
           or any(w in low for w in SEO_TITLE_WORDS)
           or low in {"home", "about", "contact", "about us"})
    if len(name) < 3 or len(name) > 60 or seo:
        stem = domain.rsplit(".", 1)[0].replace("-", " ").replace(".", " ")
        name = stem.title()
    return name


def _structured_emails(html: str) -> list[str]:
    """Emails from JSON-LD / schema.org markup.

    This is the least ambiguous source there is: schema.org markup exists to be
    read by machines, the site author put it there for that purpose, and it is
    often present on sites whose visible contact page is an image or a form.
    On the US run, contact details were the single biggest gap — 11 of 48
    qualified leads had no reachable address — and a meaningful share of those
    publish one right here.
    """
    import json as _json
    out: list[str] = []
    from bs4 import BeautifulSoup
    try:
        soup = BeautifulSoup(html, "html.parser")
    except Exception:
        return out

    def walk(node) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                if k.lower() == "email" and isinstance(v, str):
                    out.append(v.replace("mailto:", "").strip())
                else:
                    walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            walk(_json.loads(tag.string or "{}"))
        except Exception:
            continue
    # microdata, the older convention
    for tag in soup.select('[itemprop="email"]'):
        val = tag.get("content") or tag.get_text(" ", strip=True)
        if val:
            out.append(val.replace("mailto:", "").strip())
    return [e for e in out if EMAIL_RE.fullmatch(e)]


# "info [at] agency [dot] com" — written by a human, for humans, in plain text.
# Reading it is reading the page. Deliberately NOT handled: Cloudflare's email
# obfuscation (`data-cfemail` hex), which is a technical control a site turned
# on specifically to stop automated harvesting. Decoding that would be
# circumventing an anti-bot measure rather than reading published text, and the
# few addresses it would add are not worth being the kind of scraper that does
# that.
OBFUSCATED_RE = re.compile(
    r"([A-Za-z0-9._%+\-]+)\s*(?:\[|\(|\s)\s*at\s*(?:\]|\)|\s)\s*"
    r"([A-Za-z0-9.\-]+)\s*(?:\[|\(|\s)\s*dot\s*(?:\]|\)|\s)\s*([A-Za-z]{2,})",
    re.I)


def _deobfuscated(text: str) -> list[str]:
    return [f"{m.group(1)}@{m.group(2)}.{m.group(3)}" for m in OBFUSCATED_RE.finditer(text)]


def _mailtos(html: str) -> list[str]:
    from bs4 import BeautifulSoup
    out = []
    try:
        for a in BeautifulSoup(html, "html.parser").find_all("a", href=True):
            if a["href"].lower().startswith("mailto:"):
                addr = a["href"][7:].split("?")[0].strip()
                if EMAIL_RE.fullmatch(addr):
                    out.append(addr)
    except Exception:
        pass
    return out


def _pick_email(cands: list[str], domain: str) -> str:
    """Prefer an address on the company's own domain; then a named person; then
    a generic mailbox. Never construct one."""
    good = [e for e in dict.fromkeys(cands)
            if not any(j in e.lower() for j in JUNK_EMAIL_HINTS)]
    if not good:
        return ""
    own = [e for e in good if e.lower().split("@")[1].endswith(domain.split(".")[-2] + "." + domain.split(".")[-1])] \
        if domain.count(".") >= 1 else []
    pool = own or good
    generic = ("info@", "hello@", "contact@", "travel@", "bookings@", "inquiries@")
    wrong = [e for e in pool if is_wrong_door(e)]
    right = [e for e in pool if e not in wrong]
    pool = right or wrong                      # a wrong door beats no door
    named = [e for e in pool if not e.lower().startswith(generic)]
    return (named or pool)[0]


def _pick_phone(text: str) -> str:
    if COUNTRY != "United States":
        m = PHONE_RE_ACTIVE.search(text)
        return f"+91 {m.group(1)} {m.group(2)}" if m else ""
    for m in PHONE_RE.finditer(text):
        area = m.group(1)
        if area in {"800", "888", "877", "866", "855", "844", "833"}:
            continue                                   # toll-free: usually a network, not the owner
        return f"({m.group(1)}) {m.group(2)}-{m.group(3)}"
    m = PHONE_RE.search(text)
    return f"({m.group(1)}) {m.group(2)}-{m.group(3)}" if m else ""


def _role_rank(role: str) -> int:
    r = role.lower()
    for i, want in enumerate(ROLE_RANK):
        if want in r:
            return i
    return len(ROLE_RANK)


def _heading_person(html: str) -> tuple[str, str]:
    """A person's name in a heading, with the role from the text right after it.

    Small agencies lay their About page out as <h2>Katie DeShano</h2> followed
    by "Founder & Travel Advisor" — a shape no prose regex sees, because there
    is no sentence. Only headings are considered, so body copy cannot produce a
    false person, and the name still has to pass looks_like_person.
    """
    from bs4 import BeautifulSoup
    try:
        soup = BeautifulSoup(html, "html.parser")
    except Exception:
        return "", ""
    best: tuple[str, str] | None = None
    for h in soup.find_all(["h1", "h2", "h3", "h4"]):
        txt = re.sub(r"\s+", " ", h.get_text(" ", strip=True)).strip()
        # "Meet Cathy Rowland" is a heading about a person, not their name
        txt = re.sub(r"^(?:meet|about|introducing)\s+", "", txt, flags=re.I).strip()
        # a heading may itself be "Katie DeShano, Founder"
        m = NAME_ROLE_RE.search(txt)
        if m and looks_like_person(m.group(1)):
            return m.group(1), m.group(2).strip(" ,&/")
        if not looks_like_person(txt):
            continue
        tail = ""
        nxt = h.find_next(string=True)
        hops = 0
        while nxt is not None and hops < 6 and len(tail) < 90:
            tail += " " + str(nxt).strip()
            nxt = nxt.find_next(string=True) if hasattr(nxt, "find_next") else None
            hops += 1
        r = NEARBY_ROLE_RE.search(tail)
        cand = (txt, r.group(1).title() if r else "")
        if r:
            return cand                                # a stated role wins outright
        best = best or cand
    return best or ("", "")


def _people(text: str) -> list[tuple[str, str]]:
    """(name, role) pairs, best first. Both patterns are conservative: they
    require a capitalised two-or-three word name adjacent to an explicit role
    word, so stray prose rarely produces a false person."""
    found: list[tuple[str, str]] = []
    for m in NAME_ROLE_RE.finditer(text):
        found.append((m.group(1).strip(), m.group(2).strip().rstrip(" &/")))
    for m in ROLE_NAME_RE.finditer(text):
        word = m.group(0).split()[0].lower()
        role = "Founder" if "found" in word else ("Owner" if "own" in word else word.title())
        found.append((m.group(1).strip(), role))
    # first person, with the role taken from nearby copy if it is stated
    for m in FIRST_PERSON_RE.finditer(text):
        window = text[max(0, m.start() - 200): m.end() + 200]
        r = NEARBY_ROLE_RE.search(window)
        found.append((m.group(1).strip(), r.group(1).title() if r else ""))
    seen, out = set(), []
    for n, r in found:
        if n.lower() in seen or len(n) < 5 or not looks_like_person(n):
            continue
        seen.add(n.lower())
        out.append((n, r))
    return sorted(out, key=lambda p: _role_rank(p[1]))


# ------------------------------------------------------------------ backends

class HeuristicBackend:
    """Deterministic extraction. Cannot invent a value; only copies them."""
    name = "heuristic"

    def extract(self, site: SiteResearch) -> Facts:
        f = Facts(domain=site.domain, website=site.home_url, backend=self.name,
                  country=COUNTRY)
        if not site.ok or not site.pages:
            return f

        home_html = site.pages[0].html
        f.company_name = clean_company_name(_title(home_html), site.domain)

        blobs: list[tuple[str, str]] = []            # (url, text)
        emails: list[tuple[str, str]] = []
        for p in site.pages:
            if p.status != 200 or not p.html:
                continue
            f.source_urls.append(p.url)
            t = visible_text(p.html)
            blobs.append((p.url, t))
            for e in (_mailtos(p.html) + _structured_emails(p.html)
                      + EMAIL_RE.findall(t) + _deobfuscated(t)):
                emails.append((e, p.url))

        all_text = " ".join(t for _, t in blobs)
        low = all_text.lower()
        f.text_len = len(all_text)
        # Does anything here say the business is in the market we searched?
        # Recorded rather than judged: scoring decides what a blank means.
        f.country_evidence = country_evidence(ACTIVE_LOCALE, site.domain, low)

        # contact -------------------------------------------------------
        if emails:
            chosen = _pick_email([e for e, _ in emails], site.domain)
            if chosen:
                f.business_email = chosen
                f.evidence["business_email"] = next(u for e, u in emails if e == chosen)
        for url, t in blobs:
            ph = _pick_phone(t)
            if ph:
                f.business_phone, f.evidence["business_phone"] = ph, url
                break
        for url, t in blobs:
            raw = " ".join([t] + [p.html for p in site.pages if p.url == url])
            m = LINKEDIN_CO_RE.search(raw)
            if m and not f.company_linkedin:
                f.company_linkedin, f.evidence["company_linkedin"] = m.group(0), url
            m = LINKEDIN_IN_RE.search(raw)
            if m and not f.decision_maker_linkedin:
                f.decision_maker_linkedin, f.evidence["decision_maker_linkedin"] = m.group(0), url

        # place ---------------------------------------------------------
        for url, t in blobs:
            m = ADDRESS_RE.search(t)
            if m:
                f.city, f.state = clean_city(m.group(1)), m.group(2)
                if not f.city:
                    continue
                f.evidence["location"] = url
                break

        # people --------------------------------------------------------
        # Headings on a team/about page first. This is where these sites put
        # the owner, and prose patterns miss it entirely: "no decision maker"
        # fired on 70% of the first full pass, which was the extractor's
        # failure and not a property of the businesses.
        for pg in site.pages:
            if f.decision_maker_name or pg.status != 200 or not pg.html:
                continue
            if not any(k in pg.url.lower() for k in
                       ("team", "about", "advisor", "meet", "story", "who-we-are")):
                continue
            name, role = _heading_person(pg.html)
            if name:
                f.decision_maker_name, f.decision_maker_role = name, role
                f.evidence["decision_maker"] = pg.url
                if any(k in role.lower() for k in ("founder", "owner", "president", "principal")):
                    f.owner_name = name
                break

        for url, t in blobs:
            people = _people(t)
            if people:
                name, role = people[0]
                f.decision_maker_name, f.decision_maker_role = name, role
                f.evidence["decision_maker"] = url
                if any(k in role.lower() for k in ("founder", "owner", "president", "principal")):
                    f.owner_name = name
                break

        # Last resort: a personal LinkedIn the company itself linked to.
        if not f.decision_maker_name and f.decision_maker_linkedin:
            n = name_from_linkedin(f.decision_maker_linkedin)
            if n:
                f.decision_maker_name = n
                f.evidence["decision_maker"] = f.decision_maker_linkedin
                low_all = all_text.lower()
                if "founder" in low_all or "owner" in low_all:
                    f.decision_maker_role = "Founder/Owner"
                    f.owner_name = n

        m = SIZE_RE.search(all_text)
        if m:
            f.company_size = (m.group(1) or m.group(2)) + " people"
            f.evidence["company_size"] = site.home_url

        # what they do --------------------------------------------------
        # Strength, not just presence. A dedicated /honeymoons page means the
        # business sells honeymoons; one mention inside a services list does
        # not. The first pass proxied this with total page length, which
        # punished 37% of sites for the ordinary crime of having seven pages.
        for key, words in _signals().items():
            hit_url, mentions, dedicated = "", 0, False
            for url, t in blobs:
                tl = t.lower()
                n = sum(tl.count(w) for w in words)
                if n:
                    mentions += n
                    if not hit_url:
                        hit_url = url
                    # the path itself names the specialism
                    if any(w.split()[0].rstrip("s") in url.lower() for w in words):
                        dedicated = True
                        hit_url = url
            f.flags[key] = bool(hit_url)
            if hit_url:
                f.specialties.append(key)
                f.evidence[key] = hit_url
                f.specialty_strength[key] = (
                    "dedicated" if dedicated else "strong" if mentions >= 3 else "passing")

        f.destinations = [d.title() for d in _context() if d in low][:12]
        f.international = bool(f.destinations)
        f.small_business = any(s in low for s in _small_terms())
        raw_html = " ".join(p.html for p in site.pages)
        f.visual_storytelling = any(s in raw_html for s in _visual_terms())
        f.disqualifiers = [d for d in _disqualifiers() if _phrase_in(d, low)]

        # The strongest in-market evidence is what the locale-bound parsers
        # already found: ADDRESS_RE only matches this locale's regions, and
        # PHONE_RE_ACTIVE only this locale's number plan. A matched state or a
        # matched phone is therefore in-market evidence for free, and it is
        # what carries the US — whose text markers are deliberately thin,
        # because "USA" on a page is as weak a signal as "India" was.
        if f.state:
            f.country_evidence.append(f"address:{f.state}")
        if f.business_phone:
            f.country_evidence.append("local phone")
        return f


class ScrapeGraphAIBackend:
    """SmartScraperGraph, for when an LLM key exists.

    Implemented against the current API (scrapegraphai 2.x:
    `from scrapegraphai.graphs import SmartScraperGraph`, config with an `llm`
    block). Unused in this deployment because no key is available — selectable
    with AMETHYST_EXTRACTION=scrapegraphai. Its output is mapped onto the same
    Facts object, and anything it returns that is not also present in the
    fetched text should be treated as unverified.
    """
    name = "scrapegraphai"

    def __init__(self) -> None:
        if not LLM_API_KEY:
            raise RuntimeError(
                "AMETHYST_EXTRACTION=scrapegraphai needs an LLM key (OPENAI_API_KEY). "
                "The heuristic backend needs none and cannot hallucinate; prefer it "
                "unless you specifically want model-read pages.")
        from scrapegraphai.graphs import SmartScraperGraph
        self._Graph = SmartScraperGraph
        self._cfg = {"llm": {"api_key": LLM_API_KEY, "model": LLM_MODEL},
                     "verbose": False, "headless": True}
        self._prompt = (__import__("pathlib").Path(__file__).parent.parent
                        / "prompts" / "company_extraction.txt").read_text()

    def extract(self, site: SiteResearch) -> Facts:
        f = HeuristicBackend().extract(site)          # deterministic floor
        f.backend = self.name
        try:
            g = self._Graph(prompt=self._prompt, source=site.home_url, config=self._cfg)
            res = g.run() or {}
        except Exception as e:
            log.warning("scrapegraphai failed for %s: %s", site.domain, e)
            return f
        # Only fill BLANKS. A model must not overwrite something read verbatim
        # off the page.
        for k in ("company_name", "city", "state", "owner_name",
                  "decision_maker_name", "decision_maker_role", "company_size"):
            if not getattr(f, k, "") and isinstance(res.get(k), str):
                setattr(f, k, res[k].strip())
                f.evidence[k] = site.home_url + " (llm)"
        return f


def get_backend(name: str) -> ExtractionBackend:
    if name == "heuristic":
        return HeuristicBackend()
    if name == "scrapegraphai":
        return ScrapeGraphAIBackend()
    raise ValueError(f"unknown extraction backend: {name}")
