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
)


LOCALES = {"us": US, "in": INDIA}


def get(code: str) -> Locale:
    if code not in LOCALES:
        raise SystemExit(f"unknown locale {code!r}; have: {', '.join(LOCALES)}")
    return LOCALES[code]
