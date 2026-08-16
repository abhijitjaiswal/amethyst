# Brief: write me an ICP file

Paste this whole file to a coding agent (Claude Code, Cursor, Codex, or any
model with access to this repo), fill in the two blanks at the top, and let it
write the YAML. Then read what it produced — you know your market and it does
not.

---

## What I sell

> **[describe your product in 2–4 sentences. What it does, who pays for it,
> what it costs. Be concrete: "a £40/month booking widget for hair salons"
> beats "a SaaS platform for the beauty industry".]**

## Who I want to reach

> **[the customer, and the market. e.g. "independent dental practices,
> 1–5 dentists, in Texas" or "wedding photographers in Maharashtra".]**

---

## Your task

Read `icp/TEMPLATE.yaml` for the field-by-field meaning, and
`icp/travel-advisors.yaml` for a complete worked example. Then write a new
file at `icp/<name>.yaml`.

Load it to check it parses:

```bash
./.venv/bin/python -c "from src import icp; p=icp.load('<name>'); print(p.name, len(p.queries), len(p.signals))"
```

## What good looks like

**Queries are the highest-leverage field.** Write what these businesses put on
their own homepage, not what an analyst would call them. "travel advisor" is
American; the same business in India says "travel planner" or just "packages".
If you are unsure how a market words it, search a couple of the phrases first
and look at what comes back. Aim for ~20, mixing exact self-description, long
tail, and city sweeps.

**Signals must be things a website actually says.** A signal nobody writes on
a page can never fire, however important it is commercially. Prefer words that
would appear on a page ABOUT that service — the scorer gives full weight to a
dedicated page or 3+ mentions and half weight to a passing mention.

**Disqualifiers should be narrow.** Broad ones do real damage: in the travel
ICP, a bare `corporate travel` wrongly disqualified 37 leisure agencies that
merely listed it among a dozen services. `corporate travel agency` is the
phrase that actually identifies the wrong business. Prefer a phrase only the
wrong business would write about itself.

**Exclusions should name the category's giants and aggregators.** Every market
has five or six sites that rank for everything and are never leads.

**The pitch must survive a stranger reading it.** `why_they_care` should state
an outcome for that specific business type, not a feature list.

## What NOT to do

- Do not invent statistics, company names or email formats. Nothing in this
  pipeline guesses contact details, and the ICP should not either.
- Do not write 200 keywords per signal. Twenty precise ones beat two hundred
  loose ones, because every false positive becomes a wrong TRUE in a CSV
  someone will act on.
- Do not set `min_fit_score` below 70 to make the list longer. The bar is what
  makes the list worth working from; if too few qualify, add queries.

## After it is written

```bash
python -m src.main run --icp icp/<name>.yaml --locale us --count 100
```

Then **read `output-<name>/top_leads.md` before anything else**, and check ten
rows against the real websites. The first run of any new ICP is where you find
that a keyword is matching something you did not intend — that is the run to
inspect, not the tenth.
