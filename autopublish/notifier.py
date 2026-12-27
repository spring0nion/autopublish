"""Telling you what happened: email when it's set up, and a macOS notification."""
import logging
import smtplib
import ssl
import subprocess
import sys
from datetime import datetime
from email.mime.text import MIMEText
from email.utils import formatdate, make_msgid

from autopublish import config

log = logging.getLogger(__name__)

SIGNATURE = "\n—autopublish\n"

# A failure that repeats every 30 minutes is emailed at most once a day.
ERROR_EMAIL_EVERY_HOURS = 24

# Without a timeout, a server that never answers would hang the job for good:
# launchd doesn't start a second run while one is still going.
TIMEOUT_SECONDS = 60


def _smtp(cfg):
    """A logged-in SMTP connection. Port 465 is TLS from the start; the others upgrade."""
    e = cfg["email"]
    host, port = e["smtp_host"], int(e["smtp_port"])
    context = ssl.create_default_context()
    if port == 465:
        server = smtplib.SMTP_SSL(host, port, timeout=TIMEOUT_SECONDS, context=context)
    else:
        server = smtplib.SMTP(host, port, timeout=TIMEOUT_SECONDS)
    try:
        if port != 465:
            server.starttls(context=context)
        server.login(e["from_address"], e["password"])
    except Exception:
        server.close()
        raise
    return server


def smtp_login_error(cfg):
    """None if email can be sent, else the error as text."""
    try:
        with _smtp(cfg):
            return None
    except Exception as exc:
        return str(exc) or exc.__class__.__name__


def _send_email(cfg, to_address, subject, body):
    """Send a plain-text email. Returns its Message-ID, or None if it failed
    or email isn't set up."""
    if not config.email_on(cfg) or not to_address:
        return None
    e = cfg["email"]
    msg = MIMEText(body, "plain", "utf-8")
    msg["From"] = f"autopublish <{e['from_address']}>"
    msg["To"] = to_address
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=e["from_address"].split("@")[-1])
    try:
        with _smtp(cfg) as server:
            server.send_message(msg)
        log.info("Emailed %s: %s", to_address, subject)
        return msg["Message-ID"]
    except Exception as exc:
        log.error("Couldn't email %s: %s", to_address, exc)
        return None


def _to_writer(cfg, subject, body):
    return _send_email(cfg, cfg["email"].get("to"), subject, body)


def macos_notification(title, body):
    if sys.platform != "darwin":
        return
    title, body = (s.replace("\\", "\\\\").replace('"', '\\"') for s in (title, body))
    try:
        subprocess.run(["osascript", "-e", f'display notification "{body}" with title "{title}"'],
                       check=True, timeout=5, capture_output=True)
    except Exception as exc:
        log.warning("macOS notification failed: %s", exc)


def post_url(cfg, slug):
    return f"{cfg['site_url']}/posts/{slug}.html"


def _changes_block(changes):
    if not changes:
        return ""
    lines = "\n".join(f"  '{c.get('original')}' → '{c.get('fixed')}' ({c.get('reason')})" for c in changes)
    return f"""
The copy-edit fixed:
{lines}

These fixes are on the site but not in your .txt file. If you edit the file
later (or run rebuild), the site goes back to your wording, so copy over any fix you want to keep.
"""


def notify_published(cfg, edited):
    title = edited["title"]
    body = f'"{title}" is out.\n\n{post_url(cfg, edited["date_slug"])}\n'
    if edited.get("editorial_note"):
        body += f"\n{edited['editorial_note']}\n"
    body += _changes_block(edited.get("changes"))
    body += ("\nIf you change your mind, this takes it down again:\n"
             f"    python -m autopublish withdraw {edited['date_slug']}\n")
    body += SIGNATURE
    _to_writer(cfg, f'"{title}" is out', body)
    macos_notification("autopublish", f'"{title}" is out.')


def notify_revised(cfg, title, slug, revision_date):
    body = f""""{title}" was updated on the site with your latest edits.

{post_url(cfg, slug)}
{SIGNATURE}"""
    _to_writer(cfg, f'"{title}" updated', body)
    macos_notification("autopublish", f'"{title}" updated with your edits.')


def notify_veto_window(cfg, edited, deadline, times_vetoed):
    """The veto email. Returns its Message-ID, so a reply can be matched."""
    title = edited["title"]
    when = deadline.strftime("%H:%M")
    again = ""
    if times_vetoed:
        again = f"\n(It's come up {times_vetoed + 1} times now. No pressure; just so you know.)\n"
    note = f"\n{edited['editorial_note']}\n" if edited.get("editorial_note") else ""
    body = f"""This goes out at {when} today, unless you reply:

    "{title}"
{note}{again}
Reply with anything (a single letter is enough) and it won't go out. It goes
back into your drafts and may come up again another day.

To change it first, edit the .txt file. What's in the file at {when} is what's published.

---

{edited['edited_text']}

---
{_changes_block(edited.get('changes'))}{SIGNATURE}"""
    macos_notification("autopublish", f'"{title}" goes out at {when}. Check your email to stop it.')
    return _to_writer(cfg, f'"{title}" goes out at {when}', body)


def notify_vetoed(cfg, title, count):
    _to_writer(cfg, f'"{title}" is staying in your drafts',
               f'Got it. "{title}" is not going out.\n{SIGNATURE}')
    witness = cfg["veto"].get("witness")
    if witness:
        site = cfg["site"]["name"]
        _send_email(cfg, witness, f'{site}: a post was held back',
                    f"""A post for {site} was held back today. It's been held back
{count} time{'s' if count != 1 else ''} so far.

There's nothing you need to do. You get these because you agreed to be a
witness. (The post's title and text aren't shared with you.)
{SIGNATURE}""")


def notify_pipeline_error(cfg, stage, reason, hint=None, fatal=True):
    """Something broke. Email it, because a notification on a sleeping
    computer is easy to miss for weeks."""
    outcome = ("Nothing was published. The next run tries again." if fatal
               else "The run carried on without that step.")
    body = f"The {stage} failed.\n\n{reason}\n"
    if hint:
        body += f"\nWhat to do:\n{hint}\n"
    body += f"""
{outcome}

To run it by hand once it's fixed:

    cd "{config.ROOT}"
    source venv/bin/activate
    python -m autopublish poll

The log is in logs/autopublish.log.
{SIGNATURE}"""
    if not _to_writer(cfg, f"autopublish: {stage} failed", body):
        log.error("%s failed: %s", stage, reason)
    macos_notification("autopublish", f"{stage.capitalize()} failed: {reason[:120]}")


def notify_error_throttled(cfg, current_state, key, stage, reason, hint=None):
    """notify_pipeline_error, at most once per ERROR_EMAIL_EVERY_HOURS per key."""
    from autopublish import state
    sent = current_state.setdefault("error_emails", {})
    last = sent.get(key)
    now = datetime.now()
    if last and (now - datetime.fromisoformat(last)).total_seconds() < ERROR_EMAIL_EVERY_HOURS * 3600:
        log.warning("%s failed again: %s", stage, reason)
        return
    notify_pipeline_error(cfg, stage, reason, hint=hint, fatal=False)
    sent[key] = now.isoformat(timespec="seconds")
    state.save(current_state)
