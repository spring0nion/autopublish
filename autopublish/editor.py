"""Turning a draft into a post: title, slug, date, and the optional copy-edit."""
import logging
import re
from datetime import datetime
from pathlib import Path

from autopublish import prompts, tags
from autopublish.claude_cli import ClaudeUnavailable, call_claude

log = logging.getLogger(__name__)


def reference_post(cfg):
    """A little of something already published, so Claude knows the voice."""
    for html_file in sorted((Path(cfg["site_path"]) / "posts").glob("*.html")):
        html = html_file.read_text(encoding="utf-8")
        text = re.sub(r"<[^>]+>", " ", html)
        text = re.sub(r"\s+", " ", text).strip()
        return text[:1500]
    return "(nothing published yet)"


def _slugify(text):
    slug = text.lower().strip()
    slug = re.sub(r"[^\w\s-]", "", slug)
    slug = re.sub(r"[\s_]+", "-", slug)
    slug = re.sub(r"-+", "-", slug)
    return slug.strip("-")[:60] or "post"


def _title_from_filename(filename):
    return Path(filename).stem.strip()


def split_title(text):
    """(title, body), both without control tags. The title is a leading `# `
    heading, or None. Tags go first, so `#publish` on the first line, above
    the heading, isn't taken for a title."""
    text = tags.strip_control_tags(text)
    first, _, rest = text.lstrip().partition("\n")
    if not first.startswith("#"):
        return None, text
    title = re.sub(r"#\w+", "", first.lstrip("#").strip()).strip()
    return (title or None), rest.strip("\n")


def prepare(candidate):
    """Title, slug and text of a draft, without any copy-edit."""
    if candidate.get("date_override"):
        post_date = candidate["date_override"]
    else:
        post_date = datetime.fromtimestamp(candidate["modified"]).strftime("%Y-%m-%d")
    h1_title, body_text = split_title(candidate["text"])
    title = h1_title or _title_from_filename(candidate["filename"])
    slug = _slugify(title)
    return {
        "title": title,
        "slug": slug,
        "date_slug": f"{post_date}-{slug}",
        "edited_text": body_text,
        "changes": [],
        "editorial_note": "",
    }


def _edit_problem(original, result):
    """Why a copy-edit can't be used, or None. Fixing typos hardly changes the
    number of words; if it changed a lot, text was cut off or rewritten."""
    text = result.get("edited_text") if isinstance(result, dict) else None
    if not isinstance(text, str) or not text.strip():
        return "Claude's reply had no edited text in it"
    before, after = len(original.split()), len(text.split())
    if abs(after - before) > max(5, before * 0.05):
        return f"Claude changed more than typos ({before} words became {after}), so its version wasn't used"
    return None


def edit(candidate, cfg, dry_run=False):
    """The draft, copy-edited by Claude when `claude: true`.

    Never fails: if Claude is off, unavailable or answers nonsense, the draft
    goes out as written. In the last two cases `claude_error` says why, so
    the caller can tell the writer.
    """
    post = prepare(candidate)
    if dry_run or not cfg.get("claude", True):
        return post

    prompt = prompts.EDIT_PROMPT.format(
        site_name=cfg["site"]["name"],
        reference_post=reference_post(cfg),
        draft_text=post["edited_text"],
    )
    try:
        result = call_claude(prompt, cfg)
        problem = _edit_problem(post["edited_text"], result)
        if problem:
            raise ClaudeUnavailable(problem)
    except ClaudeUnavailable as e:
        log.warning("Copy-edit failed (%s), publishing the text as written", e.reason)
        post["editorial_note"] = "No copy-edit this time; it went out as you wrote it."
        post["claude_error"] = e.reason
        return post

    post["edited_text"] = result["edited_text"]
    changes = result.get("changes")
    post["changes"] = [c for c in changes if isinstance(c, dict)] if isinstance(changes, list) else []
    post["editorial_note"] = str(result.get("editorial_note") or "")
    return post
