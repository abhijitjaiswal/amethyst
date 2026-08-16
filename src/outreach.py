"""Turning qualified leads into drafted emails.

DRAFTS ONLY. Nothing here sends. The output is a CSV a mail-merge reads and a
set of previews a human reads first, and the Apps Script that consumes it
creates Gmail drafts and stops. Cold email to real small businesses should
have a person as its last step, not a script.

WHAT IS PERSONALISED, AND WHY THAT ONE THING

Every lead publishes its destinations, and the pipeline captured them for all
48. That is the only personalisation worth spending a line on: "you sell
Maldives and Turks & Caicos" proves someone looked at their website, where
"Dear {company}" proves the opposite. A name in a merge field is what everyone
already ignores.

The GIF is referenced by URL, never attached. Gmail shows an attached image as
a download chip at the foot of the message, so attaching pays the spam cost of
a binary from an unknown sender and gives up the motion the GIF exists for.

CAN-SPAM is not optional for US commercial email: a real postal address and a
working opt-out have to be in every message. They are template fields here
rather than something to remember, and the generator refuses to write a file
while they are unset.
"""
from __future__ import annotations

import csv
import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path

from .config import OUTPUT
from .extraction import is_wrong_door

log = logging.getLogger(__name__)

# The ACTIVE profile. Without one this module used to emit skymi copy whatever
# ICP had been discovered against — 40 agency leads were drafted a travel-video
# pitch, addressed by their client categories as though they were holiday
# destinations. The drafting layer must read the same profile as the scoring
# layer or it is writing about a different product entirely.
ACTIVE = None


def use(profile) -> None:
    global ACTIVE
    ACTIVE = profile


def _pitch(key: str, fallback: str = "") -> str:
    if ACTIVE and ACTIVE.pitch.get(key):
        return str(ACTIVE.pitch[key]).strip()
    return fallback


GIF_URL = os.getenv("AMETHYST_GIF_URL", "https://skymi.app/g/maldives-speedboat.gif")
GIF_ALT = "A traveller's itinerary drawn across a map, with their own photos"
INSTAGRAM = os.getenv("AMETHYST_INSTAGRAM", "https://instagram.com/skymi.app")
# Identity now lives in the ICP's `sender` block, with the environment kept as
# an override for a one-off run. A profile is a product, and who signs its mail
# is part of that — keeping it in the environment meant every ICP shared one
# signature and the details travelled with the operator rather than the file.
#
# The CAN-SPAM guard is unchanged and still runs on whatever the file supplies.
# The risk being managed was never "a value in a config file"; it was a WEB FORM
# inviting somebody to type anything to get past a validation, which is how an
# invented address reached a send-ready file earlier. A reviewed, diffable YAML
# field is the opposite of that.
SENDER_NAME = os.getenv("AMETHYST_SENDER", "")
POSTAL_ADDRESS = os.getenv("AMETHYST_POSTAL_ADDRESS", "")
UNSUBSCRIBE = os.getenv("AMETHYST_UNSUBSCRIBE", "")


def _sender(key: str, env_value: str = "") -> str:
    """The ICP file wins; the environment is only a fallback.

    This was the other way round, and it made edits invisible: a
    AMETHYST_POSTAL_ADDRESS set once in run-ui.sh silently overrode the
    sender.address someone had just changed in the YAML, so the file said one
    thing and 38 emails carried another. A value you edit in front of you
    should beat a value exported months ago in a launcher script.
    """
    if ACTIVE and ACTIVE.sender.get(key):
        return ACTIVE.sender[key]
    return env_value or ""


@dataclass
class Draft:
    to: str
    company: str
    first_name: str
    subject: str
    body_text: str
    body_html: str
    fit_score: int


def _first_name(full: str) -> str:
    n = (full or "").strip().split(" ")[0]
    return n if len(n) > 1 and n.isalpha() else ""


