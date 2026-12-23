"""Veto mode: on a publish day the pipeline picks a draft and emails it to
you. Reply to that email (anything at all) and it doesn't go out; it goes
back into the pile and may come up again another day. If you don't reply
within veto.hours, it's published.

Other ways to stop it, without a reply: add #nopublish to the draft, or (with
veto.from: tagged) remove its #publish tag. Edits you make to the .txt during
the window are published as they are at the deadline.
"""
import email
import imaplib
import logging
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path

from autopublish import config, editor, fsutil, notifier, picker, publisher, scanner, state, tags

log = logging.getLogger(__name__)


def queue_next(cfg, current_state, dry_run=False):
    """Pick a draft, copy-edit it and email it with the veto deadline.
    Returns the queued title, or None if there was nothing to pick."""
    if not config.email_on(cfg):
        msg = "Veto mode needs email (email.from_address, email.password, email.to in config.yaml)."
        log.error(msg)
        notifier.macos_notification("autopublish", msg)
        return None

    candidates = scanner.scan_drafts(cfg, current_state, pool=cfg["veto"]["from"])
    settle = float(cfg["settle_minutes"])
    candidates = [c for c in candidates if scanner.is_settled(c, settle)]
    if not candidates:
        log.info("Publish day, but no drafts to pick from.")
        return None

    choice = picker.pick(candidates, cfg)
    log.info("Picked %s (%d words)", choice["filename"], choice["word_count"])
    edited = editor.edit(choice, cfg, dry_run=dry_run)
    if choice.get("pick_note"):
        edited["editorial_note"] = (choice["pick_note"] + " " + edited.get("editorial_note", "")).strip()
    if dry_run:
        log.info("Dry run: would email %r with a %s-hour veto window", edited["title"], cfg["veto"]["hours"])
        return edited["title"]

    deadline = datetime.now() + timedelta(hours=float(cfg["veto"]["hours"]))
    message_id = notifier.notify_veto_window(cfg, edited, deadline,
                                             state.veto_count(current_state, choice["filename"]))
    if not message_id:
        # No email, no chance to say no: nothing is queued, nothing goes out.
        log.error("The veto email for %r couldn't be sent, so it isn't queued.", edited["title"])
        notifier.macos_notification("autopublish", "Couldn't send the veto email; nothing was queued.")
        return None
    state.set_queue(current_state, choice, edited, deadline, message_id)
    log.info("Queued %r, publishing at %s unless you reply", edited["title"], deadline.strftime("%H:%M"))
    return edited["title"]


def process_queue(cfg, current_state, now=None):
    """Every run: handle a reply, a stopped draft, or a passed deadline."""
    q = current_state.get("queue")
    if not q:
        return
    if state.is_published(current_state, q["source"]):
        state.clear_queue(current_state)   # e.g. published by hand in the meantime
        return

    src = publisher.find_source(Path(cfg["drafts_path"]), q["source"], cfg["exclude_dirs"])
    if src is None:
        log.info("%s is gone or tagged #nopublish, so it won't go out", q["source"])
        state.clear_queue(current_state)
        return
    text = fsutil.read_draft(src)
    if cfg["veto"]["from"] == "tagged" and not tags.has_publish_tag(text):
        log.info("#publish was removed from %s, so it won't go out", q["source"])
        state.clear_queue(current_state)
        return

    reply = reply_received(cfg, q)
    if reply is True:
        count = state.add_veto(current_state, q["source"])
        log.info("Reply received: %r waits (vetoed %d times)", q["title"], count)
        notifier.notify_vetoed(cfg, q["title"], count)
        return

    if not state.queue_deadline_passed(current_state, now):
        return
    if reply is None:
        # The inbox couldn't be read, so a reply may be sitting there unseen.
        # Hold the post until it can be checked; never publish over a veto.
        notifier.notify_error_throttled(
            cfg, current_state, "veto-inbox", "checking for veto replies", inbox_login_error(cfg) or
            "the inbox couldn't be read",
            hint=f'"{q["title"]}" is on hold and won\'t go out until the inbox can be read. '
                 "Check email.imap_host and the password in config.yaml.")
        return

    mtime = src.stat().st_mtime
    if mtime > q["source_mtime"]:
        log.info("You edited %s during the veto window; publishing the file as it is now", q["source"])
        candidate = {"filename": q["source"], "text": text, "modified": mtime,
                     "date_override": tags.date_tag(text) or q["slug"][:10]}
        edited = editor.prepare(candidate)
    else:
        edited = {"title": q["title"], "date_slug": q["slug"], "edited_text": q["edited_text"],
                  "changes": q.get("changes", []), "editorial_note": q.get("editorial_note", "")}
    # Only once it's out: if the upload fails, the queue stays and the next
    # run tries again.
    publisher.deliver(cfg, current_state, q["source"], mtime, edited)
    state.clear_queue(current_state)


def inbox_login_error(cfg):
    """None if the pipeline's inbox can be opened, else the error as text."""
    e = cfg["email"]
    try:
        mail = imaplib.IMAP4_SSL(e["imap_host"], int(e["imap_port"]), timeout=notifier.TIMEOUT_SECONDS)
        mail.login(e["from_address"], e["password"])
        mail.logout()
        return None
    except Exception as exc:
        return str(exc) or exc.__class__.__name__


def reply_received(cfg, queued):
    """True if the inbox has a reply to the veto email, or any message from
    you (email.to) since the draft was queued. Any content counts as a veto.
    False if not. None if the inbox couldn't be read: the caller must then
    hold the post, not publish it."""
    e = cfg["email"]
    queued_at = datetime.fromisoformat(queued["queued_at"])
    try:
        mail = imaplib.IMAP4_SSL(e["imap_host"], int(e["imap_port"]), timeout=notifier.TIMEOUT_SECONDS)
        mail.login(e["from_address"], e["password"])
        mail.select("INBOX")
        since = (queued_at - timedelta(days=1)).strftime("%d-%b-%Y")
        _, ids = mail.search(None, f"(SINCE {since} UNSEEN)")
        for msg_id in (ids[0].split() if ids and ids[0] else []):
            _, data = mail.fetch(msg_id, "(BODY.PEEK[HEADER])")
            msg = email.message_from_bytes(data[0][1])
            if not _is_veto(msg, queued, e["to"], queued_at):
                continue
            mail.store(msg_id, "+FLAGS", "\\Seen")
            mail.logout()
            return True
        mail.logout()
    except Exception as exc:
        log.error("Couldn't check the inbox for a veto reply: %s", exc)
        return None
    return False


def _is_veto(msg, queued, writer_address, queued_at):
    """A reply to the veto email, or any message from the writer sent after
    the draft was queued."""
    refs = f"{msg.get('In-Reply-To', '')} {msg.get('References', '')}"
    if queued.get("message_id") and queued["message_id"] in refs:
        return True
    if writer_address.lower() not in (msg.get("From") or "").lower():
        return False
    try:
        sent = parsedate_to_datetime(msg.get("Date"))
        if sent.tzinfo is not None:
            sent = sent.astimezone().replace(tzinfo=None)
        return sent >= queued_at
    except Exception:
        return True
