"""Settings, paths and the vocabulary the pipeline reasons with.

Everything tunable lives here so the other modules stay about mechanism.
No API keys in source — see .env.example.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:                                     # dotenv optional
    pass

ROOT = Path(__file__).resolve().parent.parent
_LOC = os.getenv("AMETHYST_LOCALE", "us")
_ICP = os.getenv("AMETHYST_ICP_NAME", "")
# Each ICP+market pair gets its own cache and output. Sharing them would mean
# one run overwriting another's verified leads and re-crawling everything to
# get them back — the cache is hours of deliberately slow, polite fetching.
# Keyed on the ICP first, because two products aimed at the same market are far
# more different than one product aimed at two markets.
if _ICP:
    _SUFFIX = f"-{_ICP}"
else:
    _SUFFIX = "" if _LOC == "us" else f"-{_LOC}"
CACHE = ROOT / f"cache{_SUFFIX}"
LOGS = ROOT / "logs"
OUTPUT = ROOT / f"output{_SUFFIX}"
PROMPTS = ROOT / "prompts"
for _d in (CACHE, LOGS, OUTPUT):
    _d.mkdir(exist_ok=True)

# ---------------------------------------------------------------- politeness
# A scraper that identifies itself and goes slowly is the difference between
# research and abuse. These are deliberately conservative: the target sites are
# small businesses, often on shared hosting, and none of this is urgent.
USER_AGENT = os.getenv(
    "AMETHYST_USER_AGENT",
    "Amethyst/1.0 (+https://example.test; business research; set AMETHYST_USER_AGENT)",
)
REQUEST_TIMEOUT = float(os.getenv("AMETHYST_TIMEOUT", "20"))
PER_HOST_DELAY = float(os.getenv("AMETHYST_DELAY", "1.5"))   # seconds between hits on one host
MAX_RETRIES = 2
MAX_PAGES_PER_SITE = 7
RESPECT_ROBOTS = os.getenv("AMETHYST_RESPECT_ROBOTS", "1") != "0"

# ---------------------------------------------------------------- extraction
# Which backend turns fetched HTML into structured facts. "heuristic" is
# deterministic and needs no model. "scrapegraphai" uses SmartScraperGraph and
# requires an LLM key — see extraction.py for why it is not the default here.
EXTRACTION_BACKEND = os.getenv("AMETHYST_EXTRACTION", "heuristic")
LOCALE = os.getenv("AMETHYST_LOCALE", "us")          # see locales.py; --locale overrides
LLM_MODEL = os.getenv("AMETHYST_LLM_MODEL", "openai/gpt-4o-mini")
LLM_API_KEY = os.getenv("OPENAI_API_KEY", "")

# ---------------------------------------------------------------- discovery
# Deliberately many angles rather than one rich source: a single directory
# skews hard toward whoever pays that directory, and the brief asks for small
# owner-operated firms, which are exactly the ones missing from paid listings.
SEARCH_QUERIES: list[str] = [
    '"boutique travel agency" USA',
    '"boutique travel advisor" USA',
    '"independent travel advisor" USA',
    '"honeymoon travel advisor" USA',
    '"honeymoon travel agency" USA',
    '"luxury travel advisor" USA',
    '"luxury travel agency" USA',
    '"destination wedding travel advisor" USA',
    '"destination wedding travel agency" USA',
    '"custom travel advisor" USA',
    '"bespoke travel advisor" USA',
    '"custom itinerary travel agency" USA',
    '"boutique group travel" USA',
    '"adventure travel advisor" USA',
    # long tail, phrased the way these businesses describe themselves
    '"travel advisor" "honeymoon" "destination wedding" -site:instagram.com',
    '"bespoke itineraries" "travel" "our clients" USA',
    '"we plan" "custom itineraries" travel agency United States',
    '"romance travel" specialist agency USA',
    '"small group travel" "curated" agency USA',
    '"private guided" "custom travel" agency USA',
]

# Public directory listing pages. Kept separate because they need their own
# parsing, may be JS-rendered, and must never be crawled behind a login.
DIRECTORY_SEEDS: list[dict] = [
    {"name": "ASTA", "url": "https://www.asta.org/", "note": "public advisor search"},
    {"name": "TravelLeaders", "url": "https://www.travelleaders.com/", "note": "public agent finder"},
]

# ---------------------------------------------------------------- filtering
# Domains that are the wrong shape for this product no matter what they say.
EXCLUDE_DOMAIN_SUBSTRINGS = {
    "expedia", "booking.com", "kayak", "priceline", "orbitz", "travelocity",
    "hotels.com", "airbnb", "vrbo", "tripadvisor", "trivago", "agoda",
    "delta.com", "united.com", "aa.com", "southwest", "jetblue", "alaskaair",
    "marriott", "hilton", "hyatt", "ihg", "wyndham", "accor",
    "amextravel", "cwtsato", "bcdtravel", "carlsonwagonlit", "egencia",
    "concur", "navan", "traveldocs", "costco.com", "aaa.com", "aarp",
    "viator", "getyourguide", "klook", "civitatis",
    # aggregators, listicles and directories are sources, never leads
    "yelp.", "facebook.", "instagram.", "linkedin.", "pinterest.", "tiktok.",
    "youtube.", "twitter.", "x.com", "reddit.", "quora.", "wikipedia.",
    "indeed.", "glassdoor.", "ziprecruiter", "yellowpages", "bbb.org",
    "manta.com", "chamberofcommerce", "birdeye", "thumbtack", "angi.",
    "tripsavvy", "travelandleisure", "cntraveler", "afar.com", "fodors",
    "frommers", "lonelyplanet", "nomadicmatt", "thepointsguy",
    "asta.org", "travelleaders.com", "virtuoso.com", "signaturetravelnetwork",
    "traveller-made", "ensembletravel", "internova", "avoyanetwork",
    "medium.com", "substack.com", "wordpress.com", "blogspot.",
    "gov", "edu", "eventbrite", "meetup.",
}

# Text signals that the business is the wrong kind, checked against page copy.
# Phrases that mean the business IS corporate-first, not that it happens to
# mention corporate work. The first pass used a bare "corporate travel", which
# disqualified 37 companies — most of them leisure agencies listing corporate
# among a dozen services. A business that says "honeymoons, groups, corporate"
# is a lead; one that calls itself a corporate travel agency is not.
DISQUALIFYING_TEXT = [
    "corporate travel agency", "corporate travel management",
    "business travel agency", "business travel management",
    "corporate travel program", "managed travel program",
    "duty of care", "travel risk management", "expense management",
    "gds", "consolidator", "air ticketing only", "visa services only",
    "we are hiring travel agents", "become a travel agent",
    "travel agent training", "host agency",           # sells to agents, not travellers
]

# ---------------------------------------------------------------- specialties
# Keyword evidence. Weighted lists, matched against visible page text; each hit
# records the URL it came from so every boolean in the CSV is traceable.
SPECIALTY_SIGNALS: dict[str, list[str]] = {
    "honeymoon": [
        "honeymoon", "honeymoons", "romantic getaway", "romance travel",
        "anniversary trip", "babymoon", "minimoon",
    ],
    "destination_weddings": [
        "destination wedding", "destination weddings", "wedding abroad",
        "elopement", "elopements", "wedding group travel", "vow renewal",
    ],
    "luxury_travel": [
        "luxury travel", "luxury vacations", "five-star", "5-star",
        "virtuoso", "four seasons preferred", "belmond", "aman ",
        "first class", "villa rental", "private jet", "ultra-luxury",
    ],
    "group_travel": [
        "group travel", "small group", "group tours", "girls trip",
        "family reunion", "multi-generational", "multigenerational",
        "incentive travel", "group departures",
    ],
    "custom_itineraries": [
        "custom itinerar", "bespoke itinerar", "tailor-made", "tailormade",
        "customized itinerar", "personalized itinerar", "hand-crafted",
        "handcrafted itinerar", "designed for you", "trip design",
    ],
    "adventure_travel": [
        "adventure travel", "safari", "trekking", "expedition",
        "experiential travel", "off the beaten", "hiking trip",
        "diving", "galapagos", "patagonia", "kilimanjaro",
    ],
}

# Destinations worth recording — international bias, since that is where a
# journey video has the most to draw.
DESTINATION_SIGNALS = [
    "italy", "greece", "france", "spain", "portugal", "iceland", "ireland",
    "scotland", "croatia", "switzerland", "norway",
    "japan", "thailand", "vietnam", "bali", "indonesia", "india", "maldives",
    "sri lanka", "dubai", "morocco", "egypt", "jordan", "israel",
    "kenya", "tanzania", "south africa", "botswana", "namibia",
    "costa rica", "mexico", "belize", "peru", "argentina", "chile", "brazil",
    "galapagos", "patagonia", "ecuador", "colombia",
    "australia", "new zealand", "fiji", "tahiti", "bora bora",
    "caribbean", "st. lucia", "turks and caicos", "jamaica", "bahamas",
    "hawaii", "alaska", "antarctica", "europe", "africa", "asia",
]

SMALL_BUSINESS_SIGNALS = [
    "family-owned", "family owned", "woman-owned", "women-owned",
    "independent agency", "boutique agency", "small team",
    "i started", "i founded", "my passion", "our small team",
    "solo advisor", "one-woman", "one-man",
]

VISUAL_STORYTELLING_SIGNALS = [
    "instagram.com/", "our gallery", "photo gallery", "trip photos",
    "client photos", "travel diaries", "trip journal", "our blog",
    "youtube.com/", "vimeo.com/",
]

# Pages worth looking at on a candidate's own site.
# Discovery keeps whatever the search engine returns, and search engines return
# surprises — the pilot surfaced a political blog. A candidate must show a
# travel word in its domain, title or snippet before it is worth a crawl.
TRAVEL_RELEVANCE_WORDS = [
    "travel", "trip", "tour", "voyage", "journey", "vacation", "holiday",
    "getaway", "honeymoon", "wedding", "safari", "cruise", "itinerar",
    "destination", "adventure", "explore", "wander", "roam", "passport",
    "escape", "excursion", "jetset", "globe", "nomad", "sojourn",
]

# Paths worth trying on any business site, in yield order. Measured over 436
# crawled sites: home 399, about 144, contact 132, about-us 117, contact-us
# 105, services 79, and everything below that in single digits.
#
# ORDER IS LOAD-BearING because the crawl stops at MAX_PAGES_PER_SITE, so a
# rich site exits before it reaches the tail. It is the SPARSE sites that pay
# for every entry here — at per_host_delay each, a path that cannot exist costs
# 1.5s and one pointless request to somebody else's server.
GENERIC_PATHS = [
    "", "about", "about-us", "contact", "contact-us", "services",
    "our-story", "team", "our-team", "meet-the-team",
]

# Vertical-specific paths, NOT probed by default. These were in the generic
# list, which meant every B2B agency, SaaS company and consultancy was asked
# for /honeymoons and /destination-weddings — 7 paths that can never exist for
# them, 10.5s of pacing and 7 wasted requests per sparse site. Across 436 sites
# they produced 45 pages in total, all of them on travel businesses.
#
# An ICP that wants them asks for them (see set_candidate_paths).
# "advisors" is here rather than in the generic list because a travel ADVISOR
# is a vertical role; across 436 sites it produced 4 pages and our-advisors
# none. Keeping it in this list is what makes the default below genuinely
# lossless — an earlier draft dropped both and still claimed otherwise.
TRAVEL_PATHS = [
    "advisors", "our-advisors",
    "honeymoon", "honeymoons", "weddings", "destination-weddings",
    "luxury-travel", "group-travel", "custom-travel",
]

# The default keeps every path the previous version probed, so amethyst on its
# own behaves exactly as before and no existing travel run regresses.
CANDIDATE_PATHS = GENERIC_PATHS + TRAVEL_PATHS


@dataclass
class Settings:
    """Run-time knobs. Kept as an object so main.py can override per command."""
    target_leads: int = 100
    min_fit_score: int = 70
    max_candidates: int = 600
    extraction_backend: str = EXTRACTION_BACKEND
    locale: str = LOCALE
    profile: object = None
    respect_robots: bool = RESPECT_ROBOTS
    per_host_delay: float = PER_HOST_DELAY
    queries: list[str] = field(default_factory=lambda: list(SEARCH_QUERIES))


SETTINGS = Settings()