def _dests(row: dict, n: int = 2) -> list[str]:
    """Their destinations, most specific first.

    Continents are dropped: telling an advisor they sell "Europe" says nothing
    about having read their site, which is the entire job of this line."""
    broad = {"Europe", "Africa", "Asia", "Caribbean"}
    d = [x.strip() for x in (row.get("destinations") or "").split(";") if x.strip()]
    specific = [x for x in d if x not in broad]
    return (specific or d)[:n]


def _top_signal_label(row: dict) -> str:
    """The lead's strongest signal, in the ICP's own words."""
    fired = [x for x in (row.get("specialties") or "").split(";") if x]
    if not fired:
        return ""
    if ACTIVE:
        by_key = {sig.key: sig for sig in ACTIVE.signals}
        best = max((by_key[k] for k in fired if k in by_key),
                   key=lambda sg: sg.weight, default=None)
        return best.label if best else ""
    return fired[0].replace("_", " ")


def _hook(row: dict) -> str:
    """The one sentence that proves this is not a blast.

    Built from the ICP's hook_template, the lead's strongest signal and the
    context terms their own site publishes — client categories for an agency
    profile, destinations for a travel one. The template decides the wording so
    that a marketing agency is never told it "plans honeymoons".
    """
    ctx = _dests(row)
    sig = _top_signal_label(row)
    tmpl = _pitch("hook_template", "you do {signal} for {context} brands")
    if not ctx and not sig:
        return "you work with consumer brands"
    out = tmpl.replace("{signal}", sig or "this work").replace("{context}", _join(ctx) or "your clients")
    # a template that referenced neither slot still needs to read sensibly
    return out.strip()


def _join(items: list[str]) -> str:
    if len(items) == 1:
        return items[0]
    return " and ".join(items[:2])


def subject_for(row: dict) -> str:
    """From the ICP's subject template, or a plain fallback built from its
    product line. Honest and specific: no "Re:", no fake urgency, no all-caps —
    CAN-SPAM forbids deceptive subject lines and filters read them as spam."""
    d = _dests(row, 1)
    tmpl = _pitch("subject_template")
    if tmpl:
        return tmpl.replace("{context}", d[0] if d else "your").replace(
            "{signal}", _top_signal_label(row) or "your work")
    if ACTIVE:
        return f"{ACTIVE.name.replace('-', ' ')} — for your {d[0]} clients" if d \
            else f"a question about your {_top_signal_label(row) or 'work'}"
    return f"a keepsake video for your {d[0]} clients" if d else \
           "a keepsake video for your travellers"


def is_person(name: str) -> bool:
    """Would addressing them by this name embarrass you?

    Heading extraction produces things like "Data Over Opinions", "Chief
    Design" and "Digital Marketing" — real strings from real pages, not people.
    An email opening "Hi Data," is worse than one opening "Hi team,", so the
    bar here is deliberately high and the fallback is deliberately safe.
    """
    n = (name or "").strip()
    if not n or len(n.split()) not in (2, 3):
        return False
    banned = {"data", "over", "opinions", "opinion", "chief", "design", "digital",
              "marketing", "strategy", "creative", "media", "brand", "content",
              "growth", "key", "takeaway", "founder", "built", "team", "our",
              "the", "and", "for", "with", "your", "about", "contact", "services",
              "solutions", "agency", "company", "group", "studio", "labs"}
    parts = [w.lower().strip(".,'") for w in n.split()]
    if any(w in banned for w in parts):
        return False
    return all(re.fullmatch(r"[A-Z][A-Za-z'\-]{1,20}\.?", w) for w in n.split())


