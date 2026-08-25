"""A local web UI. Stdlib only — no framework, no build step, no new packages.

    python -m src.ui            ->  http://127.0.0.1:8765

WHAT IT IS FOR

Crawling stays on the CLI: it is a ten-minute unattended job and a terminal is
the right place for it. This is for the part that benefits from a screen —
reading leads, seeing why each scored what it did, marking what you have acted
on, and calling your terminal agent at the three points where judgement matters.

THE AGENT IS A CONFIGURED COMMAND

There is no model API here. `agent.cmd` in agents.yaml is whatever you use:

    claude -p            codex exec            ollama run llama3

Nothing in this file names a vendor, which is what lets somebody on Cursor use
it without a fork. Every agent action also has a "copy the prompt" path that
works with no CLI at all, so a changed flag or a missing binary degrades to
manual rather than breaking.

SECURITY

Binds 127.0.0.1 and nothing else. This process shells out to a
user-configured command, so a UI reachable from the network would be a remote
code execution hole rather than a convenience. The bind address is not
configurable on purpose.
"""
from __future__ import annotations

import csv
import json
import os
import shlex
import subprocess
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

ROOT = Path(__file__).resolve().parent.parent
UI_DIR = ROOT / "ui"
PORT = int(os.getenv("AMETHYST_UI_PORT", "8765"))
HOST = "127.0.0.1"          # deliberately not configurable — see module docstring

AGENT_CMD = os.getenv("AMETHYST_AGENT_CMD", "claude -p")
AGENT_TIMEOUT = int(os.getenv("AMETHYST_AGENT_TIMEOUT", "180"))

_lock = threading.Lock()


# ------------------------------------------------------------------ data

def markets() -> list[dict]:
    """Every output-* folder that has a leads.csv, plus the default one."""
    out = []
    for d in sorted(ROOT.glob("output*")):
        f = d / "leads.csv"
        if f.exists():
            out.append({"id": d.name, "label": d.name.replace("output", "").lstrip("-") or "us",
                        "rows": sum(1 for _ in f.open()) - 1})
    return out


def leads(market: str) -> list[dict]:
    f = ROOT / market / "leads.csv"
    if not f.exists():
        return []
    rows = list(csv.DictReader(f.open()))
    status = _status(market)
    ov = _overrides(market)
    for r in rows:
        r["status"] = status.get(r["official_website"], r.get("status", "NEW"))
        o = ov.get(r["official_website"])
        if not o:
            continue
        r["override"] = o["verdict"]
        r["override_why"] = o.get("why", "")
        if o["verdict"] == "fix_name":
            # the name was a nav heading or a department label; blank it rather
            # than keep something that would be used to address a real person
            r["decision_maker_name"] = ""
            r["decision_maker_role"] = ""
    return rows


def _status_file(market: str) -> Path:
    return ROOT / market / "status.json"


def _status(market: str) -> dict:
    p = _status_file(market)
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text())
    except Exception:
        return {}


def set_status(market: str, website: str, value: str) -> None:
    """Status lives in its own file, NOT in leads.csv.

    Re-running export rewrites leads.csv; keeping your decisions in it would
    mean a re-export silently discarding which leads you had already contacted.
    """
    with _lock:
        cur = _status(market)
        cur[website] = value
        _status_file(market).write_text(json.dumps(cur, indent=1))


def progress() -> list[dict]:
    """What every cache knows, whether or not it has been exported yet.

    A run in flight is invisible to the leads view by design — leads.csv is
    written by `export`, and a half-crawled market is not a sample of anything,
    so showing partial rows would invite conclusions from an arbitrary first
    hundred domains. Progress is honest to show; partial results are not.
    """
    out = []
    for cdir in sorted(ROOT.glob("cache*")):
        cand = cdir / "candidates.json"
        if not cand.exists():
            continue
        try:
            total = len(json.loads(cand.read_text()))
        except Exception:
            continue
        done = ok = 0
        res = cdir / "researched.json"
        if res.exists():
            try:
                d = json.loads(res.read_text())
                done = len(d)
                ok = sum(1 for v in d.values() if v.get("ok"))
            except Exception:
                pass
        name = cdir.name.replace("cache", "").lstrip("-") or "us"
        exported = (ROOT / f"output{'-' + name if name != 'us' else ''}" / "leads.csv").exists()
        out.append({"market": name, "candidates": total, "researched": done,
                    "reachable": ok, "exported": exported,
                    "running": done < total})
    return out


# ------------------------------------------------------------------ agent

PROMPTS = {
    "icp": ROOT / "prompts" / "make_icp.md",
    "review": None,          # built from the data
    "outreach": None,
}


