"""CLI: discover → research → score → export, or `run` for all four.

Each stage persists its output under cache/, so any stage can be re-run alone
and the pipeline resumes rather than restarts. That is not a nicety here: a
full pass fetches several hundred small business websites, and losing that to
a crash or a throttle would be the difference between a ten-minute retry and
an hour.
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import json
import logging
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from . import discovery, research, extraction, scoring, deduplication, csv_writer, outreach, locales, icp as icp_mod, mailer
from .research import _atomic_write
from .config import CACHE, LOGS, OUTPUT, SETTINGS
from .extraction import Facts, visible_text

RESEARCHED = CACHE / "researched.json"
SCORED = CACHE / "scored.json"


def setup_logging(verbose: bool = True) -> None:
    LOGS.mkdir(exist_ok=True)
    logfile = LOGS / f"run-{dt.datetime.now():%Y%m%d-%H%M%S}.log"
    fmt = "%(asctime)s %(levelname)-7s %(name)-11s %(message)s"
    logging.basicConfig(level=logging.INFO, format=fmt,
                        handlers=[logging.FileHandler(logfile),
                                  logging.StreamHandler(sys.stdout)])
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.info("logging to %s", logfile)


# ------------------------------------------------------------------ stages

def cmd_discover(args) -> None:
    cands = discovery.discover(args.count or SETTINGS.max_candidates)
    print(f"discovered {len(cands)} candidate domains -> {discovery.CANDIDATES_FILE}")


def _derived_reddit_queries(profile) -> list[str]:
    """Search terms when the profile configures none.

    Reddit search is AND-ish across terms, so pairing one asking-phrase with
    one topic word is what actually returns rows; querying the asking-phrase
    alone returns the whole subreddit, and querying both full lists returns
    nothing. Capped at 12 — each is a network round trip with a 1.5s pace.
    """
    from .intent import DEFAULT_INTENT_PHRASES

    topics = [s.label for s in profile.signals if s.label][:4] or profile.relevance[:4]
    asks = ["looking for", "recommendations for", "any agency that"]
    return [f'"{a}" {t}' for t in topics for a in asks][:12]


def cmd_intent(args) -> None:
    """Find people ASKING, and bridge them into the ordinary pipeline.

    The output is deliberately two things:
      * intent.csv — every hit, freshest first, including the ones that go no
        further. A post that cannot be resolved to a company is still worth a
        human's eyes; silently dropping it is the mistake this project has
        already made once with wrong-door contacts.
      * new rows in candidates.json — the resolvable ones, tagged with their
        source, so `research`/`score`/`export` treat them like any other
        candidate and contact happens only through a published address.
    """
    import csv as _csv

    from . import intent as intent_mod

    log = logging.getLogger("main")
    profile = getattr(SETTINGS, "profile", None)
    if not profile:
        raise SystemExit("intent needs a profile: pass --icp <name>.")
    if not profile.has_intent:
        raise SystemExit(
            f"{profile.name} has no usable `intent:` block, so there is nothing "
            "to search.\nIt needs `phrases` plus at least one of `subreddits` "
            "or `job_queries` — see icp/TEMPLATE.yaml.")

    hits: list[intent_mod.IntentHit] = []
    want = (args.source or "all").lower()
    loc = locales.get(SETTINGS.locale)

    # Everything below falls back to a default when the profile says nothing,
    # so `intent` works on a profile written before this existed.
    subs = profile.subreddits or list(loc.subreddits)
    rq = profile.reddit_queries or _derived_reddit_queries(profile)
    jq = profile.intent_job_queries(loc.country)

    if want in ("all", "reddit") and subs:
        from . import reddit
        if not (os.getenv("REDDIT_CLIENT_ID") and os.getenv("REDDIT_CLIENT_SECRET")):
            # Measured, not assumed: the keyless path returns 403 from an
            # ordinary machine. Say so before spending two minutes proving it.
            log.warning("no REDDIT_CLIENT_ID/REDDIT_CLIENT_SECRET — Reddit will "
                        "almost certainly refuse (403). Create a 'script' app at "
                        "reddit.com/prefs/apps, or run --source jobs, which needs "
                        "no credentials.")
        log.info("reddit: r/%s", " r/".join(subs))
        hits += reddit.search(subs, rq, window=args.window)
        reddit.resolved_author_sites([h for h in hits if h.source == "reddit"])

    if want in ("all", "jobs") and jq:
        from . import jobs
        hits += jobs.search(jq)

    for h in hits:
        h.fit = intent_mod.score_hit(h, profile)          # type: ignore[attr-defined]

    # Freshest first, then strongest. Recency leads because intent decays; a
    # 20-day-old perfect match is worth less than a live decent one.
    hits.sort(key=lambda h: (h.age_hours if h.created_utc else 0, -getattr(h, "fit", 0)))

    OUTPUT.mkdir(parents=True, exist_ok=True)
    out = OUTPUT / "intent.csv"
    with out.open("w", newline="", encoding="utf-8") as fh:
        w = _csv.writer(fh)
        w.writerow(["intent_score", "age_hours", "source", "channel", "title",
                    "url", "author", "replies", "company_domains",
                    "matched", "not_pursued_because"])
        for h in hits:
            w.writerow([getattr(h, "fit", 0),
                        "" if not h.created_utc else round(h.age_hours, 1),
                        h.source, h.channel, h.title[:160], h.url, h.author,
                        h.replies, ";".join(h.company_domains),
                        ";".join(h.matched_phrases), h.disqualified])

    # --- the bridge -----------------------------------------------------
    existing = {c.domain: c for c in discovery.load_candidates()}
    added = 0
    for h in hits:
        if h.disqualified or getattr(h, "fit", 0) < args.min_intent:
            continue
        for dom in h.company_domains:
            if dom in existing:
                continue
            existing[dom] = discovery.Candidate(
                domain=dom, url=f"https://{dom}/", title=h.title[:120],
                snippet=h.text[:300], query=f"intent:{h.source}", source=h.source,
                intent_url=h.url, intent_ts=h.created_utc,
                intent_quote=(h.title or h.text)[:200],
                intent_score=int(getattr(h, "fit", 0)))
            added += 1
    discovery.save_candidates(list(existing.values()))

    pursued = sum(1 for h in hits if not h.disqualified and getattr(h, "fit", 0) >= args.min_intent)
    print(f"\n  {len(hits)} intent hits -> {out}")
    print(f"  {pursued} above the intent bar; {added} new company domain(s) queued")
    print(f"  {sum(1 for h in hits if h.disqualified)} recorded but not pursued "
          f"(unresolvable employer, wrong side of the table, or throwaway account)")
    if added:
        print(f"\n  next: amethyst research --icp {profile.name}")


def cmd_research(args) -> None:
    log = logging.getLogger("main")
    cands = discovery.load_candidates()
    if not cands:
        print("no candidates; run discover first")
        return
    limit = args.limit or len(cands)
    backend = extraction.get_backend(SETTINGS.extraction_backend)

    done: dict[str, dict] = {}
    if RESEARCHED.exists() and not args.fresh:
        done = json.loads(RESEARCHED.read_text())

    todo = [c for c in cands if c.domain not in done][:limit]
    log.info("researching %d sites (%d already cached)", len(todo), len(done))

    def one(domain: str) -> tuple[str, dict]:
        """All of a domain's work on one thread, so the per-host delay in
        research.py still applies to that host. Concurrency here is across
        DIFFERENT small businesses, which is the polite kind."""
        try:
            site = research.research_site(domain, use_cache=not args.fresh)
            facts = backend.extract(site)
            text = " ".join(visible_text(pg.html) for pg in site.pages
                            if pg.status == 200 and pg.html).lower()
            return domain, {"facts": _facts_to_dict(facts), "ok": site.ok,
                            "error": site.error, "_text_len": len(text),
                            "_text": text[:200_000]}
        except Exception as e:                       # one bad site must not end the run
            log.warning("research failed for %s: %s", domain, e)
            return domain, {"facts": None, "ok": False,
                            "error": f"{type(e).__name__}: {e}"}

    workers = max(1, args.workers)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(one, c.domain): c.domain for c in todo}
        for i, fut in enumerate(as_completed(futures), 1):
            domain, rec = fut.result()
            done[domain] = rec
            log.info("[%3d/%d] %-4s %-38s %s", i, len(todo),
                     "ok " if rec.get("ok") else "SKIP", domain,
                     (rec.get("error") or "")[:50])
            if i % 20 == 0:
                _atomic_write(RESEARCHED, json.dumps(done).encode())
    _atomic_write(RESEARCHED, json.dumps(done).encode())
    ok = sum(1 for v in done.values() if v.get("ok"))
    print(f"researched {len(done)} domains ({ok} reachable) -> {RESEARCHED}")


def cmd_score(args) -> None:
    if not RESEARCHED.exists():
        print("nothing researched yet")
        return
    done = json.loads(RESEARCHED.read_text())
    rows, rejects = [], Counter()

    for domain, rec in done.items():
        if not rec.get("facts"):
            rejects["site unreachable"] += 1
            continue
        f = _dict_to_facts(rec["facts"])
        text = rec.get("_text", "")
        s = scoring.score(f, text)

        if not rec.get("ok"):
            rejects["site unreachable"] += 1
            continue
        if f.disqualifiers:
            rejects[f"disqualifying copy ({f.disqualifiers[0]})"] += 1
        if not any(f.flags.values()):
            rejects["no travel specialisation found"] += 1
        if s.fit_score < SETTINGS.min_fit_score:
            rejects[f"below threshold ({s.fit_score})"] += 1

        rows.append(_row(f, s))

    _atomic_write(SCORED, json.dumps({"rows": rows, "rejects": dict(rejects)}, indent=1).encode())
    q = [r for r in rows if int(r["fit_score"]) >= SETTINGS.min_fit_score]
    print(f"scored {len(rows)} companies; {len(q)} at or above {SETTINGS.min_fit_score}")


def cmd_export(args) -> None:
    if not SCORED.exists():
        print("nothing scored yet")
        return
    blob = json.loads(SCORED.read_text())
    rows, rejects = blob["rows"], Counter(blob.get("rejects", {}))

    kept, dropped = deduplication.dedupe(rows)
    qualified = sorted([r for r in kept if int(r["fit_score"]) >= SETTINGS.min_fit_score],
                       key=lambda r: -int(r["fit_score"]))

    out = qualified[:SETTINGS.target_leads]
    csv_writer.write_csv(out, OUTPUT / "leads.csv", getattr(SETTINGS, "profile", None))
    csv_writer.write_top_leads(OUTPUT / "top_leads.md", qualified, 25)
    csv_writer.write_summary(
        OUTPUT / "research_summary.md",
        discovered=len(discovery.load_candidates()),
        researched=len(json.loads(RESEARCHED.read_text())) if RESEARCHED.exists() else 0,
        rejected=len(rows) - len(qualified),
        qualified=out, all_scored=kept, dropped_dupes=len(dropped),
        reject_reasons=rejects,
        limitations=LIMITATIONS, sources=SOURCES)
    print(f"wrote {len(out)} leads -> {OUTPUT/'leads.csv'}")
    if len(qualified) < SETTINGS.target_leads:
        print(f"NOTE: only {len(qualified)} met the fit>={SETTINGS.min_fit_score} bar; "
              f"the threshold was NOT lowered to reach {SETTINGS.target_leads}.")


def cmd_cache(args) -> None:
    """Integrity check, and repair by re-fetching only what is missing.

    The cache is the expensive artefact — hours of deliberately slow, polite
    crawling — and it is now the thing most worth protecting. Writes are atomic
    and page records are gzipped and de-duplicated behind pointers, but none of
    that helps if damage is silent. This makes it visible and fixable.
    """
    import glob, gzip, json as _json
    from pathlib import Path
    from .research import PAGES, _load_page_html, research_site

    dangling, content = [], 0
    for f in glob.glob(str(PAGES / "*.gz")):
        try:
            rec = _json.loads(gzip.decompress(Path(f).read_bytes()))
        except Exception:
            dangling.append(f)
            continue
        if "alias_of" in rec:
            if not (PAGES / rec["alias_of"]).exists():
                dangling.append(f)
        else:
            content += 1

    wanted: set[str] = set()
    for f in glob.glob(str(CACHE / "sites" / "*.json")):
        for pg in _json.loads(Path(f).read_text())["pages"]:
            wanted.add(pg["url"])
    missing = [u for u in wanted if not _load_page_html(u)]

    print(f"  page records with content : {content}")
    print(f"  dangling/unreadable       : {len(dangling)}")
    print(f"  pages referenced by sites : {len(wanted)}")
    print(f"  of those, missing         : {len(missing)}")

    if args.repair:
        for f in dangling:
            Path(f).unlink(missing_ok=True)
        print(f"  removed {len(dangling)} unusable records")
        doms = sorted({u.split("/")[2].replace("www.", "") for u in missing if "//" in u})
        print(f"  re-fetching {len(doms)} affected sites…")
        for d in doms:
            try:
                research_site(d, use_cache=True)
            except Exception as e:
                logging.getLogger("main").warning("repair failed for %s: %s", d, e)
        still = [u for u in wanted if not _load_page_html(u)]
        print(f"  missing after repair      : {len(still)}")


def cmd_outreach(args) -> None:
    """Draft the emails. Sends nothing, and creates nothing in Gmail — that is
    the Apps Script's job, and it stops at drafts too."""
    from pathlib import Path as _P
    if getattr(SETTINGS, "profile", None):
        outreach.use(SETTINGS.profile)
    drafts = outreach.build(OUTPUT / "leads.csv", limit=args.limit,
                            min_score=args.min_score or SETTINGS.min_fit_score)
    if not drafts:
        print("no sendable leads (a lead needs a published email)")
        return
    out, preview = outreach.write(drafts, review_only=args.review)
    print(f"drafted {len(drafts)} messages")
    print(f"  {out}")
    print(f"  {preview}   <- read this first")
    print("nothing has been sent, and nothing exists in Gmail yet.")


