"""Draft control tags: #publish, #priority, #date YYYY-MM-DD.

These steer the pipeline and must never reach the published page.
"""
import re
from datetime import datetime

# `#publish` as a whole tag: not `#published`, not `#nopublish` (which doesn't
# contain the substring anyway), not `##publish`.
_PUBLISH_RE = re.compile(r"(?<![\w#])#publish(?![\w-])", re.IGNORECASE)

_DATE_RE = re.compile(r"#date[:\s]+(\d{4}-\d{2}-\d{2})", re.IGNORECASE)

_CONTROL_TAG_RE = re.compile(
    r"[ \t]*(?<![\w#])#(?:publish|priority|date[ \t:]+\d{4}-\d{2}-\d{2})(?![\w-])[ \t]*",
    re.IGNORECASE,
)


def has_publish_tag(text):
    return bool(_PUBLISH_RE.search(text))


def has_nopublish_tag(text):
    """#nopublish anywhere. It wins over everything else."""
    return "#nopublish" in text.lower()


def has_priority_tag(text):
    return "#priority" in text.lower()


def date_tag(text):
    """The date in `#date YYYY-MM-DD`, or None. A date that doesn't exist
    (2026-13-45) counts as no date: one in a slug would break the archive."""
    m = _DATE_RE.search(text)
    if not m:
        return None
    try:
        datetime.strptime(m.group(1), "%Y-%m-%d")
    except ValueError:
        return None
    return m.group(1)


def strip_control_tags(text):
    """Remove control tags from the text. A line that held only tags is dropped."""
    out = []
    for line in text.splitlines():
        cleaned = _CONTROL_TAG_RE.sub(" ", line)
        if cleaned != line:
            if not cleaned.strip():
                continue
            # Keep the line's own indentation (nested list items use tabs).
            indent = line[: len(line) - len(line.lstrip())]
            cleaned = indent + cleaned.strip()
        out.append(cleaned)
    return "\n".join(out).strip()