def review_prompt(market: str) -> str:
    """The borderline band and the rows whose extracted person looks wrong.

    This is the judgement the deterministic pass genuinely cannot make: whether
    "Super Dad" is a person, whether a company selling India tours FROM Sydney
    belongs on an India list. Both were real errors in today's runs.
    """
    rows = leads(market)
    band = [r for r in rows if 60 <= int(r["fit_score"]) <= 78]
    suspect = [r for r in rows if r["decision_maker_name"]
               and len(r["decision_maker_name"].split()) >= 2
               and not r.get("decision_maker_role")]
    pick = {r["official_website"]: r for r in band + suspect}
    items = [{"website": r["official_website"], "company": r["company_name"],
              "person": r["decision_maker_name"], "role": r["decision_maker_role"],
              "fit": r["fit_score"], "specialties": r["specialties"],
              "reason": r["fit_reason"]} for r in list(pick.values())[:25]]
    return (
        "You are reviewing machine-extracted B2B leads. For each item decide:\n"
        "  keep      — a real business of the right kind, person plausibly real\n"
        "  drop      — wrong kind of business, or the wrong country\n"
        "  fix_name  — 'person' is not a person's name (a nav heading, a slogan)\n\n"
        "Judge only from what is given. Do not invent facts, do not visit sites.\n"
        "Reply with ONLY a JSON array, one object per item:\n"
        '  [{"website": "...", "verdict": "keep|drop|fix_name", "why": "one short sentence"}]\n\n'
        + json.dumps(items, indent=1))


def run_agent(prompt: str) -> dict:
    cmd = shlex.split(AGENT_CMD)
    try:
        p = subprocess.run(cmd, input=prompt, capture_output=True,
                           text=True, timeout=AGENT_TIMEOUT)
    except FileNotFoundError:
        return {"ok": False, "error": f"{cmd[0]!r} is not on PATH. Set AMETHYST_AGENT_CMD, "
                                      "or use Copy prompt and run it yourself."}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"agent did not answer within {AGENT_TIMEOUT}s"}
    if p.returncode != 0:
        return {"ok": False, "error": (p.stderr or "agent exited non-zero")[:400]}
    return {"ok": True, "raw": p.stdout.strip()}


def parse_verdicts(raw: str) -> dict:
    """Validate rather than trust. Prose where JSON was asked for is a failure
    to show the user, not something to salvage with a regex."""
    txt = raw.strip()
    if txt.startswith("```"):
        txt = txt.split("```")[1]
        txt = txt[4:] if txt.startswith("json") else txt
    try:
        data = json.loads(txt)
    except Exception as e:
        return {"ok": False, "error": f"agent did not return JSON ({e}). Raw output shown below.",
                "raw": raw[:1500]}
    if not isinstance(data, list):
        return {"ok": False, "error": "expected a JSON array", "raw": raw[:1500]}
    good = [d for d in data if isinstance(d, dict) and d.get("website")
            and d.get("verdict") in ("keep", "drop", "fix_name")]
    return {"ok": True, "verdicts": good, "dropped": len(data) - len(good)}


def apply_verdicts(market: str, verdicts: list[dict]) -> dict:
    """Act on the agent's judgement — reversibly, and never on leads.csv.

    Drops and name corrections are written to overrides.json, which the UI
    layers on top when reading. leads.csv stays exactly as the pipeline wrote
    it, so a re-export cannot silently discard your decisions and a wrong
    verdict is one click from being undone. An `apply` that edits the source
    data is an apply you cannot audit afterwards.
    """
    path = ROOT / market / "overrides.json"
    with _lock:
        cur = {}
        if path.exists():
            try:
                cur = json.loads(path.read_text())
            except Exception:
                cur = {}
        counts = {"drop": 0, "fix_name": 0, "keep": 0}
        for v in verdicts:
            site, verdict = v.get("website"), v.get("verdict")
            if verdict not in counts:
                continue
            counts[verdict] += 1
            if verdict == "keep":
                cur.pop(site, None)                 # an explicit keep clears a prior override
                continue
            cur[site] = {"verdict": verdict, "why": (v.get("why") or "")[:200]}
        path.write_text(json.dumps(cur, indent=1))
    return {"ok": True, "applied": counts, "total_overrides": len(cur)}


def _overrides(market: str) -> dict:
    p = ROOT / market / "overrides.json"
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text())
    except Exception:
        return {}