def cmd_drafts(args) -> None:
    """Put outreach.csv into a real mailbox as DRAFTS. Cannot send."""
    import csv as _csv
    src = OUTPUT / "outreach.csv"
    if not src.exists():
        print(f"no outreach.csv in {OUTPUT.name} — run `outreach` first")
        return
    rows = list(_csv.DictReader(src.open()))
    profile = getattr(SETTINGS, "profile", None)
    sender_name = (profile.sender.get("name", "") if profile else "")

    if args.eml:
        out = OUTPUT / "eml"
        sender = args.sender or (profile.sender.get("email", "") if profile else "") \
            or input("  from address: ").strip()
        n = mailer.write_eml(rows, out, sender, sender_name, args.limit)
        print(f"wrote {n} .eml files -> {out}")
        print("open one to read it in a real client; drag them into a mail app to send by hand")
        return

    print(f"  {len(rows)} messages in {src.name}"
          + (f", creating the first {args.limit}" if args.limit else ""))
    print("  these become DRAFTS. Nothing is sent — IMAP has no verb for it.")
    res = mailer.create_drafts(rows, sender_name, args.limit, args.dry_run)
    if res.errors:
        for e in res.errors[:5]:
            print(f"  ! {e}")
    if res.created:
        print(f"created {res.created} drafts in '{res.folder}' — open your webmail and read them")
    elif not args.dry_run:
        print("no drafts created")


