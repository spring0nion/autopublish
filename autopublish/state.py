"""state.json: what has been published, and what's waiting.

state.json is the record of what is on your site. Don't delete entries from
"published" by hand: the scanner skips a draft only because its filename is
listed there, so a deleted entry means the draft goes out again.
"""
import json
import os
import unicodedata
from datetime import datetime
from pathlib import Path

from autopublish.config import ROOT

STATE_PATH = ROOT / "state.json"


def _default():
    return {
        "published": [],     # [{source, slug, date, title, source_mtime, edit_history, withdrawn?}]
        "nopublish": [],     # [filename, ...]
        "queue": None,       # veto mode: the draft waiting out its veto window
        "veto_counts": {},   # veto mode: {filename: times vetoed}
        "last_slot": None,   # schedule and veto modes: the last publish time handled (ISO)
    }


def load(path=None):
    path = Path(path or STATE_PATH)
    state = _default()
    if path.exists():
        with open(path, encoding="utf-8") as f:
            state.update(json.load(f))
    state["_path"] = str(path)
    return state


def save(state):
    path = state.get("_path") or str(STATE_PATH)
    data = {k: v for k, v in state.items() if k != "_path"}
    # Written beside it and swapped in, so a crash or a full disk halfway
    # never leaves a broken state.json (which would forget what's published).
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def normalize_filename(name):
    """NFC. macOS lists accented filenames in NFD, while a name stored
    elsewhere is usually NFC; they look identical but don't compare equal."""
    return unicodedata.normalize("NFC", name)


def is_published(state, source_filename):
    """True for every post ever published, withdrawn ones included, so a
    withdrawn post is never published again."""
    name = normalize_filename(source_filename)
    return any(normalize_filename(p["source"]) == name for p in state["published"] if p.get("source"))


def is_withdrawn(post):
    return bool(post.get("withdrawn"))


def live_posts(state):
    """The posts that are on the site. Every list the site is built from uses this."""
    return [p for p in state.get("published", []) if not is_withdrawn(p)]


def withdrawn_posts(state):
    return [p for p in state.get("published", []) if is_withdrawn(p)]


def free_slug(state, slug):
    """slug, or slug-2, slug-3… if another post has it: two posts with the
    same title and date must not share a page. Withdrawn posts count too."""
    taken = {p["slug"] for p in state["published"]}
    candidate, n = slug, 2
    while candidate in taken:
        candidate, n = f"{slug}-{n}", n + 1
    return candidate


def record_publish(state, source, slug, title, source_mtime=None):
    state["published"].append({
        "source": normalize_filename(source),
        "slug": slug,
        "title": title,
        "date": datetime.now().strftime("%Y-%m-%d"),
        "source_mtime": source_mtime,
        "edit_history": [],
    })
    save(state)


def record_revision(state, slug, revision_date):
    for post in state["published"]:
        if post["slug"] == slug:
            post.setdefault("edit_history", []).append(revision_date)
            save(state)
            return


def update_source_mtime(state, slug, new_mtime):
    for post in state["published"]:
        if post["slug"] == slug:
            post["source_mtime"] = new_mtime
            save(state)
            return


# --- veto mode -------------------------------------------------------------

def set_queue(state, pick, edited, deadline, message_id):
    state["queue"] = {
        "source": pick["filename"],
        "source_mtime": pick["modified"],
        "title": edited["title"],
        "slug": edited["date_slug"],
        "edited_text": edited["edited_text"],
        "changes": edited.get("changes", []),
        "editorial_note": edited.get("editorial_note", ""),
        "deadline": deadline.isoformat(timespec="seconds"),
        "message_id": message_id,
        "queued_at": datetime.now().isoformat(timespec="seconds"),
    }
    save(state)


def clear_queue(state):
    state["queue"] = None
    save(state)


def veto_count(state, filename):
    return state.get("veto_counts", {}).get(normalize_filename(filename), 0)


def add_veto(state, filename):
    counts = state.setdefault("veto_counts", {})
    name = normalize_filename(filename)
    counts[name] = counts.get(name, 0) + 1
    state["queue"] = None
    save(state)
    return counts[name]


def queue_deadline_passed(state, now=None):
    q = state.get("queue")
    if not q:
        return False
    return (now or datetime.now()) >= datetime.fromisoformat(q["deadline"])