def build_outreach(market: str) -> dict:
    """Draft the emails for a market, from the UI.

    Two things this deliberately does NOT do. It does not send, and it does not
    create Gmail drafts — that stays a separate, explicit step with a human at
    the end of it. And it does not accept a postal address typed into a web
    form: CAN-SPAM wants a real one, and a field somebody fills in to get past
    a validation is exactly how a fabricated address reaches 37 inboxes, which
    happened during development of this very pipeline.

    So the address comes from the environment, and if it is not set the UI says
    what to set rather than offering to make one up.
    """
    from . import outreach as _o, icp as _icp, scoring as _sc, extraction as _ex
    import importlib
    importlib.reload(_o)                 # pick up env changes without a restart

    # Load the ICP this market was built with. Without this the drafting layer
    # emitted skymi copy for every profile — 40 agency leads were sent a
    # travel-video pitch addressed by their client categories as destinations.
    # The market folder name IS the profile name, which is why it is named that
    # way.
    # the EFFECTIVE address — ICP sender block first, env as override. Checking
    # the env value alone refused a profile that supplies its own.
    stem = market.replace("output", "").lstrip("-")
    profile = None
    # the profile must be applied BEFORE the address is read, since the address
    # now lives in it
    if stem and (_icp.ICP_DIR / f"{stem}.yaml").exists():
        profile = _icp.load(stem)
    elif stem in ("in", "us", ""):
        profile = _icp.load("travel-advisors")
    if profile:
        _o.use(profile); _sc.use(profile); _ex.use_icp(profile)

    addr = _o._sender("address", _o.POSTAL_ADDRESS)
    _required = not (profile and profile.compliance in ("none", "off", "in", "india"))
    problem = _o.address_problem(addr) if _required else ""
    if problem:
        # Name the FILE and the KEY. This used to point at environment
        # variables, which stopped being the place identity lives — so it sent
        # people to set a variable that no longer has any effect.
        prof_name = (profile.name if profile else "your profile")
        return {"ok": False, "error": problem,
                "how": f"Identity lives in the profile, not the environment.\n\n"
                       f"Edit  icp/{prof_name}.yaml  and add:\n\n"
                       f"  sender:\n"
                       f"    name: Your Name\n"
                       f"    company: \"\"\n"
                       f"    address: \"12 Some Road, City, PIN, Country\"\n"
                       f"    unsubscribe: 'Reply \"no thanks\" and I will not write again.'\n\n"
                       f"Then click Build again — no restart needed.\n\n"
                       f"A postal address is required because this profile has "
                       f"compliance: can-spam (US recipients). If the recipients are "
                       f"outside the US, set  compliance: none  and the address becomes "
                       f"optional."}
    if not _o._sender("unsubscribe", _o.UNSUBSCRIBE):
        prof_name = (profile.name if profile else "your profile")
        return {"ok": False, "error": "no opt-out line set",
                "how": f"Add to icp/{prof_name}.yaml:\n\n"
                       f"  sender:\n"
                       f"    unsubscribe: 'Reply \"no thanks\" and I will not write again.'\n\n"
                       f"Required in every market — a cold email with no way to say stop "
                       f"earns complaints, and complaints are what get a sending domain "
                       f"blocked."}

    leads_csv = ROOT / market / "leads.csv"
    if not leads_csv.exists():
        return {"ok": False, "error": f"no leads.csv in {market}"}

    # Respect the UI's own decisions: an agent-dropped lead, or one you marked
    # SKIP, must not turn up in an outreach file.
    ov, st = _overrides(market), _status(market)
    excluded = {w for w, o in ov.items() if o.get("verdict") == "drop"}
    excluded |= {w for w, v in st.items() if v == "SKIP"}

    drafts = [d for d in _o.build(leads_csv) if d.to]
    kept, skipped = [], 0
    seen_sites = {r["official_website"]: r for r in leads(market)}
    for d in drafts:
        site = next((w for w, r in seen_sites.items()
                     if r.get("business_email", "").lower() == d.to.lower()), None)
        if site and site in excluded:
            skipped += 1
            continue
        kept.append(d)

    out_dir = ROOT / market
    _o.OUTPUT = out_dir                       # write beside that market's leads
    path, preview = _o.write(kept)
    return {"ok": True, "count": len(kept), "skipped": skipped,
            "path": str(path), "preview": str(preview),
            "sample": kept[0].body_text if kept else ""}


def export_json(market: str) -> bytes:
    """Everything the UI knows about a market, as one JSON document.

    Not just leads.csv re-encoded: the CSV is the pipeline's output, while this
    is the CURRENT state — the agent's verdicts applied, names it flagged as
    bogus cleared, and your contacted/skip marks included. Those live in
    separate files precisely so a re-export cannot destroy them, which means a
    consumer wanting the real picture would otherwise have to join three files
    and know why.

    Booleans are real JSON booleans and the score is a number, so this can be
    piped straight into a CRM or another script without re-parsing TRUE/FALSE
    strings.
    """
    rows = leads(market)
    bool_cols = [k for k in rows[0].keys() if k in {
        "honeymoon", "destination_weddings", "luxury_travel", "group_travel",
        "custom_itineraries", "adventure_travel"}] if rows else []
    # any column that only ever holds TRUE/FALSE is a boolean, whatever the ICP called it
    if rows:
        bool_cols = [k for k, v in rows[0].items()
                     if str(v).upper() in ("TRUE", "FALSE")]

    out = []
    for r in rows:
        item = {}
        for k, v in r.items():
            if k in bool_cols:
                item[k] = str(v).upper() == "TRUE"
            elif k in ("specialties", "destinations", "source_urls"):
                item[k] = [x for x in str(v).split(";") if x]
            elif k == "fit_score":
                item[k] = int(v or 0)
            else:
                item[k] = v
        out.append(item)

    ov = _overrides(market)
    doc = {
        "market": market,
        "generated": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
        "count": len(out),
        "note": ("Every field was read verbatim from the company's own website; "
                 "a blank means nothing was published, never a guess. "
                 "`override` reflects an agent review that you applied — "
                 "leads.csv on disk is unchanged."),
        "dropped_by_review": sum(1 for o in ov.values() if o.get("verdict") == "drop"),
        "leads": out,
    }
    return json.dumps(doc, indent=1, ensure_ascii=False).encode()


