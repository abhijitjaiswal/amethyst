"""Skymi fit score.

The weights come from the brief. The judgement the brief asks for — "do not
blindly apply the numbers" — is in the qualifiers below: rules that catch the
cases where the arithmetic would be misleading. Each one exists because
scoring the raw signals alone produced a wrong answer:

  * a page that mentions honeymoons once, in a list of twelve trip types, is
    not a honeymoon specialist, so a lone keyword hit on a large generic site
    counts for less than the same hit on a focused one;
  * a site with almost no text scores low on everything for lack of evidence
    rather than lack of fit, so it is capped rather than rejected;
  * a company with no contact route of any kind is not actionable however good
    the fit, which is a hard ceiling rather than a deduction.

fit_reason is assembled from the evidence that actually fired, so it says
something specific about that company rather than restating the rubric.
"""
from __future__ import annotations

from dataclasses import dataclass

from .extraction import Facts, is_wrong_door
from .icp import ICP

# The active profile. Set once at startup by main.py; None keeps the original
# travel behaviour so nothing that imports this module in isolation breaks.
ACTIVE: ICP | None = None


def use(profile: ICP) -> None:
    global ACTIVE
    ACTIVE = profile

WEIGHTS = {
    "honeymoon": 20,
    "destination_weddings": 20,
    "luxury_travel": 15,
    "custom_itineraries": 15,
    "group_travel": 10,
    "adventure_travel": 10,
    "small_business": 10,
    "international": 5,
    "visual_storytelling": 5,
}

PENALTIES = {
    "flights_only": -20,
    "corporate_only": -20,
    "large_enterprise": -15,
    "no_personalisation": -10,
    "no_decision_maker": -10,
    "no_contact": -10,
}

# Phrases that mean the business sells the thing a keepsake video cannot dress
# up — a seat, not a journey.
FLIGHT_ONLY = ("cheap flights", "flight deals", "airfare only", "ticketing services",
               "book your flight", "air tickets")
CORPORATE_ONLY = ("corporate travel", "business travel program", "travel policy",
                  "duty of care", "expense report")
LARGE = ("offices worldwide", "global network of", "fortune 500", "publicly traded",
         "thousands of employees", "nationwide branches")
PERSONALISATION = ("itinerar", "we plan", "we design", "consultation", "tailor",
                   "custom", "bespoke", "hand-pick", "curated", "your trip",
                   "work with you", "travel advisor", "trip planning")


@dataclass
class Score:
    fit_score: int
    fit_reason: str
    positives: list[str]
    negatives: list[str]


def score(f: Facts, page_text_lower: str = "") -> Score:
    pos: list[str] = []
    neg: list[str] = []
    total = 0

    # Weight by how strongly the site sells the thing, not by how long the site
    # is. A dedicated /destination-weddings page is the business; a single
    # mention in a services list is a capability. The earlier proxy for this was
    # total page length, which halved the score of any site with seven pages —
    # 37% of them — for no reason connected to fit.
    keys = [s.key for s in ACTIVE.signals] if ACTIVE else [
        "honeymoon", "destination_weddings", "luxury_travel",
        "custom_itineraries", "group_travel", "adventure_travel"]
    for key in keys:
        if f.flags.get(key):
            strength = (f.specialty_strength or {}).get(key, "strong")
            w = ACTIVE.weight(key, WEIGHTS.get(key, 10)) if ACTIVE else WEIGHTS[key]
            if strength == "passing":
                w = w // 2
            total += w
            pos.append(key if strength != "passing" else f"{key}(passing)")

    if f.small_business:
        total += WEIGHTS["small_business"]; pos.append("small_business")
    elif not f.company_size and f.text_len < 25_000:
        # No size claim on a small site is itself weak evidence of being small.
        total += WEIGHTS["small_business"] // 2; pos.append("likely_small")
    if f.international:
        total += WEIGHTS["international"]; pos.append("international")
    if f.visual_storytelling:
        total += WEIGHTS["visual_storytelling"]; pos.append("visual_storytelling")

    txt = page_text_lower
    if txt:
        if any(s in txt for s in FLIGHT_ONLY) and not f.flags.get("custom_itineraries"):
            total += PENALTIES["flights_only"]; neg.append("flights_focus")
        if any(s in txt for s in CORPORATE_ONLY) and not f.flags.get("honeymoon"):
            total += PENALTIES["corporate_only"]; neg.append("corporate_travel")
        if any(s in txt for s in LARGE):
            total += PENALTIES["large_enterprise"]; neg.append("large_enterprise")
        if not any(s in txt for s in PERSONALISATION):
            total += PENALTIES["no_personalisation"]; neg.append("no_personalisation")
    if f.disqualifiers:
        total += PENALTIES["corporate_only"]; neg.append("disqualifying_copy")

    if not f.decision_maker_name:
        total += PENALTIES["no_decision_maker"]; neg.append("no_decision_maker")
    # A careers@ inbox is deliverable but is not a way to reach this business
    # about buying something, so it must not satisfy "has a contact". Counting
    # it let one agency hold a perfect 100 on `careers.mumbai@` — top of the
    # list, and unreachable. Score what the address can actually do.
    reachable_email = bool(f.business_email) and not is_wrong_door(f.business_email)
    has_contact = bool(reachable_email or f.business_phone or f.company_linkedin)
    if not has_contact:
        total += PENALTIES["no_contact"]; neg.append("no_public_contact")
    if f.business_email and not reachable_email:
        neg.append("only_wrong_door_email")

    # Judgement, not arithmetic ------------------------------------------
    # Too little text to have learned anything. Do not let a thin page score
    # like a bad fit — it is an unknown, and unknowns should not reach a
    # 70-point list.
    if f.text_len < 1200:
        total = min(total, 45); neg.append("insufficient_evidence")
    # Unreachable in any form is not a lead.
    if not has_contact and not f.decision_maker_name:
        total = min(total, 55)

    # In the market we actually searched? The queries name a country, but a
    # query is not evidence — "destination wedding planner India" matches a
    # London agency that sells India as a destination, and three of those
    # reached a qualified list at full score because nothing ever asked.
    #
    # A CAP, not an exclusion: a genuinely local firm can publish a bare site
    # with no address, no ccTLD and no city, and that is an unknown rather than
    # a foreign business. The cap puts it below the bar without deleting it, so
    # it lands in the reviewable band instead of vanishing.
    if not f.country_evidence:
        total = min(total, 60); neg.append("no_in_market_evidence")

    total = max(0, min(100, total))
    return Score(total, reason(f, pos, neg), pos, neg)