def body_for(row: dict) -> tuple[str, str]:
    sender_name = _sender("name", SENDER_NAME if os.getenv("AMETHYST_SENDER") else "") or SENDER_NAME
    postal = _sender("address", POSTAL_ADDRESS)
    unsub = _sender("unsubscribe", UNSUBSCRIBE)
    sender_company = _sender("company")
    fn = _first_name(row.get("decision_maker_name", ""))
    company = row.get("company_name", "your agency")
    # "Hi Data," is the failure mode; "Hi <Company> team," is the safe one
    greeting = f"Hi {fn}," if (fn and is_person(row.get("decision_maker_name", ""))) \
        else f"Hi {company} team,"
    hook = _hook(row)

    what = _pitch("what_it_is",
                  "turns a trip's itinerary and the client's own photos into a short "
                  "video: their route drawn across a map, their photographs pinned "
                  "where they were taken")
    offer = _pitch("offer",
                   "If it looks useful I'll make one from a real itinerary of yours, "
                   "free, so you can see it with your own trip in it. If not, no reply "
                   "needed.")
    # The ICP's file name is a slug, not a brand: it produced "I built my-icp-name". pitch.product_name is what the company is actually called.
    # The ICP's own site: linked on the product name in the HTML, and shown
    # under the signature in both parts. Hardcoded to skymi.app before, so
    # every profile signed off with somebody else's domain.
    site = (ACTIVE.website if ACTIVE and ACTIVE.website else
            ("https://skymi.app" if not ACTIVE else ""))
    site_label = re.sub(r"^https?://(www\.)?", "", site).rstrip("/") if site else ""
    # Optional. A direct line from a founder reads as accountable rather than
    # as a campaign, but it is a real phone number going to strangers, so it
    # only appears when the ICP sets one.
    phone = (ACTIVE.phone if ACTIVE and ACTIVE.phone else "")
    tel = re.sub(r"[^\d+]", "", phone)
    product = _pitch("product_name") or (
        (ACTIVE.product.split("—")[0].strip() if ACTIVE and "—" in ACTIVE.product
         else (ACTIVE.name.replace("-", " ") if ACTIVE else "skymi")))
    link_line = f"Watch a full one, 40 seconds: {INSTAGRAM}" if not ACTIVE else ""

    text = f"""{greeting}

I came across {company} and saw {hook}.

I built {product} — it {what}

{link_line}

{offer}

{sender_name}
{site_label}
{phone}
{sender_company}
{postal}
{unsub}
"""
    # One contiguous sign-off. The signature and the compliance footer used to be
    # separated by a blank line — conventional, but it reads as two blocks and
    # was asked about twice. Empty optional fields (no phone, no company) must
    # not leave a hole in the middle of it, so blank lines are dropped from the
    # block rather than merely collapsed.
    head, _, tail = text.rpartition(f"{sender_name}\n")
    tail = "\n".join(line for line in tail.split("\n") if line.strip())
    text = re.sub(r"\n{3,}", "\n\n", head + sender_name + "\n" + tail + "\n")

    media = ""
    if not ACTIVE:                        # the skymi profile has a GIF to show
        media = (f'<p style="margin:18px 0 6px"><a href="{INSTAGRAM}">'
                 f'<img src="{GIF_URL}" width="320" alt="{GIF_ALT}" '
                 f'style="border-radius:10px;display:block;border:0"></a></p>'
                 f'<p style="margin:0 0 18px;font-size:14px">'
                 f'<a href="{INSTAGRAM}" style="color:#b26a00">&#9654;&nbsp; '
                 f'watch a full one (40 seconds)</a></p>')

    html = f"""<div style="font:15px/1.6 -apple-system,Segoe UI,Helvetica,Arial,sans-serif;color:#1a1a1a;max-width:520px">
<p>{greeting}</p>
<p>I came across <strong>{_esc(company)}</strong> and saw {_esc(hook)}.</p>
<p>I built {f'<a href="{site}">{_esc(product)}</a>' if site else _esc(product)} — it {_esc(what)}</p>
{media}
<p>{_esc(offer)}</p>
<p>{SENDER_NAME}{f'<br><a href="{site}">{_esc(site_label)}</a>' if site else ''}{f'<br><a href="tel:{tel}" style="color:inherit;text-decoration:none">{_esc(phone)}</a>' if phone else ''}</p>
<p style="font-size:12px;color:#777;margin-top:2px">
{(_esc(sender_company) + "<br>") if sender_company else ""}{_esc(postal)}<br>{unsub}</p>
</div>"""
    return text, html


