"""Per-country settings.

Everything that changes between markets lives here, and nothing else in the
pipeline knows which country it is running against. Scoring, deduplication,
crawling, specialty detection and the CSV are all locale-neutral — which was
worth checking before writing this rather than assuming: the US-specific
surface turned out to be five things, not fifty.

Adding a market is a dict, not a refactor.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Locale:
    code: str
    country: str
    queries: list[str]
    regions: dict[str, str]                 # code/name -> canonical name
    phone_pattern: str
    exclude: set[str] = field(default_factory=set)
    currency_hint: str = ""
    # Positive evidence that a business actually OPERATES in this market.
    #
    # Without this the locale only shaped the parsers — which regex reads an
    # address, which reads a phone — and nothing ever asked whether the
    # business was in the target country at all. A `--locale in` run therefore
    # returned UK and US agencies at full score: they matched the queries
    # (which merely contain the word "India"), published a contactable email,
    # and were never asked to prove where they are.
    cctlds: tuple[str, ...] = ()
    evidence_terms: tuple[str, ...] = ()
    # Where this market's small businesses actually ask for vendors. A default
    # so the intent pass works with no configuration; a profile can override.
    # Chosen for where BUYERS post, not where peers do — r/marketing is mostly
    # other agencies, which is the wrong side of the table.
    subreddits: tuple[str, ...] = ()


# ---------------------------------------------------------------- US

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

US = Locale(
    code="us",
    country="United States",
    queries=[
        '"boutique travel agency" USA', '"boutique travel advisor" USA',
        '"independent travel advisor" USA', '"honeymoon travel advisor" USA',
        '"honeymoon travel agency" USA', '"luxury travel advisor" USA',
        '"luxury travel agency" USA', '"destination wedding travel advisor" USA',
        '"destination wedding travel agency" USA', '"custom travel advisor" USA',
        '"bespoke travel advisor" USA', '"custom itinerary travel agency" USA',
        '"boutique group travel" USA', '"adventure travel advisor" USA',
        '"travel advisor" "honeymoon" "destination wedding" -site:instagram.com',
        '"bespoke itineraries" "travel" "our clients" USA',
        '"we plan" "custom itineraries" travel agency United States',
        '"romance travel" specialist agency USA',
        '"small group travel" "curated" agency USA',
        '"private guided" "custom travel" agency USA',
    ],
    regions=US_STATES,
    # North American Numbering Plan
    phone_pattern=r"(?:\+1[\s.\-]?)?(?:\(?([2-9]\d{2})\)?[\s.\-]?)([2-9]\d{2})[\s.\-]?(\d{4})\b",
    subreddits=("smallbusiness", "Entrepreneur", "askmarketing", "consulting",
                "startups", "ecommerce"),
    cctlds=(".us",),
    # ".com" is deliberately absent: it is the default TLD everywhere and
    # proves nothing. Nor are "USA" and "America" — a page saying so is as weak
    # a signal as "India" was on the other locale, and for the same reason: it
    # is what a foreign agency SELLING the destination writes. US evidence
    # rests on the state list and NANP numbers, which the parsers already
    # extract and which extraction appends as address:/local phone.
    evidence_terms=(
        "llc", "inc.", "zip code", "ein:", "united states of america",
    ),
    currency_hint="$",
)


# ---------------------------------------------------------------- India

IN_STATES = {
    "Andhra Pradesh": "Andhra Pradesh", "Assam": "Assam", "Bihar": "Bihar",
    "Chhattisgarh": "Chhattisgarh", "Goa": "Goa", "Gujarat": "Gujarat",
    "Haryana": "Haryana", "Himachal Pradesh": "Himachal Pradesh",
    "Jharkhand": "Jharkhand", "Karnataka": "Karnataka", "Kerala": "Kerala",
    "Madhya Pradesh": "Madhya Pradesh", "Maharashtra": "Maharashtra",
    "Odisha": "Odisha", "Punjab": "Punjab", "Rajasthan": "Rajasthan",
    "Sikkim": "Sikkim", "Tamil Nadu": "Tamil Nadu", "Telangana": "Telangana",
    "Uttarakhand": "Uttarakhand", "Uttar Pradesh": "Uttar Pradesh",
    "West Bengal": "West Bengal", "Delhi": "Delhi", "Jammu and Kashmir": "Jammu and Kashmir",
    "Ladakh": "Ladakh", "Puducherry": "Puducherry", "Chandigarh": "Chandigarh",
    "Andaman and Nicobar Islands": "Andaman and Nicobar Islands",
}

INDIA = Locale(
    code="in",
    country="India",
    queries=[
        # how the market actually describes itself — "travel advisor" is US
        # phrasing; here it is planner, curator, DMC, or simply "packages"
        '"destination wedding planner" India',
        '"destination wedding" travel company India',
        '"honeymoon packages" boutique India',
        '"honeymoon specialist" travel India',
        '"bespoke travel" India "itineraries"',
        '"luxury travel company" India curated',
        '"luxury travel designer" India',
        '"custom itineraries" travel India "we design"',
        '"boutique travel company" India',
        '"experiential travel" company India',
        '"small group tours" India boutique operator',
        '"travel curator" India',
        # city sweeps — most of these firms are one office in one city
        '"travel company" honeymoon Bengaluru OR Bangalore boutique',
        '"travel company" honeymoon Mumbai boutique',
        '"destination wedding planner" Udaipur OR Jaipur',
        '"travel company" bespoke Delhi OR Gurgaon',
        '"honeymoon" travel company Kerala OR Kochi',
        '"travel company" Chennai OR Hyderabad luxury bespoke',
        '"travel company" Pune OR Ahmedabad boutique itinerary',
        '"Andaman" OR "Maldives" honeymoon specialist India agency',
    ],
    regions=IN_STATES,
    # +91, 10 digits starting 6-9. Written as 98765 43210, 09876543210,
    # +91-98765-43210 and every combination in between.
    phone_pattern=r"(?:\+?91[\s.\-]?)?([6-9]\d{4})[\s.\-]?(\d{5})\b",
    exclude={
        "makemytrip", "goibibo", "yatra.com", "cleartrip", "easemytrip",
        "ixigo", "redbus", "abhibus", "irctc", "paytm", "happyeasygo",
        "thomascook.in", "sotc.in", "coxandkings", "veenaworld", "kesari",
        "flightsbank", "travelguru", "oyorooms", "treebo", "fabhotels",
        "justdial", "sulekha", "indiamart", "tradeindia", "urbanpro",
        "weddingwire", "wedmegood", "shaadisaga", "zankyou",
    },
    currency_hint="₹",
    subreddits=("IndiaBusiness", "StartUpIndia", "indianstartups", "india",
                "bangalore", "mumbai", "IndianFood_Business", "smallbusiness"),
    cctlds=(".in", ".co.in", ".net.in", ".org.in"),
    # STRONG markers only — things a business OUTSIDE India does not put on
    # its site. The country's own name is deliberately absent: "we plan trips
    # to India" is what a LONDON agency writes, and treating it as evidence
    # reproduced the exact bug this field exists to fix. Same for the tourist
    # destinations (Goa, Kerala, Rajasthan, Udaipur) — a foreign operator sells
    # those by name. What survives is tax registration, currency, trade bodies,
    # postal vocabulary, and the cities businesses have OFFICES in rather than
    # sell holidays to.
    evidence_terms=(
        "gstin", "gst no", "gst:", "cin:", "cin :", "u63040", "iata india",
        "iato", "tafi", "adtoi", "ministry of tourism, government",
        "rupees", " inr ", "inr ", "₹", " lakh", " crore",
        "pin code", "pincode", "pin:",
        "bengaluru", "gurugram", "gurgaon", "noida", "navi mumbai",
        "andheri", "bandra", "koramangala", "indiranagar", "whitefield",
        "connaught place", "saket", "hsr layout", "powai", "thane",
    ),
)


LOCALES = {"us": US, "in": INDIA}


def get(code: str) -> Locale:
    if code not in LOCALES:
        raise SystemExit(f"unknown locale {code!r}; have: {', '.join(LOCALES)}")
    return LOCALES[code]


def country_evidence(loc: Locale, domain: str, text: str, limit: int = 4) -> list[str]:
    """What on this site says the business is actually in `loc`.

    Returns the matched markers, not a boolean, so the CSV can show WHY a lead
    was treated as in-market and a wrong call is visible rather than mysterious.

    Cheap and deliberately shallow: a ccTLD, or a term in the page text. It
    answers "is there any reason to think this is an Indian business" — not
    "prove it" — because the penalty it feeds is a cap, not an exclusion.
    """
    found: list[str] = []
    d = (domain or "").lower()
    for tld in loc.cctlds:
        if d.endswith(tld):
            found.append(f"domain{tld}")
            break
    t = (text or "").lower()
    for term in loc.evidence_terms:
        if term in t:
            found.append(term)
            if len(found) >= limit:
                break
    return found