LABEL = {
    "honeymoon": "honeymoons",
    "destination_weddings": "destination weddings",
    "luxury_travel": "luxury travel",
    "custom_itineraries": "custom itineraries",
    "group_travel": "group travel",
    "adventure_travel": "adventure and experiential trips",
}


def reason(f: Facts, pos: list[str], neg: list[str]) -> str:
    """One to three sentences, specific to this company.

    Deliberately built from the evidence that fired rather than generated
    freely: a reason that names the wrong specialism is worse than a dull one,
    and this list is meant to be worked from, not read once.
    """
    labels = ({s.key: s.label for s in ACTIVE.signals} if ACTIVE else LABEL)
    focus = [labels[k] for k in pos if k in labels]      # passing mentions excluded
    name = f.company_name or f.domain

    if focus:
        head = f"{name} sells {_join(focus[:3])}"
    else:
        head = f"{name} is a small travel business"

    where = ""
    if f.destinations:
        # The context label belongs to the ICP. Hardcoded, this told marketing
        # agencies they take "trips to Skincare, Beauty and Wellness" — their
        # own client categories read as holiday destinations.
        label = (ACTIVE.context_label if ACTIVE else "destinations")
        phrase = {"destinations": "with trips to",
                  "client_categories": "for clients in",
                  "specialisms": "specialising in"}.get(label, f"across {label} of")
        where = f", {phrase} {_join(f.destinations[:3])}"

    why = (" — trips people already photograph heavily, where a finished "
           "journey video is a keepsake the client keeps and shows other people.")
    if ACTIVE and ACTIVE.pitch.get("why_they_care"):
        why = " — " + ACTIVE.pitch["why_they_care"].strip().rstrip(".") + "."
    if "destination_weddings" in pos or "honeymoon" in pos:
        why = (" — once-in-a-lifetime trips whose clients are the most likely to "
               "share a finished video, which turns each delivery into referral "
               "material rather than a cost.")
    elif "custom_itineraries" in pos:
        why = (" — multi-stop planned routes are exactly what the map animation "
               "renders, so the video is a visual record of the itinerary they "
               "already built.")
    elif "adventure_travel" in pos:
        why = (" — multi-leg, multi-country routes that are hard to convey in "
               "photos alone and read well as an animated map.")

    tail = ""
    if f.owner_name:
        tail = f" Owner-operated ({f.owner_name}), so the buying decision is one conversation."
    elif f.small_business:
        tail = " Small and independent, so a differentiator like this is a decision, not a committee."

    caveat = ""
    if "no_public_contact" in neg:
        caveat = " No public contact route found — reachable only via the site's own form."
    elif not f.business_email:
        caveat = " No published email; phone or the site form is the way in."

    return (head + where + why + tail + caveat).strip()


def _join(items: list[str]) -> str:
    items = [i for i in items if i]
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    return ", ".join(items[:-1]) + " and " + items[-1]