def address_problem(addr: str) -> str:
    """Empty string if the address could plausibly be a real one.

    Not validation — no offline check can confirm an address exists. This only
    rejects the shapes that are definitely NOT postal addresses, because the
    failure being guarded against is a placeholder reaching a real send. A
    postal address has a building or box number in it; a city and country does
    not.
    """
    a = (addr or "").strip()
    if not a:
        return "no sender.address set in the profile"
    if len(a) < 15:
        return f"{a!r} is too short to be a postal address"
    if not re.search(r"\d", a):
        return f"{a!r} has no street or box number — a postal address needs one"
    # Addresses invented while testing the guard itself. This one reached a
    # send-ready file: demonstrating that a "valid-shaped" address passes also
    # WROTE it into all 37 rows.
    invented = ("12 residency road",)
    if any(w in a.lower() for w in invented):
        return f"{a!r} is a test value invented to exercise this check, not a real address"
    placeholderish = ("your address", "todo", "tbd", "xxx", "placeholder", "example")
    if any(w in a.lower() for w in placeholderish):
        return f"{a!r} looks like a placeholder"
    # The strings icp/TEMPLATE.yaml actually ships. These are the placeholders
    # most likely to reach a send, because they arrive already filled in and
    # look like an address — "12 Some Road, City, PIN, Country" has a street
    # number and passes every generic check above. Update this if the template
    # changes its example.
    shipped = ("some road", "city, pin", "your city", "123 main")
    if any(w in a.lower() for w in shipped):
        return (f"{a!r} is the example address from icp/TEMPLATE.yaml — "
                "replace it with your real postal address")
    return ""


def _esc(s: str) -> str:
    return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def build(leads_csv: Path, limit: int = 0, min_score: int = 70) -> list[Draft]:
    """Split qualifying leads into drafts and a manual-approach list.

    A lead that clears the score bar but publishes only a wrong-door address is
    NOT a rejection — it is a good business whose front door this tool cannot
    find. Dropping it with a bare `continue` deleted exactly the leads most
    worth a human's time: one agency scored 100 and vanished from every output,
    so nobody knew to look it up. Routing beats discarding.
    """
    drafts: list[Draft] = []
    routed: list[dict] = []
    for row in csv.DictReader(leads_csv.open()):
        if int(row.get("fit_score", 0)) < min_score:
            continue
        email = (row.get("business_email") or "").strip()
        if not email or is_wrong_door(email):
            # Qualified, but not sendable by this tool. Say so out loud.
            reason = ("only a careers/department inbox published"
                      if email else "no public email address")
            log.info("ROUTED to manual approach: %s (%s) — %s",
                     row.get("company_name", "?"), row.get("fit_score", "?"), reason)
            routed.append({
                "company": row.get("company_name", ""),
                "fit_score": row.get("fit_score", ""),
                "reason": reason,
                "found_email": email,
                "phone": row.get("business_phone", ""),
                "linkedin": row.get("company_linkedin", ""),
                "website": row.get("website", ""),
                "decision_maker": row.get("decision_maker_name", ""),
            })
            continue
        text, html = body_for(row)
        drafts.append(Draft(
            to=email,
            company=row.get("company_name", ""),
            first_name=_first_name(row.get("decision_maker_name", "")),
            subject=subject_for(row),
            body_text=text, body_html=html,
            fit_score=int(row.get("fit_score", 0))))
    _write_manual_approach(routed)
    drafts.sort(key=lambda d: -d.fit_score)
    return drafts[:limit] if limit else drafts


def _write_manual_approach(rows: list[dict]) -> Path | None:
    """Leads worth contacting that this tool must not draft to.

    Written even when empty is NOT the behaviour: a stale file from a previous
    run claiming work is outstanding is worse than no file. Removed instead.
    """
    out = OUTPUT / "manual_approach.csv"
    if not rows:
        out.unlink(missing_ok=True)
        return None
    rows.sort(key=lambda r: -int(r.get("fit_score") or 0))
    with out.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    log.info("%d qualified lead(s) need a manual approach → %s", len(rows), out)
    return out


