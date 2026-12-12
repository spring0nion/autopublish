"""Veto mode: picking which draft goes out next.

With `claude: true`, Claude reads the ten readiest-looking drafts and picks
one (prompts.RANK_PROMPT). Without Claude, or if Claude fails, it's the
draft with the best readiness_score: #priority first, then longer, recently
touched drafts that look like they have an ending. Either way the writer
gets a veto window before anything goes out.
"""
import logging
from datetime import datetime

from autopublish import prompts, scanner
from autopublish.claude_cli import ClaudeUnavailable, call_claude

log = logging.getLogger(__name__)


def pick(candidates, cfg):
    """The draft to queue, or None if there are no candidates. Never raises
    for Claude trouble: it falls back to the score."""
    if not candidates:
        return None
    ranked = sorted(candidates, key=scanner.readiness_score, reverse=True)
    if not cfg.get("claude", True) or len(ranked) == 1:
        return ranked[0]

    shortlist = ranked[:10]
    blocks = []
    for c in shortlist:
        preview = c["text"][:2000] + ("…" if len(c["text"]) > 2000 else "")
        header = f"## {c['filename']} ({c['word_count']} words)"
        if c.get("priority"):
            header += " [PRIORITY]"
        blocks.append(f"{header}\n{preview}")
    prompt = prompts.RANK_PROMPT.format(
        site_name=cfg["site"]["name"],
        today=datetime.now().strftime("%B %d, %Y"),
        candidates="\n\n---\n\n".join(blocks),
    )
    try:
        result = call_claude(prompt, cfg)
        name = result.get("pick") if isinstance(result, dict) else None
        for c in shortlist:
            if c["filename"] == name:
                c["pick_note"] = result.get("note", "")
                return c
        log.warning("Claude picked %r, which isn't on the shortlist; using the score instead", name)
    except ClaudeUnavailable as e:
        log.warning("Claude couldn't pick (%s); using the score instead", e.reason)
    return ranked[0]
