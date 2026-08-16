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

# Titan's published endpoints. Overridable for any other IMAP host.
IMAP_PORT = int(os.getenv("AMETHYST_IMAP_PORT", "993"))

# Titan is resold — GoDaddy's "Professional Email" is Titan on secureserver.net
# hosts, reached through the same webmail. Both IMAP endpoints ACCEPT a
# connection, so picking the wrong one fails at LOGIN with an authentication
# error that reads exactly like a wrong password. The MX record says which
# tenant actually holds the mailbox, so ask it rather than guess.
HOST_BY_MX = (
    ("secureserver.net", "imap.secureserver.net"),
    ("titan.email", "imap.titan.email"),
    ("google", "imap.gmail.com"),
    ("outlook", "outlook.office365.com"),
    ("zoho", "imap.zoho.com"),
)


def imap_host_for(address: str) -> str:
    """Resolve the right IMAP host from the address's domain, or fall back."""
    if os.getenv("AMETHYST_IMAP_HOST"):
        return os.environ["AMETHYST_IMAP_HOST"]
    domain = address.split("@")[-1].strip().lower()
    try:
        import subprocess
        mx = subprocess.run(["dig", "+short", "MX", domain], capture_output=True,
                            text=True, timeout=8).stdout.lower()
    except Exception:
        mx = ""
    for needle, host in HOST_BY_MX:
        if needle in mx:
            return host
    return "imap.titan.email"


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
    host = imap_host_for(user)
    print(f"  connecting to {host}:{IMAP_PORT}")
    errors: list[str] = []
    ctx = ssl.create_default_context()
    try:
        imap = imaplib.IMAP4_SSL(host, IMAP_PORT, ssl_context=ctx)
    except Exception as e:
        return MailerResult(0, len(rows), "", [f"cannot reach {host}:{IMAP_PORT} — {e}"])

    try:
        imap.login(user, pw)
    except imaplib.IMAP4.error as e:
        # the server's own words; never the password, never a stack trace
        return MailerResult(0, len(rows), "", [
            f"login refused by {host}: {e}",
            "if the password is right, the host may be wrong — a mailbox resold "
            "through another provider accepts the connection and rejects the login. "
            "Override with AMETHYST_IMAP_HOST=..."])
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