# ------------------------------------------------------------------ http

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):                       # quiet
        pass

    def _send(self, code: int, body: bytes, ctype="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj).encode())

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if u.path == "/":
            return self._send(200, (UI_DIR / "index.html").read_bytes(), "text/html; charset=utf-8")
        if u.path == "/api/progress":
            return self._json({"progress": progress()})
        if u.path == "/api/markets":
            return self._json({"markets": markets(), "agent": AGENT_CMD})
        if u.path == "/api/template":
            # The annotated blank plus the brief, as one download. Both, because
            # the template alone tells you the fields and the brief tells an
            # agent how to fill them — handing over only the first is how you
            # get twenty plausible queries that no business actually writes.
            which = q.get("file", ["TEMPLATE.yaml"])[0]
            src = (ROOT / "icp" / "TEMPLATE.yaml") if which == "TEMPLATE.yaml" else \
                  (ROOT / "prompts" / "make_icp.md") if which == "make_icp.md" else \
                  (ROOT / "icp" / "marketing-agencies.yaml") if which == "example" else None
            if src is None or not src.exists():
                return self._json({"error": "unknown template"}, 404)
            body = src.read_bytes()
            fname = "icp-example.yaml" if which == "example" else src.name
            self.send_response(200)
            self.send_header("Content-Type", "text/yaml; charset=utf-8"
                             if fname.endswith((".yaml", ".yml")) else "text/markdown; charset=utf-8")
            self.send_header("Content-Disposition", f'attachment; filename="{fname}"')
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            return self.wfile.write(body)
        if u.path == "/api/download":
            market = q.get("market", ["output"])[0]
            which = q.get("file", ["outreach.csv"])[0]
            if "/" in which or ".." in which:        # no path traversal
                return self._json({"error": "bad filename"}, 400)
            f = ROOT / market / which
            if not f.exists():
                return self._json({"error": f"{which} not built yet"}, 404)
            body = f.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/csv; charset=utf-8"
                             if which.endswith(".csv") else "text/plain; charset=utf-8")
            self.send_header("Content-Disposition",
                             f'attachment; filename="{market}-{which}"')
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            return self.wfile.write(body)
        if u.path == "/api/leads.json":
            market = q.get("market", ["output"])[0]
            body = export_json(market)
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Disposition",
                             f'attachment; filename="leads-{market}.json"')
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            return self.wfile.write(body)
        if u.path == "/api/leads":
            return self._json({"leads": leads(q.get("market", ["output"])[0])})
        if u.path == "/api/review-prompt":
            return self._json({"prompt": review_prompt(q.get("market", ["output"])[0])})
        return self._json({"error": "not found"}, 404)

    def do_HEAD(self):
        self.do_GET()

    def do_POST(self):
        u = urlparse(self.path)
        n = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(n) or b"{}")
        if u.path == "/api/outreach":
            return self._json(build_outreach(body.get("market", "output")))
        if u.path == "/api/apply-verdicts":
            return self._json(apply_verdicts(body["market"], body.get("verdicts", [])))
        if u.path == "/api/status":
            set_status(body["market"], body["website"], body["status"])
            return self._json({"ok": True})
        if u.path == "/api/agent":
            res = run_agent(body.get("prompt", ""))
            if res["ok"] and body.get("expect") == "verdicts":
                res.update(parse_verdicts(res["raw"]))
            return self._json(res)
        return self._json({"error": "not found"}, 404)


def main() -> None:
    UI_DIR.mkdir(exist_ok=True)
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    url = f"http://{HOST}:{PORT}"
    print(f"  amethyst  {url}")
    print(f"  agent command   {AGENT_CMD!r}   (override with AMETHYST_AGENT_CMD)")
    print("  bound to localhost only; ctrl-c to stop")
    try:
        webbrowser.open(url)
    except Exception:
        pass
    srv.serve_forever()


if __name__ == "__main__":
    main()