def cmd_run(args) -> None:
    t0 = time.time()
    cmd_discover(args)
    cmd_research(args)
    cmd_score(args)
    cmd_export(args)
    print(f"pipeline finished in {time.time()-t0:.0f}s")


# ------------------------------------------------------------------ mapping

def _facts_to_dict(f: Facts) -> dict:
    d = f.__dict__.copy()
    return d


def _dict_to_facts(d: dict) -> Facts:
    f = Facts(domain=d.get("domain", ""))
    for k, v in d.items():
        if hasattr(f, k):
            setattr(f, k, v)
    return f


def _signal_keys() -> list[str]:
    profile = getattr(SETTINGS, "profile", None)
    if profile:
        return [sig.key for sig in profile.signals]
    return ["honeymoon", "destination_weddings", "luxury_travel",
            "group_travel", "custom_itineraries", "adventure_travel"]


def _row(f: Facts, s: scoring.Score) -> dict:
    return {
        "_domain": f.domain,
        "company_name": f.company_name,
        "official_website": f.website,
        "city": f.city, "state": f.state, "country": f.country or "United States",
        "owner_name": f.owner_name,
        "decision_maker_name": f.decision_maker_name,
        "decision_maker_role": f.decision_maker_role,
        "business_email": f.business_email,
        "business_phone": f.business_phone,
        "decision_maker_linkedin": f.decision_maker_linkedin,
        "company_linkedin": f.company_linkedin,
        "company_size": f.company_size,
        "specialties": ";".join(f.specialties),
        "destinations": ";".join(f.destinations),
        # Signal columns come from the ACTIVE profile. These were hardcoded to
        # the travel names, so every non-travel ICP wrote FALSE in every
        # boolean column while `specialties` listed the signals that had in
        # fact fired — the CSV contradicted itself, and only the JSON export
        # put the two side by side clearly enough to notice.
        **{k: f.flags.get(k, False) for k in _signal_keys()},
        "fit_score": s.fit_score,
        "fit_reason": s.fit_reason,
        # What said this business is in the market we searched. Blank is the
        # interesting value: it caps the score, so the reason must be visible.
        "in_market_evidence": ";".join(f.country_evidence),
        "source_urls": ";".join(f.source_urls[:6]),
        "research_date": dt.date.today().isoformat(),
        "status": "NEW",
    }


