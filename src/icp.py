"""The Ideal Customer Profile — everything that changes between products.

The pipeline was written for one product in one market, and measuring it
afterwards showed the product-specific part was 6 signal categories, 56
keywords, 15 weights and a list of domains to skip. Vocabulary and numbers.
No logic. So it belongs in a file.

An ICP file answers five questions, and nothing in src/ needs to know the
answers:

  who am I looking for      queries, relevance
  who am I not looking for  exclude_domains, disqualify
  what makes one good       signals (each a weight and its keywords)
  what makes one bad        penalties
  why would they buy        pitch, which feeds fit_reason and the outreach copy

THE LLM IS THE OPERATOR, NOT A DEPENDENCY.

There is no model API here. The reasoning steps — writing an ICP for a new
market, judging a borderline lead, wording an email — are done by whoever runs
this, working with a coding agent in their terminal. So the tool's job is to
hand that agent well-shaped work and take structured answers back:

  icp/TEMPLATE.yaml       an annotated blank an agent fills in
  prompts/make_icp.md     the brief you give the agent to fill it
  `review` command        exports the borderline leads as a packet to judge

That is a deliberate architecture, not a limitation. A deterministic pipeline
that cannot hallucinate, with a human-plus-agent at the three points where
judgement actually matters, beats an autonomous one that invents an email
address at three in the morning.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
ICP_DIR = ROOT / "icp"


@dataclass
class Signal:
    key: str
    weight: int
    keywords: list[str]
    label: str = ""                     # human phrasing for fit_reason
    csv_column: bool = True             # becomes a TRUE/FALSE column


@dataclass
class ICP:
    name: str
    product: str = ""
    website: str = ""            # shown in the footer and linked on the product name
    phone: str = ""              # optional; a founder's direct line in the signature
    sender: dict = field(default_factory=dict)   # who signs the mail — see TEMPLATE
    compliance: str = "can-spam"   # "can-spam" (US recipients) | "none"
    relevance: list[str] = field(default_factory=list)
    queries: list[str] = field(default_factory=list)
    exclude_domains: list[str] = field(default_factory=list)
    disqualify: list[str] = field(default_factory=list)
    signals: list[Signal] = field(default_factory=list)
    penalties: dict[str, int] = field(default_factory=dict)
    context_terms: list[str] = field(default_factory=list)   # e.g. destinations
    context_label: str = "context"
    small_business_terms: list[str] = field(default_factory=list)
    visual_terms: list[str] = field(default_factory=list)
    pitch: dict[str, str] = field(default_factory=dict)
    min_fit_score: int = 70

    # ---- convenience ------------------------------------------------
    @property
    def signal_map(self) -> dict[str, Signal]:
        return {s.key: s for s in self.signals}

    def weight(self, key: str, default: int = 0) -> int:
        s = self.signal_map.get(key)
        return s.weight if s else default

    def csv_columns(self) -> list[str]:
        return [s.key for s in self.signals if s.csv_column]


REQUIRED = ("name", "queries", "signals")


def load(path: str | Path) -> ICP:
    p = Path(path)
    if not p.exists():
        p2 = ICP_DIR / (str(path) if str(path).endswith((".yaml", ".yml")) else f"{path}.yaml")
        if not p2.exists():
            raise SystemExit(f"no ICP at {path!r}. Available: "
                             + ", ".join(sorted(f.stem for f in ICP_DIR.glob('*.yaml'))))
        p = p2
    raw = yaml.safe_load(p.read_text()) or {}

    missing = [k for k in REQUIRED if not raw.get(k)]
    if missing:
        raise SystemExit(
            f"{p.name} is missing: {', '.join(missing)}.\n"
            "An ICP without queries cannot discover anyone, and one without "
            "signals cannot tell a good lead from a bad one — those two are the "
            "whole file. See icp/TEMPLATE.yaml.")

    sigs = []
    for key, body in (raw.get("signals") or {}).items():
        if isinstance(body, list):                     # shorthand: just keywords
            body = {"keywords": body}
        sigs.append(Signal(
            key=key,
            weight=int(body.get("weight", 10)),
            keywords=[k.lower() for k in body.get("keywords", [])],
            label=body.get("label", key.replace("_", " ")),
            csv_column=bool(body.get("csv_column", True)),
        ))
    if not any(s.keywords for s in sigs):
        raise SystemExit(f"{p.name}: every signal has an empty keyword list, so "
                         "nothing can ever match. See icp/TEMPLATE.yaml.")

    return ICP(
        name=raw["name"],
        product=raw.get("product", ""),
        website=(raw.get("website") or "").strip(),
        phone=str(raw.get("phone") or "").strip(),
        sender={k: str(v).strip() for k, v in (raw.get("sender") or {}).items() if v},
        compliance=str(raw.get("compliance", "can-spam")).strip().lower(),
        relevance=[w.lower() for w in raw.get("relevance", [])],
        queries=list(raw["queries"]),
        exclude_domains=[d.lower() for d in raw.get("exclude_domains", [])],
        disqualify=[d.lower() for d in raw.get("disqualify", [])],
        signals=sigs,
        penalties={k: int(v) for k, v in (raw.get("penalties") or {}).items()},
        context_terms=[c.lower() for c in raw.get("context_terms", [])],
        context_label=raw.get("context_label", "context"),
        small_business_terms=[t.lower() for t in raw.get("small_business_terms", [])],
        visual_terms=raw.get("visual_terms", []),
        pitch=raw.get("pitch", {}) or {},
        min_fit_score=int(raw.get("min_fit_score", 70)),
    )


def available() -> list[str]:
    return sorted(f.stem for f in ICP_DIR.glob("*.yaml") if f.stem != "TEMPLATE")
