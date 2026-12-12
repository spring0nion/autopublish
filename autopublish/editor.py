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


def _title_from_text(text):
    """Title from a leading # heading, without tags. Returns (title, rest) or (None, text)."""
    lines = text.lstrip().splitlines()
    if not lines or not lines[0].startswith("#"):
        return None, text
    heading = lines[0].lstrip("#").strip()
    heading = re.sub(r"#date[:\s]+\d{4}-\d{2}-\d{2}", "", heading, flags=re.IGNORECASE)
    heading = re.sub(r"#\w+", "", heading)
    title = heading.strip()
    remaining = "\n".join(lines[1:]).lstrip()
    return (title or None), remaining


def prepare(candidate):
    """Title, slug and text of a draft, without any copy-edit."""
    if candidate.get("date_override"):
        post_date = candidate["date_override"]
    else:
        post_date = datetime.fromtimestamp(candidate["modified"]).strftime("%Y-%m-%d")
    h1_title, body_text = _title_from_text(candidate["text"])
    body_text = tags.strip_control_tags(body_text)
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
        if not isinstance(result, dict) or "edited_text" not in result:
            raise ClaudeUnavailable("Claude's reply had no edited text in it")
    except ClaudeUnavailable as e:
        log.warning("Copy-edit failed (%s), publishing the text as written", e.reason)
        post["editorial_note"] = "No copy-edit this time; it went out as you wrote it."
        post["claude_error"] = e.reason
        return post

    post["edited_text"] = result["edited_text"]
    post["changes"] = result.get("changes", [])
    post["editorial_note"] = result.get("editorial_note", "")
    return post
