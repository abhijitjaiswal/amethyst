# amethyst

*Lead discovery that cannot make things up.*

A retargetable B2B prospecting pipeline. Describe a customer in a YAML file and
amethyst searches, crawls those businesses' own websites, extracts contact and
capability facts, scores each one against your profile, deduplicates, and drafts
personalised outreach.

**Every field is copied verbatim from a fetched page or left blank, and each one
records the URL it came from.** No language model reads a page, so the output
cannot contain a hallucinated email, name or phone number — nothing in that path
is capable of generating one.

It sends nothing. The last step puts drafts in your own mailbox; a person presses
send.

---

## There is no AI API in this project

This is the design decision everything else follows from, so it is worth being
precise about.

**No OpenAI key. No Anthropic key. No model endpoint. No tokens billed by this
tool.** `pip install -r requirements.txt` and it runs.

Extraction is done by parsers — BeautifulSoup, regular expressions, JSON-LD
readers. That buys a property worth more than convenience: *the CSV cannot
contain an invented value*, because nothing in the pipeline can generate one.
"Never fabricate missing data" is enforced by construction rather than by
instruction.

The cost is real and worth stating. Facts that appear only in an image, a PDF,
or a JavaScript-rendered widget are missed, and blanks are common — a lead with
no published email stays a lead with no email rather than a plausible guess.

**One exception, stated plainly because the guarantee above is the reason to
use this.** An optional LLM extraction backend exists in `amethyst/extraction.py`,
selectable with `AMETHYST_EXTRACTION=scrapegraphai` and an `OPENAI_API_KEY`.
It is **off by default and unused by every documented command.** Turning it on
trades the no-fabrication property away: a model reads the page, so an invented
value becomes possible. Fields it produces are tagged `(llm)` in the evidence
column so they are separable after the fact — but the headline guarantee is
"parsers only", and that sentence is true only while this stays off.

### So where does the intelligence go?

**You are the model, working with a coding agent in your terminal** — Claude
Code, Cursor, Codex, or a local Ollama. amethyst hands that agent well-shaped
work and takes structured answers back, at the three points where judgement
actually matters:

| | what the agent does | why not a parser |
|---|---|---|
| **Write an ICP** | turns "I sell X to Y" into queries, signals and weights | needs market knowledge, not string matching |
| **Review borderline leads** | judges the 60–78 band and suspicious names | it spotted `"Payment Options Available"` as a non-person in seconds; regexes took several rounds |
| **Word the outreach** | phrases the pitch for a market | voice is not a rule |

The agent is a **configured command**, never a vendor integration:

```bash
export AMETHYST_AGENT_CMD="claude -p"      # or "codex exec", "ollama run llama3"
```

Nothing in the source names a vendor. Every agent action in the UI also offers
**Copy prompt**, so a missing binary or a changed flag degrades to doing it by
hand rather than breaking.

**Crucially, verdicts are shown and applied only on request**, and they write to
`overrides.json` — never to `leads.csv`. A wrong judgement is one file deletion
from undone.

---

## Setup

### Requirements

- **Python 3.12 or newer** (3.14 tested)
- `dig` for mail-host detection, present on macOS and most Linux
- Optional: a terminal coding agent on `PATH` for the review and ICP steps

### Install

```bash
git clone https://github.com/abhijitjaiswal/amethyst.git
cd amethyst

python3 -m venv .venv
./.venv/bin/pip install -r requirements.txt
```

That is the whole install. No API keys, no `.env` required, no services to
provision.

**It is also a library.** `amethyst` is a real package, so another project can
use it as a research engine rather than forking it:

```bash
pip install -e ../amethyst
```
```python
from amethyst import icp, extraction, research
from amethyst.extraction import is_wrong_door

profile = icp.load("icp/dental-practices.yaml")
extraction.use_icp(profile)          # stateful — set before extracting
extraction.set_locale("us")
facts = extraction.get_backend("heuristic").extract(
    research.research_site("example.com"))
```

