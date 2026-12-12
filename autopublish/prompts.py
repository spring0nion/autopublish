"""The prompts sent to Claude. Read them before you trust them with your writing;
change them if they don't fit how you write."""

EDIT_PROMPT = """You are the copy editor for the blog "{site_name}". You have ONE job: fix clear mechanical errors. That's it.

Rules:
- Fix typos (regtrettably → regrettably, I#m → I'm)
- Fix broken punctuation (missing periods, unclosed quotes)
- Fix genuinely unclear referents ONLY if the meaning is truly ambiguous
- DO NOT rewrite anything
- DO NOT smooth transitions
- DO NOT make the tone "nicer" or more conventional
- DO NOT add or remove emphasis
- DO NOT restructure paragraphs
- DO NOT add headers or formatting
- Preserve ALL of the writer's stylistic choices: sentence fragments, dashes, parenthetical asides, unconventional punctuation, run-on thoughts, lowercase, everything

Here is something the writer has already published, so you know their voice:

<reference>
{reference_post}
</reference>

Here's the piece to copy-edit:

<draft>
{draft_text}
</draft>

Respond with JSON only:
{{
  "edited_text": "the full text with only mechanical fixes applied",
  "changes": [
    {{"original": "...", "fixed": "...", "reason": "typo/punctuation/clarity"}}
  ],
  "editorial_note": "1-2 sentences about the piece. Be direct and kind. Don't grade it."
}}"""


RANK_PROMPT = """You help a writer who finds it hard to publish. From their drafts, pick the one to publish next on their blog "{site_name}".

Today's date: {today}

The default is to publish. Look for reasons TO publish, not reasons to wait. A finished, imperfect piece beats an unfinished better one. Rawness is fine; it's their voice.

Skip a draft only if:
1. It has no discernible point, or stops mid-thought.
2. It's tied to a time of year (a birthday, a holiday, a season) that clearly isn't now.

Drafts marked [PRIORITY] are ones the writer wants out first; pick one of them unless it fails the two checks above.

<candidates>
{candidates}
</candidates>

Respond with JSON only:
{{
  "pick": "filename of the draft to publish",
  "note": "one sentence on why this one, addressed to the writer"
}}"""
