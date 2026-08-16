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
git clone git@github.com:abhijitjaiswal/amethyst.git
cd amethyst

python3 -m venv .venv
./.venv/bin/pip install -r requirements.txt
```

That is the whole install. No API keys, no `.env` required, no services to
provision.

> The heaviest dependency is `scrapegraphai`, which brings the LangChain stack
> with it (~440 MB). amethyst uses its bundled `ddgs` search client and document
> loaders; its LLM graph pipelines are wired as an optional extraction backend
> but unused by default, for the reason above. Dropping it in favour of
> `ddgs` + `httpx` + `beautifulsoup4` alone takes the install to roughly 40 MB.

### First run

```bash
./.venv/bin/python -m src.main run --icp travel-advisors --locale us --count 100
```

Roughly ten minutes: about two for search and eight for crawling. Every stage
caches, so a re-run resumes rather than restarts.

Results land in `output-travel-advisors/`:

| file | what it is |
|---|---|
| `leads.csv` | the list — see `samples/leads.sample.csv` for the shape |
| `top_leads.md` | the readable one; **start here** |
| `research_summary.md` | counts, distributions, rejection reasons, limitations |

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

## Targeting a new product or market

The pipeline was written for one product in one market. Measuring afterwards
showed the product-specific surface was six signal categories, 56 keywords,
fifteen weights and a list of domains to skip — **vocabulary and numbers, no
logic**. So it lives in a file.

```bash
# 1. hand the brief to your agent
claude                     # or cursor / codex

#    "Read prompts/make_icp.md.
#     My product is: <what you sell, concretely>
#     My customer is: <who, and which market>
#     Write icp/<name>.yaml"

# 2. READ what it writes — the queries decide everything downstream
# 3. run it
./.venv/bin/python -m src.main run --icp <name> --locale in --count 100
```

`icp/TEMPLATE.yaml` documents every field; `icp/travel-advisors.yaml` is a
complete worked example. The CSV's boolean columns become *that* profile's
signals — a dental ICP gets `implants`, not `honeymoon`.

Each profile gets its own `cache-<name>/` and `output-<name>/`, so one run
cannot overwrite another's verified work.

### What an ICP contains

```yaml
name: dental-practices
website: https://yourproduct.com
phone: ""                          # optional, appears in the signature

compliance: can-spam               # or "none" for non-US recipients
sender:
  name: Your Name
  company: ""
  address: "12 Some Road, City, PIN, Country"
  unsubscribe: 'Reply "no thanks" and I will not write again.'

relevance: [dental, orthodont, implant]      # cheap industry gate before crawling
queries: ['"family dental practice" Texas']  # how they describe THEMSELVES
exclude_domains: [yelp., facebook.]
disqualify: ["we train dentists"]            # wrong SHAPE of business

signals:
  implants:
    weight: 20
    label: dental implants
    keywords: [dental implant, all-on-4]

penalties: {no_decision_maker: -10, no_contact: -10}

pitch:
  product_name: YourProduct
  what_it_is: >
    What it does, in one sentence.
  why_they_care: >
    The outcome for this kind of business.
  hook_template: "you do {signal} for {context}"
  offer: >
    Small, specific, easy to decline.
```

---

## Commands

```bash
python -m src.main discover --icp <name> --locale us --count 400
python -m src.main research --icp <name> --workers 12
python -m src.main score    --icp <name>
python -m src.main export   --icp <name>
python -m src.main run      --icp <name> --count 100    # all four

python -m src.main outreach --icp <name>                # draft emails
python -m src.main drafts   --icp <name> --limit 15     # into your mailbox
python -m src.main drafts   --icp <name> --eml          # .eml files instead
python -m src.main cache    --repair                    # integrity check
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
./.venv/bin/python -m src.main drafts --icp <name> --limit 15
```

IMAP `APPEND` into your Drafts folder. The host is resolved from your domain's
MX record, the password is prompted for and never stored, and **the module
cannot send — IMAP has no verb for it.** SMTP would let one command mail
everybody, which is exactly the property not wanted.

```bash
./.venv/bin/python -m src.main drafts --icp <name> --eml --sender you@yours.com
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
src/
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