Those two `use_*` calls are not optional. The modules hold a module-level
profile, and a caller that forgets them gets the defaults — which is how an
Indian marketing agency once came back with `country = "United States"` and a
capability of `custom_itineraries`.

> **`requirements.txt` is the ~40 MB core** — `ddgs`, `httpx`, `beautifulsoup4`,
> `pyyaml` — which is everything the default pipeline runs on.
>
> ```bash
> ./.venv/bin/pip install -r requirements-llm.txt   # only if you want the LLM backend
> ```
>
> That pulls `scrapegraphai` and the LangChain stack (~440 MB) for a backend
> that is off by default. It was a hard requirement until a reviewer pointed
> out that a default-unused dependency was 90% of the install.

### First run

```bash
./.venv/bin/amethyst run --icp travel-advisors --locale us --count 100
```

Roughly ten minutes: about two for search and eight for crawling. Every stage
caches, so a re-run resumes rather than restarts.

Results land in `output-travel-advisors/`:

| file | what it is |
|---|---|
| `leads.csv` | the list — see `samples/leads.sample.csv` for the shape |
| `top_leads.md` | the readable one; **start here** |
| `research_summary.md` | counts, distributions, rejection reasons, limitations |
| `manual_approach.csv` | **qualified leads this tool must not email** — see below |

`manual_approach.csv` is the one worth explaining. A business can clear the
score bar and still publish only a `careers@` inbox, or no address at all.
Drafting to a careers inbox is worse than not writing, but *discarding* the
lead is worse still: one agency scored 100, published only
`careers.mumbai@`, and silently disappeared from every output, so nobody knew
to look it up. It now lands here with its phone, LinkedIn and website, and the
run logs a `ROUTED` line. The file is deleted rather than written empty — a
stale one claiming outstanding work is worse than none.

### The UI

```bash
./run-ui.sh          # http://127.0.0.1:8765
```

Browse every market, filter, read why each lead scored what it did, see the
source URLs behind any field, mark contacted or skipped, call your agent to
review the borderline cases, and build `outreach.csv`.

Bound to `127.0.0.1` and nothing else — this process shells out to a
user-configured command, so a network-reachable UI would be remote code
execution rather than a convenience.

---

## The ICP file — the only thing you configure

The pipeline was written for one product in one market. Measuring afterwards
showed the product-specific surface was six signal categories, 56 keywords,
fifteen weights and a list of domains to skip — **vocabulary and numbers, no
logic**. So all of it lives in one YAML file, and retargeting the tool at a
completely different business is writing a new file, not editing code.

One file drives all four stages:

```
queries      →  discovery   what to search for
relevance    →  discovery   cheap gate: skip a result before paying to crawl it
disqualify   →  extraction  the wrong SHAPE of business, thrown out after reading
signals      →  scoring     what earns points, and how many
penalties    →  scoring     what loses them
pitch        →  outreach    what the draft email says
sender       →  outreach    who it is from, and the legal footer
```

Each profile gets its own `cache-<name>/` and `output-<name>/`, so one run
cannot overwrite another's verified work. The CSV's boolean columns are *that
profile's* signals — a dental ICP gets an `implants` column, not `honeymoon`.

### Let an AI write it — that is what it is for

You do not hand-write this file. Open your coding agent in the repo and give it
the brief, filling in two blanks:

```bash
claude               # or cursor, codex, or any model with repo access

  "Read prompts/make_icp.md and write icp/dental-practices.yaml.

   My product is:  a ₹3,000/month recall-reminder tool for dental
                   practices — texts patients when a check-up is due.
   My customer is: independent dental practices, 1–5 dentists, in Texas."
```

`prompts/make_icp.md` is the actual brief: it tells the agent to read
`TEMPLATE.yaml` for field meanings and `travel-advisors.yaml` for a worked
example, and it carries the lessons that are expensive to relearn — that
queries must be **what businesses call themselves, not what an analyst calls
them** (an American "travel advisor" is an Indian "travel planner"), that a
signal nobody writes on a page can never fire, and that a broad disqualifier
does real damage: a bare `corporate travel` wrongly threw out 37 leisure
agencies that merely listed it among a dozen services.