LIMITATIONS = [
    "Extraction is deterministic, not model-read: every field is copied verbatim from a "
    "fetched page or left blank. That removes any possibility of a hallucinated email or "
    "name, and it means facts stated only in an image, a PDF or a JavaScript-rendered "
    "widget are missed.",
    "No LLM API key is available in this deployment, so ScrapeGraphAI's SmartScraperGraph "
    "path is implemented and selectable but was not used. Search, crawling and parsing use "
    "the same installed stack.",
    "Sites that are entirely client-rendered return little text to a plain HTTP fetch. They "
    "score low for lack of evidence rather than lack of fit, and are capped rather than "
    "rejected so they can be revisited with a browser renderer.",
    "robots.txt is honoured and requests are paced, so some sites are skipped by their own "
    "instruction rather than by judgement.",
    "Decision-maker detection needs a name adjacent to an explicit role word. Sites that "
    "present their team only as photographs, or as first names alone, yield no person.",
    "LinkedIn URLs are recorded only where the company publishes them on its own site. "
    "Nothing behind LinkedIn's login was accessed.",
    "Company size is recorded only where stated in words; it is never inferred.",
]

SOURCES = [
    "DuckDuckGo web search via `ddgs` (ships with ScrapeGraphAI), 20 query formulations "
    "spanning boutique, honeymoon, destination wedding, luxury, custom, group and "
    "adventure phrasing.",
    "Each candidate's own website — home, about, contact, team/advisors and the "
    "specialty pages — followed from the site's own navigation as well as guessed paths.",
    "Public directory landing pages were seeded but not crawled behind any login or search "
    "form; the brief's requirement not to bypass login walls rules out most of ASTA's and "
    "Travel Leaders' advisor data, which sits behind interactive search.",
    "ScrapeGraphAI 2.1.6 (current API: `from scrapegraphai.graphs import SmartScraperGraph`) "
    "installed and wired as an optional extraction backend.",
]


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="amethyst",
                                description="amethyst — deterministic B2B lead discovery")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name, fn, helptext in [
        ("discover", cmd_discover, "search for candidate companies"),
        ("research", cmd_research, "fetch and extract each candidate's site"),
        ("score", cmd_score, "apply the profile's fit score"),
        ("export", cmd_export, "write leads.csv and the reports"),
        ("cache", cmd_cache, "check cache integrity (--repair to fix)"),
        ("outreach", cmd_outreach, "draft personalised emails (sends nothing)"),
        ("drafts", cmd_drafts, "put outreach.csv into your mailbox as drafts (cannot send)"),
        ("intent", cmd_intent, "find people ASKING (reddit + job posts), freshest first"),
        ("run", cmd_run, "the whole pipeline"),
    ]:
        sp = sub.add_parser(name, help=helptext)
        sp.add_argument("--count", type=int, default=100, help="target number of leads")
        sp.add_argument("--limit", type=int, default=0, help="cap sites researched this pass")
        sp.add_argument("--fresh", action="store_true", help="ignore the cache")
        sp.add_argument("--workers", type=int, default=8,
                        help="sites fetched in parallel (per-host pacing is unaffected)")
        sp.add_argument("--min-score", type=int, default=0, help="override the fit threshold")
        sp.add_argument("--locale", default="", help="market: us | in")
        sp.add_argument("--icp", default="", help="customer profile, e.g. icp/travel-advisors.yaml")
        sp.add_argument("--eml", action="store_true",
                        help="drafts: write .eml files instead of using IMAP (no password)")
        sp.add_argument("--dry-run", action="store_true", help="drafts: connect to nothing")
        sp.add_argument("--source", default="all", help="intent: reddit | jobs | all")
        sp.add_argument("--window", default="month", help="intent: reddit window (day|week|month)")
        sp.add_argument("--min-intent", type=int, default=45,
                        help="intent: bar for queueing a company for the crawl")
        sp.add_argument("--sender", default="", help="drafts: from address for .eml output")
        sp.add_argument("--review", action="store_true",
                        help="outreach: write a marked, NON-sendable review copy")
        sp.add_argument("--repair", action="store_true",
                        help="cache: delete unusable records and re-fetch what is missing")
        sp.set_defaults(func=fn)

    args = p.parse_args(argv)
    setup_logging()
    if getattr(args, "icp", ""):
        # config computes CACHE and OUTPUT at IMPORT time from AMETHYST_ICP_NAME, and
        # by the time argparse has run those modules are long since loaded — so
        # setting the variable here changed nothing and every stage kept using the
        # default directories. `--icp <other-profile>` therefore read the TRAVEL
        # outreach.csv and would have drafted one product's pitch from another's mailbox.
        #
        # Re-exec with the variable set rather than rebinding a dozen module
        # globals: paths are derived in several modules, and patching each one
        # afterwards is precisely the kind of half-applied fix that produced this.
        want = Path(str(args.icp)).stem
        if os.environ.get("AMETHYST_ICP_NAME") != want:
            os.environ["AMETHYST_ICP_NAME"] = want
            os.execve(sys.executable, [sys.executable, "-m", "amethyst.main", *sys.argv[1:]],
                      os.environ)
        profile = icp_mod.load(args.icp)
        scoring.use(profile)
        extraction.use_icp(profile)
        SETTINGS.profile = profile
        SETTINGS.queries = list(profile.queries)
        SETTINGS.min_fit_score = profile.min_fit_score
    SETTINGS.locale = args.locale or SETTINGS.locale
    extraction.set_locale(SETTINGS.locale)
    loc = locales.get(SETTINGS.locale)
    if not getattr(args, "icp", ""):
        SETTINGS.queries = list(loc.queries)
    if args.count:
        SETTINGS.target_leads = args.count
    if args.min_score:
        SETTINGS.min_fit_score = args.min_score
    args.func(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
