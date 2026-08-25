"""Collapsing the same company appearing under several sources.

Domain is the primary key, as the brief specifies, and it does most of the
work. Two further passes catch what it misses:

  * host variants — bare vs www, and http vs https, already normalised at
    discovery, plus a merge of `foo.com` with `foo.travel` style siblings when
    the company name matches exactly;
  * name collision — the same agency on two domains (a rebrand, or a
    marketing microsite) shows up as one normalised name with two hosts.

One row per company, keeping the record with the most evidence, because the
richer record is the one worth contacting from.
"""
from __future__ import annotations

import re
from collections import defaultdict

NOISE = re.compile(r"\b(llc|inc|co|company|travel|travels|agency|agencies|"
                   r"vacations|vacation|tours|tour|group|the|and|&)\b", re.I)


def normalise_name(name: str) -> str:
    n = NOISE.sub(" ", (name or "").lower())
    return re.sub(r"[^a-z0-9]+", "", n)


def evidence_weight(row: dict) -> int:
    """How much a record is worth keeping. Contact routes count most: a lead
    you cannot reach is not a better record for having more keywords."""
    w = 0
    w += 30 if row.get("business_email") else 0
    w += 20 if row.get("business_phone") else 0
    w += 15 if row.get("decision_maker_name") else 0
    w += 10 if row.get("company_linkedin") or row.get("decision_maker_linkedin") else 0
    w += 10 if row.get("city") else 0
    w += len(str(row.get("specialties", "")).split(";")) * 2
    w += int(row.get("fit_score", 0)) // 10
    return w


def dedupe(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """Returns (kept, dropped)."""
    by_domain: dict[str, dict] = {}
    dropped: list[dict] = []

    for r in rows:
        d = (r.get("_domain") or "").lower()
        if not d:
            continue
        if d not in by_domain:
            by_domain[d] = r
            continue
        keep, drop = (r, by_domain[d]) if evidence_weight(r) > evidence_weight(by_domain[d]) \
            else (by_domain[d], r)
        by_domain[d] = keep
        drop["_dropped_because"] = f"duplicate domain of {d}"
        dropped.append(drop)

    by_name: dict[str, list[dict]] = defaultdict(list)
    for r in by_domain.values():
        key = normalise_name(r.get("company_name", ""))
        if len(key) >= 6:                       # short keys collide by accident
            by_name[key].append(r)

    kept_domains = set(by_domain)
    for key, group in by_name.items():
        if len(group) < 2:
            continue
        group.sort(key=evidence_weight, reverse=True)
        for loser in group[1:]:
            dom = loser["_domain"]
            if dom in kept_domains:
                kept_domains.discard(dom)
                loser["_dropped_because"] = (
                    f"same company name as {group[0]['_domain']} ({loser['company_name']})")
                dropped.append(loser)

    return [r for d, r in by_domain.items() if d in kept_domains], dropped
