"""Finding drafts: which .txt files could go out next, and in what order."""
import logging
import time
from pathlib import Path

from autopublish import fsutil, state, tags
from autopublish.editor import split_title

log = logging.getLogger(__name__)


def scan_drafts(cfg, current_state, pool="tagged"):
    """Unpublished drafts that could go out, in the order they'd go.

    pool "tagged": only drafts tagged #publish (tag and schedule modes, and
    veto mode with veto.from: tagged).
    pool "all": every draft that isn't excluded, tagged #nopublish or shorter
    than veto.min_words (veto mode with veto.from: all).

    #nopublish always wins. Page sources (about, imprint, withdrawn) are never posts.
    """
    drafts_path = Path(cfg["drafts_path"])
    exclude_dirs = cfg.get("exclude_dirs", [])
    skip_names = page_sources(cfg)
    nopublish = {state.normalize_filename(n) for n in current_state.get("nopublish", [])}
    min_words = cfg["veto"]["min_words"] if pool == "all" else 0
    candidates = []

    for txt_file in fsutil.safe_rglob(drafts_path, "*.txt"):
        filename = state.normalize_filename(txt_file.name)
        if is_excluded(txt_file, drafts_path, exclude_dirs):
            continue
        if filename.casefold() in skip_names:
            continue
        if state.is_published(current_state, filename) or filename in nopublish:
            continue
        try:
            text = fsutil.read_draft(txt_file)
        except Exception as e:
            log.warning("Can't read %s, skipping it (is it saved as UTF-8 plain text?): %s", filename, e)
            continue
        if tags.has_nopublish_tag(text):
            continue
        if pool == "tagged" and not tags.has_publish_tag(text):
            continue

        if len(text.split()) < min_words:
            continue

        if not has_body(text):
            continue

        candidates.append(candidate(txt_file, text, current_state))

    candidates.sort(key=publish_order)
    return candidates


def candidate(txt_file, text, current_state):
    """What the rest of the code needs to know about one draft."""
    filename = state.normalize_filename(txt_file.name)
    stat = txt_file.stat()
    return {
        "path": str(txt_file),
        "filename": filename,
        "text": text,
        "word_count": len(text.split()),
        "modified": stat.st_mtime,
        "size": stat.st_size,
        "priority": tags.has_priority_tag(text),
        "date_override": tags.date_tag(text),
        "veto_count": state.veto_count(current_state, filename),
    }


def has_body(text):
    """False for a draft that's only tags and a title: nothing to publish yet."""
    return bool(split_title(text)[1].strip())


def page_sources(cfg):
    """Filenames under drafts_path that hold page text, not posts."""
    names = [cfg.get("about_file"), cfg.get("imprint_file"), cfg.get("withdrawn_file")]
    return {state.normalize_filename(n).casefold() for n in names if n}


def is_settled(candidate, settle_minutes, now=None):
    """True once the draft hasn't been saved for settle_minutes.

    Many editors save as you type, so without this a draft would go out the
    moment "#publish" is typed, possibly mid-sentence.
    """
    now = time.time() if now is None else now
    return now - candidate["modified"] >= settle_minutes * 60


def publish_order(candidate):
    """#priority first, then oldest-saved first."""
    return (not candidate["priority"], candidate["modified"])


def readiness_score(candidate, now=None):
    """A rough "how finished does this look" score, for veto mode when Claude
    isn't used to pick. Higher is readier. Deliberately simple."""
    now = time.time() if now is None else now
    score = min(candidate["word_count"] / 2000.0, 1.0) * 30          # substance
    days_old = (now - candidate["modified"]) / 86400
    score += max(0.0, 1.0 - days_old / 90) * 25                        # top of mind
    end = candidate["text"].rstrip()[-1:]
    if end in ".!?\"'”’":                                              # has an ending
        score += 20
    elif end in "):;":
        score += 10
    if candidate.get("priority"):
        score += 1000
    score -= candidate.get("veto_count", 0) * 5                        # vetoed ones still come back
    return score


def is_excluded(txt_file, drafts_path, exclude_dirs):
    """True if txt_file sits under any folder named in exclude_dirs.

    Matching is per path component and case-insensitive (macOS filesystems are
    case-insensitive by default), at any depth below drafts_path, so "Other
    blog" also excludes "Other blog/2026/whatever.txt". Paths outside
    drafts_path are never excluded.
    """
    if not exclude_dirs:
        return False
    try:
        rel = txt_file.relative_to(drafts_path)
    except ValueError:
        return False
    excluded = {d.strip("/").casefold() for d in exclude_dirs if d and d.strip("/")}
    return any(part.casefold() in excluded for part in rel.parts[:-1])
