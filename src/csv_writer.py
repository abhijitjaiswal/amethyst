"""Writing leads.csv and the two reports.

csv.writer handles quoting and escaping, so a company name containing a comma
or a fit_reason containing a quote cannot corrupt the file. Multi-value fields
are joined with ";" rather than "," for the same reason — a spreadsheet import
should never disagree with the writer about where a column ends.
"""
from __future__ import annotations

import csv
import datetime as dt
from collections import Counter
from pathlib import Path

def columns_for(profile=None) -> list[str]:
    """Boolean columns are the ICP's signals. A dental ICP gets `implants`,
    not `honeymoon` — the CSV describes the market it was built for."""
    if profile is None:
        return list(COLUMNS)
    head = COLUMNS[:COLUMNS.index("honeymoon")]
    tail = COLUMNS[COLUMNS.index("adventure_travel") + 1:]
    return head + profile.csv_columns() + tail


COLUMNS = [
    "company_name", "official_website", "city", "state", "country",
    "owner_name", "decision_maker_name", "decision_maker_role",
    "business_email", "business_phone",
    "decision_maker_linkedin", "company_linkedin", "company_size",
    "specialties", "destinations",
    "honeymoon", "destination_weddings", "luxury_travel", "group_travel",
    "custom_itineraries", "adventure_travel",
    "fit_score", "fit_reason", "in_market_evidence",
    "source_urls", "research_date", "status",
]

BOOL_COLS = ["honeymoon", "destination_weddings", "luxury_travel",
             "group_travel", "custom_itineraries", "adventure_travel"]


def write_csv(rows: list[dict], path: Path, profile=None) -> None:
    cols = columns_for(profile)
    bools = profile.csv_columns() if profile else BOOL_COLS
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore",
                           quoting=csv.QUOTE_MINIMAL)
        w.writeheader()
        for r in rows:
            out = {k: r.get(k, "") for k in cols}
            for b in bools:
                out[b] = "TRUE" if r.get(b) else "FALSE"
            w.writerow(out)


# ------------------------------------------------------------------ reports

def _dist(rows: list[dict], key: str, top: int = 15) -> str:
    c = Counter(r.get(key) or "(unknown)" for r in rows)
    return "\n".join(f"| {k} | {n} |" for k, n in c.most_common(top))


def write_summary(path: Path, *, discovered: int, researched: int, rejected: int,
                  qualified: list[dict], all_scored: list[dict],
                  dropped_dupes: int, reject_reasons: Counter,
                  limitations: list[str], sources: list[str]) -> None:
    n = len(qualified)
    avg = sum(int(r["fit_score"]) for r in qualified) / n if n else 0
    avg_all = sum(int(r["fit_score"]) for r in all_scored) / len(all_scored) if all_scored else 0
    with_email = sum(1 for r in qualified if r.get("business_email"))
    with_owner = sum(1 for r in qualified if r.get("owner_name"))
    with_li = sum(1 for r in qualified if r.get("company_linkedin") or r.get("decision_maker_linkedin"))
    spec = Counter()
    for r in qualified:
        for s in str(r.get("specialties", "")).split(";"):
            if s.strip():
                spec[s.strip()] += 1

    top20 = sorted(qualified, key=lambda r: -int(r["fit_score"]))[:20]
    lines = [
        "# Skymi lead research — summary",
        "",
        f"Generated {dt.date.today().isoformat()}",
        "",
        "## Counts",
        "",
        "| | |",
        "|---|---|",
        f"| candidates discovered | {discovered} |",
        f"| researched (site fetched) | {researched} |",
        f"| rejected | {rejected} |",
        f"| duplicates collapsed | {dropped_dupes} |",
        f"| **qualified leads (fit >= 70)** | **{n}** |",
        f"| average fit score (qualified) | {avg:.1f} |",
        f"| average fit score (all scored) | {avg_all:.1f} |",
        f"| with a public email | {with_email} ({_pct(with_email, n)}) |",
        f"| with owner/founder identified | {with_owner} ({_pct(with_owner, n)}) |",
        f"| with a LinkedIn URL | {with_li} ({_pct(with_li, n)}) |",
        "",
        "## Top 20 leads",
        "",
        "| # | company | fit | decision maker | email |",
        "|---|---|---|---|---|",
    ]
    for i, r in enumerate(top20, 1):
        lines.append(f"| {i} | [{r['company_name']}]({r['official_website']}) | "
                     f"{r['fit_score']} | {r.get('decision_maker_name','') or '—'} "
                     f"{('('+r['decision_maker_role']+')') if r.get('decision_maker_role') else ''} | "
                     f"{r.get('business_email','') or '—'} |")

    lines += ["", "## Distribution by specialty", "", "| specialty | leads |", "|---|---|"]
    lines += [f"| {k} | {v} |" for k, v in spec.most_common()]
    lines += ["", "## Distribution by state", "", "| state | leads |", "|---|---|", _dist(qualified, "state")]
    lines += ["", "## Most common reasons for rejection", "", "| reason | count |", "|---|---|"]
    lines += [f"| {k} | {v} |" for k, v in reject_reasons.most_common(12)]
    lines += ["", "## Limitations", ""] + [f"- {l}" for l in limitations]
    lines += ["", "## Sources and methods", ""] + [f"- {s}" for s in sources]
    path.write_text("\n".join(lines) + "\n")


def _pct(a: int, b: int) -> str:
    return f"{(100 * a / b):.0f}%" if b else "0%"


def write_top_leads(path: Path, rows: list[dict], n: int = 25) -> None:
    top = sorted(rows, key=lambda r: -int(r["fit_score"]))[:n]
    out = ["# Top prospects by Skymi fit score", "",
           f"Generated {dt.date.today().isoformat()}. "
           f"Every field below was read from the company's own website; blanks mean "
           f"nothing was published, never a guess.", ""]
    for i, r in enumerate(top, 1):
        out += [
            f"## {i}. {r['company_name']} — fit {r['fit_score']}",
            "",
            f"- **Website:** {r['official_website']}",
            f"- **Where:** {', '.join(x for x in [r.get('city',''), r.get('state','')] if x) or '—'}",
            f"- **Decision maker:** {r.get('decision_maker_name','') or '—'}"
            f"{(' — ' + r['decision_maker_role']) if r.get('decision_maker_role') else ''}",
            f"- **Email:** {r.get('business_email','') or '—'}",
            f"- **Phone:** {r.get('business_phone','') or '—'}",
            f"- **LinkedIn:** {r.get('decision_maker_linkedin') or r.get('company_linkedin') or '—'}",
            f"- **Specialties:** {r.get('specialties','') or '—'}",
            "",
            f"**Why Skymi fits:** {r['fit_reason']}",
            "",
        ]
    path.write_text("\n".join(out))