### What the AI can write, and what only you can

Roughly 90% of the file is market vocabulary an AI is genuinely good at. The
rest is **facts about you that it must never invent** — the same
no-fabrication rule that governs extraction, applied to the config:

| | field | why |
|---|---|---|
| **AI writes** | `queries`, `relevance`, `exclude_domains`, `disqualify` | market vocabulary |
| | `signals`, weights, `penalties`, `min_fit_score` | judgement about what indicates fit |
| | `context_terms`, `small_business_terms`, `visual_terms` | more vocabulary |
| | `pitch.what_it_is`, `why_they_care`, `offer` | drafts prose from your description — then you edit the voice |
| **only you** | `sender.name`, `sender.company`, `sender.address` | your identity. Under CAN-SPAM the address is **legally load-bearing**; a guessed one is a false statement in a commercial email |
| | `website`, `phone` | yours, and they appear in the signature |
| | `pitch.product_name` | your brand, spelled your way |
| | `compliance` | `can-spam` or `none` — a decision about your market, not a lookup |

The template ships those with obvious placeholders (`Your Name`,
`12 Some Road, City, PIN, Country`) precisely so an unfilled one is visible
rather than plausible. **amethyst refuses to build an outreach file while a
placeholder address is still in place**, so a forgotten field stops the run
instead of reaching a stranger.

Then do the two things the agent cannot:

1. **Read the queries.** They decide everything downstream — a wrong query
   means a hundred crawled sites that were never leads.
2. **Run it and check ten rows against the real websites.** The first run of a
   new ICP is where you find a keyword matching something you did not intend.
   That is the run to inspect, not the tenth.

```bash
./.venv/bin/python -c "from amethyst import icp; p=icp.load('icp/dental-practices.yaml'); print(p.name, len(p.queries), len(p.signals))"
./.venv/bin/amethyst run --icp dental-practices --locale us --count 100
```

### The shape, abbreviated

```yaml
name: dental-practices               # also the cache/output folder name
website: https://yourproduct.com     # ── yours ──
phone: ""                            # optional, appears in the signature
compliance: can-spam                 # or "none" for non-US recipients
sender:                              # ── yours; CAN-SPAM needs a real address ──
  name: Your Name
  company: ""
  address: "12 Some Road, City, PIN, Country"
  unsubscribe: 'Reply "no thanks" and I will not write again.'

min_fit_score: 70                    # the bar. Raise it rather than pad the list.

relevance: [dental, orthodont, implant]        # gate BEFORE crawling
queries: ['"family dental practice" Texas']    # how they describe THEMSELVES
exclude_domains: [yelp., facebook.]            # aggregators, never leads
disqualify: ["we train dentists"]              # the wrong shape of business

signals:
  implants:
    weight: 20
    label: dental implants                     # appears in the email hook
    keywords: [dental implant, all-on-4]

penalties: {no_decision_maker: -10, no_contact: -10}

pitch:
  product_name: YourProduct
  what_it_is: >
    What it does, in one sentence.
  why_they_care: >
    The outcome for this kind of business.
  hook_template: "you do {signal} for {context}"   # filled per lead
  offer: >
    Small, specific, easy to decline.
```

`icp/TEMPLATE.yaml` documents every field with its reasoning;
`icp/travel-advisors.yaml` and `icp/marketing-agencies.yaml` are two complete
worked examples in unrelated industries.

Your own profiles stay out of git — `.gitignore` tracks only the examples, so
a new profile is private by default rather than private only if you remember.

---

## Intent — finding people who are ASKING

Everything above finds businesses that FIT. Intent finds ones that are asking
right now, which is worth far more per lead and worthless three weeks later.

```bash
amethyst intent --icp <name> --source all --window week
```

