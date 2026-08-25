"""Putting drafted messages into a real mailbox, over IMAP.

DRAFTS ONLY. This module cannot send. It speaks IMAP, which has no verb for
sending — the only operation used is APPEND into the Drafts folder, so a bug
here can waste your time but cannot mail a stranger. Sending happens when you
open the draft in your webmail and press send, one at a time, having read it.

WHY IMAP RATHER THAN SMTP

SMTP would let one command mail 38 people. That is precisely the property not
wanted: the whole pipeline is built so a person is the last step, and choosing
a protocol that cannot send removes the possibility rather than relying on
restraint.

WHY NOT THE GMAIL/APPS SCRIPT ROUTE

That path exists for a Gmail account. A standard IMAP mailbox needs none of it, so
there is no Sheet to import, no OAuth consent screen, and no script holding a
long-lived token. Fewer moving parts, and the credential is used for one
connection and then gone.

CREDENTIALS

Read from the environment, or prompted for and never stored:

    export AMETHYST_MAIL_USER=you@yourdomain.com
    export AMETHYST_MAIL_PASS='...'   # or leave unset to be prompted

Nothing is written to disk, nothing is logged, and the password never appears
in a traceback — a failed login reports the server's message only.
"""
from __future__ import annotations

import email.utils
import getpass
import imaplib
import os
import ssl
import time
from dataclasses import dataclass
from email.message import EmailMessage
from pathlib import Path

DEFAULT_IMAP_PORT = 993
IMAP_PORT = int(os.getenv("AMETHYST_IMAP_PORT", DEFAULT_IMAP_PORT))

# Picking the wrong IMAP host does not fail at connect — nearly every provider
# ACCEPTS the TCP connection and then rejects LOGIN, with an error that reads
# exactly like a wrong password. So the host is worth resolving properly rather
# than guessing, and a guess is worth announcing as one.
#
# Three sources, most authoritative first.

# 1. RFC 6186 SRV. The domain owner publishes host AND port explicitly; this is
#    what mail clients use for autoconfiguration. Gmail, Fastmail, iCloud,
#    Migadu and Yandex all publish it. Nothing to infer when it is there.
SRV_RECORD = "_imaps._tcp.{domain}"

# 2. The MX record, which names who actually holds the mailbox — the question
#    that matters, and one the domain's own name cannot answer. A domain bought
#    at one registrar and mailed through another resolves correctly here:
#    hostinger.com's MX is Google's, so its mail is Gmail's IMAP.
#
#    The mapping is a convention, not a guarantee: MX names inbound SMTP, and a
#    provider is free to serve IMAP anywhere. Every entry below is a published
#    endpoint, not a pattern.
#
#    Titan is resold — GoDaddy "Professional Email" is Titan on secureserver.net
#    hosts behind the same webmail — and the two endpoints are exactly the pair
#    that produces the login-looks-like-a-bad-password failure above.
HOST_BY_MX = (
    ("secureserver.net", "imap.secureserver.net"),
    ("titan.email", "imap.titan.email"),
    ("google", "imap.gmail.com"),
    ("outlook", "outlook.office365.com"),
    ("zoho", "imap.zoho."),          # regional: .com / .eu / .in — refined below
    ("messagingengine.com", "imap.fastmail.com"),
    ("fastmail", "imap.fastmail.com"),
    ("migadu", "imap.migadu.com"),
    ("mailbox.org", "imap.mailbox.org"),
    ("icloud.com", "imap.mail.me.com"),
    ("me.com", "imap.mail.me.com"),
    ("yandex", "imap.yandex.com"),
    ("mail.ru", "imap.mail.ru"),
    ("privateemail.com", "mail.privateemail.com"),   # Namecheap
    ("emailsrvr.com", "secure.emailsrvr.com"),       # Rackspace
    ("awsapps.com", "imap.mail.us-east-1.awsapps.com"),
    ("hostinger", "imap.hostinger.com"),
    ("one.com", "imap.one.com"),
    ("ionos", "imap.ionos.com"),
    ("bluehost", "mail.bluehost.com"),
    ("dreamhost", "imap.dreamhost.com"),
    ("pobox.com", "imap.fastmail.com"),
)