REVIEW_MARKER = "[POSTAL ADDRESS NOT SET — THIS FILE IS NOT SENDABLE]"


def write(drafts: list[Draft], review_only: bool = False) -> tuple[Path, Path]:
    """review_only writes outreach_review.csv instead of outreach.csv.

    The two are deliberately different filenames. The point of the review copy
    is to read 37 messages before committing to an address, and the point of
    the marker is that if it ever DID reach a mail merge, the failure is
    obvious in the first message rather than legally quiet in all of them.
    An address that merely looks plausible is the dangerous kind — that is how
    a value invented to test this very check ended up in a send-ready file."""
    if review_only:
        out = OUTPUT / "outreach_review.csv"
        with out.open("w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["to", "company", "first_name", "subject",
                        "body_html", "body_text", "fit_score"])
            for d in drafts:
                w.writerow([d.to, d.company, d.first_name, d.subject,
                            d.body_html.replace(POSTAL_ADDRESS or "", REVIEW_MARKER),
                            d.body_text.replace(POSTAL_ADDRESS or "", REVIEW_MARKER),
                            d.fit_score])
        preview = _write_preview(drafts)
        return out, preview
    return _write_sendable(drafts)


def _write_preview(drafts: list[Draft]) -> Path:
    preview = OUTPUT / "outreach_preview.md"
    lines = ["# Drafted outreach — read before anything is created", "",
             f"{len(drafts)} messages. Nothing has been sent or drafted yet; this is the text.", ""]
    for d in drafts[:8]:
        lines += [f"## {d.company}  (fit {d.fit_score})", "",
                  f"**To:** {d.to}", f"**Subject:** {d.subject}", "",
                  "```", d.body_text.strip(), "```", ""]
    preview.write_text("\n".join(lines))
    return preview


def _write_sendable(drafts: list[Draft]) -> tuple[Path, Path]:
    # An opt-out is required in EVERY market, and that is a choice rather than a
    # legal reading: India has no CAN-SPAM equivalent for email, but a cold
    # message with no way to say "stop" generates complaints, and complaints are
    # what get a sending domain blocked. It costs one line.
    if not _sender("unsubscribe", UNSUBSCRIBE):
        raise SystemExit("Refusing to write outreach without an opt-out line "
                         "(sender.unsubscribe in the ICP, or AMETHYST_UNSUBSCRIBE).")

    # The postal address is a CAN-SPAM requirement, and CAN-SPAM follows the
    # RECIPIENT — a campaign to Indian businesses is not covered by it. So the
    # requirement is per-profile, not global. A supplied address is still shape
    # checked either way: opting out of the requirement is not a licence to
    # publish a fake one.
    addr = _sender("address", POSTAL_ADDRESS)
    required = not (ACTIVE and ACTIVE.compliance in ("none", "off", "in", "india"))
    # Only validated where it is a legal claim. With compliance off, whatever is
    # in the field is an identity line — a locality without a house number is a reasonable
    # thing to sign off with, and rejecting it for lacking a house number is a US
    # rule applied to a market that does not have one. First version of this
    # check validated it regardless and blocked a campaign it had no business
    # blocking.
    problem = address_problem(addr) if required else ""
    if problem:
        raise SystemExit(
            f"Refusing to write outreach: {problem}\n\n"
            "CAN-SPAM requires a VALID PHYSICAL POSTAL ADDRESS in every commercial\n"
            "message to a US recipient — a street address, a USPS-registered PO box,\n"
            "or a private mailbox from a commercial mail-receiving agency. A city and\n"
            "country is not one.\n\n"
            "The first version of this check only tested that the field was non-empty,\n"
            "which passed the placeholder 'skymi - Bengaluru, Karnataka, India' and\n"
            "would have put it in 37 messages.")

    out = OUTPUT / "outreach.csv"
    with out.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["to", "company", "first_name", "subject", "body_html", "body_text", "fit_score"])
        for d in drafts:
            w.writerow([d.to, d.company, d.first_name, d.subject,
                        d.body_html, d.body_text, d.fit_score])

    return out, _write_preview(drafts)