Two sources, and the second is usually the better one:

- **Job postings.** A company hiring for the role your product serves has
  approved budget and a named manager, and a careers page sits on the
  employer's own domain — so it resolves to a real business with no guessing.
- **Reddit**, as **search-index metadata only**. Measured, not assumed: the
  JSON API returns 403, `www.reddit.com` serves an 8.4 KB bot-challenge shell,
  `old.reddit.com` redirects to a login wall, and robots.txt is
  `User-agent: * / Disallow: /` for every crawler. So pages are never fetched;
  titles and snippets from search engines are. A title often carries the whole
  signal — `looking_for_contractors` needs no body text.

**It is a bridge, not a channel.** A hit is only pursued when the poster
resolves to a company with a website, which then goes through the ordinary
crawl and is contacted at the address that business published. Nothing here
posts, comments or DMs: automated outreach on Reddit violates its terms and
can get your domain blacklisted sitewide.

Scoring is multiplicative on purpose — recency and crowding gate each other:

| | |
|---|---|
| live, unanswered, budget mentioned | **85** |
| job posting on the employer's own careers page | 65 |
| live but 45 replies already | 26 |
| three weeks old, otherwise perfect | 13 |
| competitor, job seeker, or a 3-day-old account | 0 |

Results land in `intent.csv`, freshest first, **including the ones that go no
further** — a post that cannot be resolved to a company is still worth a
human's eyes. Anything above the bar is queued into `candidates.json` as an
ordinary lead.