# Providers with no direct IMAP at all. Better to say so than to hand back a
# host that will refuse the login for a reason the user cannot deduce.
NO_DIRECT_IMAP = {
    "protonmail.ch": "Proton requires Proton Mail Bridge running locally; "
                     "point AMETHYST_IMAP_HOST at 127.0.0.1 and set "
                     "AMETHYST_IMAP_PORT to the Bridge's port.",
    "protonmail.com": "Proton requires Proton Mail Bridge (see above).",
    "tutanota.de": "Tutanota has no IMAP. Use `drafts --eml` and import the files.",
    "tuta.com": "Tutanota has no IMAP. Use `drafts --eml` and import the files.",
}


class MailHostUnknown(RuntimeError):
    """Raised rather than returning a host that is certain to reject the login."""


def _dig(rrtype: str, name: str) -> str:
    try:
        import subprocess
        return subprocess.run(["dig", "+short", rrtype, name], capture_output=True,
                              text=True, timeout=8).stdout.strip().lower()
    except Exception:
        return ""


def imap_host_for(address: str, *, verbose: bool = True) -> tuple[str, int, str]:
    """Resolve (host, port, how_we_know) for an address's domain.

    Returns the provenance so the caller can tell the user whether the host was
    published by the domain, inferred from its mail provider, or guessed — the
    three cases have very different odds and the guess needs saying out loud.
    """
    if os.getenv("AMETHYST_IMAP_HOST"):
        return (os.environ["AMETHYST_IMAP_HOST"],
                int(os.getenv("AMETHYST_IMAP_PORT", DEFAULT_IMAP_PORT)),
                "AMETHYST_IMAP_HOST")

    domain = address.split("@")[-1].strip().lower()
    port = int(os.getenv("AMETHYST_IMAP_PORT", DEFAULT_IMAP_PORT))

    # 1. the domain's own answer
    srv = _dig("SRV", SRV_RECORD.format(domain=domain))
    if srv:
        # "0 1 993 imap.fastmail.com."   — priority weight port target
        parts = srv.splitlines()[0].split()
        if len(parts) >= 4 and parts[3] not in (".", ""):
            host = parts[3].rstrip(".")
            if os.getenv("AMETHYST_IMAP_PORT") is None and parts[2].isdigit():
                port = int(parts[2])
            return host, port, "published by the domain (RFC 6186 SRV)"

    # 2. who holds the mailbox
    mx = _dig("MX", domain)
    for needle, note in NO_DIRECT_IMAP.items():
        if needle in mx:
            raise MailHostUnknown(f"{domain} is hosted by a provider without direct IMAP.\n  {note}")
    for needle, host in HOST_BY_MX:
        if needle in mx:
            if host == "imap.zoho.":            # keep Zoho's tenant region
                tld = next((t for t in ("zoho.eu", "zoho.in", "zoho.com.au") if t in mx), "zoho.com")
                host = "imap." + tld
            return host, port, f"inferred from MX ({mx.split()[-1].rstrip('.') if mx else '?'})"

    # 3. the convention, announced as the guess it is
    host = f"imap.{domain}"
    if verbose:
        print(f"  ! no SRV record and an unrecognised mail provider for {domain}.")
        print(f"    Trying {host} by convention — if the login is refused, the host")
        print(f"    is the likely cause, not the password. Override with:")
        print(f"      export AMETHYST_IMAP_HOST=imap.your-provider.com")
    return host, port, "guessed from the domain name"


IMAP_HOST = os.getenv("AMETHYST_IMAP_HOST", "")   # resolved per address at connect time

# Titan names the folder "Drafts"; some servers use INBOX.Drafts. Both tried.
DRAFT_FOLDER_CANDIDATES = ("Drafts", "INBOX.Drafts", "[Gmail]/Drafts")


@dataclass
class MailerResult:
    created: int
    skipped: int
    folder: str
    errors: list[str]


def _credentials() -> tuple[str, str]:
    user = os.getenv("AMETHYST_MAIL_USER") or os.getenv("TITAN_USER") or input("  IMAP username (e.g. you@yourdomain.com): ").strip()
    pw = os.getenv("AMETHYST_MAIL_PASS") or os.getenv("TITAN_PASS") or getpass.getpass(f"  password for {user} (not echoed, not stored): ")
    return user, pw


