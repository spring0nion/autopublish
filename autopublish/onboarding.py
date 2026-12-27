"""`init`: a few questions, then config.yaml, written from config.example.yaml
so every setting keeps its explanation."""
import json
import os
import re
import sys
from pathlib import Path

from autopublish import config

EXAMPLE_PATH = config.ROOT / "config.example.yaml"


def fill(text, values):
    """Set `key: value` lines in the example config. A key is "name" at the
    top level or "section.name" one level in. Comments stay."""
    for key, value in values.items():
        section, _, name = key.rpartition(".")
        start = re.search(rf"(?m)^{section}:", text).end() if section else 0
        indent = "  " if section else ""
        # JSON strings are valid YAML, whatever characters are in them.
        line = f"{indent}{name}: {json.dumps(value, ensure_ascii=False)}"
        new, n = re.subn(rf"(?m)^{indent}{name}:[^#\n]*?(?=[ \t]*(?:#|$))", lambda m: line, text[start:], count=1)
        if not n:
            raise KeyError(key)
        text = text[:start] + new
    return text


def _ask(question, default="", ok=None):
    while True:
        answer = input(f"{question}{f' [{default}]' if default else ''}\n> ").strip() or default
        problem = ok(answer) if ok else None
        if not problem:
            return answer
        print(f"  {problem}")


def _yes(question):
    return input(f"{question} [y/N]\n> ").strip().lower() in ("y", "yes")


def _folder(answer):
    # Dragging a folder into Terminal pastes it quoted or with escaped spaces.
    return re.sub(r"\\(.)", r"\1", answer.strip("'\"")).strip()


def _url_problem(answer):
    if not re.match(r"https?://[^/\s]+", answer):
        return "The full address, please, starting with https://"


def run(path=None):
    path = Path(path or config.CONFIG_PATH)
    if path.exists():
        sys.exit(f"There's already a {path.name}. Change it in a text editor, or move it away to start over.")

    print("\nSix questions, then config.yaml is written. Nothing is published, and every\n"
          "answer can be changed later in that file. Enter takes the answer in [brackets].\n")
    values = {}
    drafts = _folder(_ask("Which folder are your drafts in? (You can drag it into this window.)", "~/Documents/drafts"))
    values["drafts_path"] = drafts
    values["site_path"] = _folder(_ask("\nWhich folder should the finished site be built in? An empty one.",
                                       "~/Sites/my-blog",
                                       lambda a: "That's your drafts folder; the site needs its own."
                                       if _folder(a).rstrip("/") == drafts.rstrip("/") else None))
    values["site_url"] = _ask("\nWhat will the site's address be? (Not sure yet? https://example.com will do for now.)",
                              ok=_url_problem).rstrip("/")
    values["site.name"] = _ask("\nWhat's the blog called?", "my blog")
    values["mode"] = _ask("\nHow should posts go out? (The README explains all three.)\n"
                          "  tag       you tag a draft #publish, and it goes out within half an hour\n"
                          "  schedule  tagged drafts wait for your publish day\n"
                          "  veto      it picks a draft, and emails you first so you can say no", "tag",
                          lambda a: None if a in config.MODES else "tag, schedule or veto")
    values["claude"] = _yes("\nShould Claude fix typos before a post goes out? This needs Claude Code on this\n"
                            "computer, and sends drafts to Anthropic.")

    text = fill(EXAMPLE_PATH.read_text(encoding="utf-8"), values)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)   # it will hold passwords
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    cfg = config.load(path)
    for key in ("drafts_path", "site_path"):
        folder = Path(cfg[key])
        if not folder.is_dir():
            folder.mkdir(parents=True, exist_ok=True)
            print(f"\nCreated {folder}")

    print(f"""
Written: {path}

Next:
  python -m autopublish preview   see the site on your computer
  python -m autopublish check     what's set up, and what isn't yet

To put the site online, fill in `sftp` or `deploy_command` in config.yaml.""")
    if values["mode"] == "veto":
        print("Veto mode also needs `email`, so it can ask you.")
    print()