**No configuration needed.** Buying language ("looking for", "can anyone
recommend") is product-independent and ships as a default; the topic comes
from your ICP's existing `relevance` list; subreddits default per locale. The
optional `intent:` block in the ICP is tuning, not a prerequisite — requiring
one would have made the feature unreachable for every profile already written.

---

## Commands

```bash
amethyst discover --icp <name> --locale us --count 400
amethyst research --icp <name> --workers 12
amethyst score    --icp <name>
amethyst export   --icp <name>
amethyst run      --icp <name> --count 100    # all four

amethyst outreach --icp <name>                # draft emails
amethyst drafts   --icp <name> --limit 15     # into your mailbox
amethyst drafts   --icp <name> --eml          # .eml files instead
amethyst cache    --repair                    # integrity check
```

`--fresh` ignores the cache. Deleting `cache-<name>/researched.json` re-extracts
from already-fetched HTML in seconds without touching the network — which is how
you iterate on scoring without re-crawling.

---

## Sending

`outreach.csv` carries `to`, `subject`, `body_text` and `body_html` per lead, so
it drops into any mail-merge. Two built-in routes, both **drafts only**:

```bash
export AMETHYST_MAIL_USER=you@yourdomain.com
./.venv/bin/amethyst drafts --icp <name> --limit 15
```

IMAP `APPEND` into your Drafts folder. The password is prompted for and never
stored, and **the module cannot send — IMAP has no verb for it.** SMTP would
let one command mail everybody, which is exactly the property not wanted.

**Finding your IMAP host.** Three sources, most authoritative first, and the
run prints which one answered:

1. **An RFC 6186 SRV record** (`_imaps._tcp.<domain>`), where the domain owner
   publishes host and port explicitly. Gmail, Fastmail, iCloud, Migadu and
   Yandex all do. Nothing is inferred when this exists.
2. **Your MX record**, matched against a table of published endpoints. MX names
   who actually *holds* the mailbox, which the domain name cannot tell you — a
   domain bought at one registrar and mailed through another resolves
   correctly, and GoDaddy "Professional Email" resolves to Titan's resold
   `secureserver.net` host rather than Titan's own.
3. **`imap.<domain>` by convention** — printed as the guess it is.

That covers the large providers and most business domains, **but not all of
them.** A wrong host is worth naming precisely because of how it fails: nearly
every server *accepts* the connection and rejects the **login**, so the error
is indistinguishable from a bad password. If a login is refused and the run
said `guessed from the domain name`, doubt the host first:

```bash
export AMETHYST_IMAP_HOST=imap.your-provider.com     # from their help pages
export AMETHYST_IMAP_PORT=993                        # if not 993
```

Proton and Tutanota have no direct IMAP at all; amethyst says so and points at
Proton Bridge or `--eml` rather than returning a host that cannot work.

```bash
./.venv/bin/amethyst drafts --icp <name> --eml --sender you@yours.com
```

Writes `.eml` files that open in any mail client. No credentials at all — do
this first, to read one message in a real client before wiring up IMAP.

### Before you send anything

- **US recipients**: CAN-SPAM requires a real postal address and a working
  opt-out in every message. amethyst refuses to write an outreach file without
  them, and rejects an address with no street or box number.
- **Non-US recipients**: set `compliance: none` and the address becomes
  optional. The opt-out stays required — a deliberate choice, not a legal
  reading: a cold email with no way to say stop earns complaints, and complaints
  are what get a sending domain blocked.
- **Authenticate your domain.** Check SPF, DKIM and DMARC by sending yourself a
  test and reading `Authentication-Results` in the raw headers. Guessing DKIM
  selector names proves nothing.
- **Pace it.** Ten to fifteen a day from a new mailbox. Reputation is built by
  engagement, not volume.

---

## What it will not do

- Guess an email address, or construct `first.last@domain`
- Go behind a login wall or a CAPTCHA
- Scrape LinkedIn — URLs are recorded only where a company publishes them on its
  own site
- Use leaked or purchased databases
- Send anything

## Where it works, and where it does not

**Works:** small businesses with informative websites — agencies, practices,
studios, boutique operators — whose buyer describes themselves in words a search
engine indexes.

**Does not:** enterprise, where the site says nothing extractable and the buyer
is not on the About page. Nor anywhere the customer cannot be found by search.

**Locale is checked, not assumed.** A query naming a country is not evidence
of one — "destination wedding planner India" matches a London agency selling
India as a destination, and three of those reached a qualified list at full
score before anything asked where they were. Each lead now records what said
it is in-market (a ccTLD, a GSTIN, a metro in the footer) in the
`in_market_evidence` column; a blank caps the score at 60. A **cap, not an
exclusion** — a real local firm with a bare website is an unknown, not a
foreign business, so it drops into the reviewable band instead of vanishing.

Person extraction needs a name next to a role word, or in a heading; a team
presented only as photographs yields nobody. And DuckDuckGo is the weak link at
scale — around 270 candidates a run is its comfortable ceiling, after which a
paid search API is needed. The backend is behind an interface for that reason.

## Politeness

Targets are small businesses, often on shared hosting. The crawler identifies
itself with a contact address, honours `robots.txt`, waits 1.5 s between requests
to the same host, reads at most seven pages per site, and parallelises only
across *different* businesses. Roughly 60% of a crawl's wall-clock is deliberate
waiting. That is the intended cost, not an oversight.

## Layout

```
amethyst/
  discovery.py     search backends, domain dedup          generic
  research.py      polite fetching, caching, atomic writes generic
  extraction.py    HTML → facts                           ICP-driven
  scoring.py       fit score and reason                   ICP-driven
  deduplication.py collapse duplicates                    generic
  csv_writer.py    CSV and reports                        ICP-driven
  outreach.py      draft emails                           ICP-driven
  mailer.py        IMAP drafts, .eml export                generic
  icp.py           profile loader                         the contract
  locales.py       per-market settings (US, India)        generic
  ui.py            local web UI                           human-facing
icp/               customer profiles + TEMPLATE.yaml
prompts/           briefs for your coding agent
samples/           synthetic example output
```

`cache*/` and `output*/` are deliberately not committed: caches run to hundreds
of megabytes, and outputs contain contact details for real businesses.
Publishing scraped business emails is republishing personal data whatever a
repository's visibility setting says, so the samples are synthetic and use
`example-*.test` domains that cannot resolve.