def _pick_folder(imap: imaplib.IMAP4_SSL) -> str:
    """Find the Drafts folder rather than assuming its name.

    Appending to a folder that does not exist fails with a message most people
    read as a login problem, and the name genuinely differs between servers.
    """
    try:
        typ, boxes = imap.list()
        names = [b.decode(errors="replace") for b in (boxes or [])]
    except Exception:
        names = []
    for cand in DRAFT_FOLDER_CANDIDATES:
        if any(f'"{cand}"' in n or n.endswith(" " + cand) for n in names):
            return cand
    # Some servers flag it rather than naming it conventionally
    for n in names:
        if "\\Drafts" in n:
            return n.rsplit(" ", 1)[-1].strip('"')
    return "Drafts"


def build_message(row: dict, sender: str, sender_name: str = "") -> EmailMessage:
    """One multipart/alternative message: plain text first, HTML second.

    Both parts, because a text-only client shows the plain one and a modern
    client shows the HTML — and because a message with no text alternative
    scores worse with spam filters than one with both.
    """
    msg = EmailMessage()
    msg["From"] = email.utils.formataddr((sender_name or "", sender))
    msg["To"] = row["to"]
    msg["Subject"] = row["subject"]
    msg["Date"] = email.utils.formatdate(localtime=True)
    msg["Message-ID"] = email.utils.make_msgid(domain=sender.split("@")[-1])
    msg.set_content(row.get("body_text", ""))
    if row.get("body_html"):
        msg.add_alternative(row["body_html"], subtype="html")
    return msg


def create_drafts(rows: list[dict], sender_name: str = "", limit: int = 0,
                  dry_run: bool = False) -> MailerResult:
    rows = rows[:limit] if limit else rows
    if dry_run:
        return MailerResult(created=0, skipped=len(rows), folder="(dry run)", errors=[])

    user, pw = _credentials()
    try:
        host, port, how = imap_host_for(user)
    except MailHostUnknown as e:
        return MailerResult(0, len(rows), "", [str(e)])
    print(f"  connecting to {host}:{port}  ({how})")
    errors: list[str] = []
    ctx = ssl.create_default_context()
    try:
        imap = imaplib.IMAP4_SSL(host, port, ssl_context=ctx)
    except Exception as e:
        return MailerResult(0, len(rows), "", [f"cannot reach {host}:{port} — {e}"])

    try:
        imap.login(user, pw)
    except imaplib.IMAP4.error as e:
        # the server's own words; never the password, never a stack trace
        hint = ("the host was guessed from the domain name and is the first thing "
                "to doubt — a wrong host accepts the connection and refuses the "
                "login exactly like a wrong password"
                if how.startswith("guessed") else
                "if the password is right the host may still be wrong — a mailbox "
                "resold through another provider refuses the login the same way")
        return MailerResult(0, len(rows), "", [
            f"login refused by {host} ({how}): {e}",
            hint,
            "find your provider's IMAP host in its help pages, then: "
            "export AMETHYST_IMAP_HOST=..."])
    finally:
        del pw

    folder = _pick_folder(imap)
    created = 0
    for r in rows:
        try:
            msg = build_message(r, user, sender_name)
            imap.append(folder, "\\Draft", imaplib.Time2Internaldate(time.time()),
                        msg.as_bytes())
            created += 1
        except Exception as e:
            errors.append(f"{r.get('to','?')}: {e}")
    try:
        imap.logout()
    except Exception:
        pass
    return MailerResult(created, len(rows) - created, folder, errors)


def write_eml(rows: list[dict], out_dir: Path, sender: str, sender_name: str = "",
              limit: int = 0) -> int:
    """Fallback with no credentials at all.

    .eml files open in Apple Mail, Outlook and Thunderbird, and can be dragged
    into most clients. Worth having because it needs no password, works offline,
    and lets you read a message in a real client before deciding to wire up IMAP.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = rows[:limit] if limit else rows
    for i, r in enumerate(rows, 1):
        msg = build_message(r, sender, sender_name)
        safe = "".join(c for c in (r.get("company") or r["to"]) if c.isalnum() or c in " -_")[:40]
        (out_dir / f"{i:02d}-{safe.strip() or 'lead'}.eml").write_bytes(msg.as_bytes())
    return len(rows)
