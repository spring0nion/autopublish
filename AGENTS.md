# autopublish: notes for AI coding assistants

This file is for Claude Code, Codex and similar tools (`CLAUDE.md` only points here). People are welcome to read it too. `README.md` covers what the tool does for its user; this file covers how the code fits together and what's easy to break.

## Helping someone set it up

The people using this are often anxious about publishing. Keep setup calm and concrete:

- No `config.yaml` yet? `python -m autopublish init` asks for the basics and writes it. It's interactive, so have the person run it, or copy `config.example.yaml` and fill it in with them.
- `python -m autopublish preview` shows the site locally and publishes nothing. It's the most reassuring first step. It runs until Ctrl-C.
- Then `python -m autopublish check`. It changes nothing and lists, line by line, what works and what doesn't. Fix the FIX lines one at a time.
- `python -m autopublish scan` shows what would go out next without publishing anything. Run it before `install_job.sh`, so nothing goes out by surprise.
- `config.yaml` holds passwords. Don't print them, and don't commit them (the file is in `.gitignore`).
- **Your shell may not be able to read the drafts folder.** On macOS some folders (iA Writer's container, `~/Documents`) are privacy-protected, and a process without access sees an *empty* folder, not an error. `check` and `scan` detect this. If they report it, ask the person to run the command in their own Terminal; don't conclude there are no drafts.
- Never publish on someone's behalf without asking: `publish`, `poll`, `rebuild` and `withdraw` change a live website.

## Layout

| File | What it does |
|---|---|
| `autopublish/cli.py` | Commands; `run_mode` is the per-mode publishing logic of `poll` |
| `autopublish/config.py` | Loads `config.yaml`, fills defaults (`normalize`), `email_on`, `upload_on` |
| `autopublish/onboarding.py` | `init`: questions, then `config.yaml` from `config.example.yaml` with its comments kept |
| `autopublish/preview.py` | `preview`: `full_rebuild` on copies of the config and state, into a temp folder, served on localhost |
| `autopublish/state.py` | `state.json`: published posts, veto queue, veto counts, last publish slot |
| `autopublish/scanner.py` | Finds candidate drafts (`pool="tagged"` or `"all"`), settle check, order, `readiness_score` |
| `autopublish/schedule.py` | Publish days: `latest_slot`, `next_slot`, `due` |
| `autopublish/veto.py` | Veto mode: queue a pick, read replies over IMAP, publish at the deadline |
| `autopublish/picker.py` | Veto mode: choose a draft (Claude, falling back to `readiness_score`) |
| `autopublish/editor.py` | Title/slug/date from a draft; optional Claude copy-edit |
| `autopublish/prompts.py` | The Claude prompts |
| `autopublish/claude_cli.py` | Runs `claude -p … --output-format json` and classifies failures |
| `autopublish/publisher.py` | Writes pages into `site_path`, puts them online (SFTP, `deploy_command`), stylesheet sync, edit sync, about/imprint, rebuild, withdraw |
| `autopublish/builder.py` | All HTML. `Site` carries the config's `site:` block |
| `autopublish/converter.py` | The small Markdown dialect → body HTML |
| `autopublish/tags.py` | `#publish`, `#nopublish`, `#priority`, `#date` detection and stripping |
| `autopublish/notifier.py` | Email (optional) and macOS notifications |
| `autopublish/fsutil.py` | `safe_rglob`: retries directory walks interrupted by iCloud sync |
| `install_job.sh`, `plists/autopublish.plist.template` | The launchd job (every 30 minutes, `poll`) |
| `tests/test_pipeline.py` | End-to-end tests of the modes, with temp folders, no network |
| `tests/test_robustness.py` | Failures, odd drafts, init, preview, and uploads to a local SFTP server and git repository |
| `examples/drafts/` | Invented drafts for `preview --example`; a test builds them |

## How a run works

One job, every 30 minutes: `python -m autopublish poll`. It takes a lock first (`cli._only_one`), so it never overlaps with a command run by hand. The stylesheet is synced, then, unless `paused` is set, `run_mode` publishes by mode, then edits, the about/imprint pages and the withdrawn pages are synced in every mode.

- **tag:** every settled `#publish` draft goes out, `#priority` first, then oldest-saved. One failure doesn't stop the others. A repeating failure is emailed at most once a day per draft (`state.json` `error_emails`).
- **schedule:** `schedule.due` returns the most recent publish time not yet handled; then up to `schedule.per_day` tagged drafts go out and the slot is marked done. If all of them failed (usually no network yet after waking), it isn't, and the next run tries again. The very first run in this mode only records the current slot, so switching modes never publishes on the spot. A missed slot (computer asleep) is handled once on wake, never several.
- **veto:** every run, `veto.process_queue` checks the queued draft: if it's gone, has `#nopublish`, or (with `from: tagged`) lost its `#publish`, the queue is cleared silently. A reply cancels it and counts a veto (and emails the witness, if set). At the deadline it's published; if the `.txt` changed during the window, the file as it is now is published, without the copy-edit. The queue is cleared only after publishing worked. On a due slot with an empty queue, `veto.queue_next` picks, copy-edits and emails; if the mail server can't be reached, the slot stays open for the next run.

"Settled" means not saved for `settle_minutes`: many editors save while typing, and without this a draft would go out the moment `#publish` was typed.

## Things that are easy to break

- **`state.json`'s `published` list is what stops re-publishing.** The scanner skips a draft because its filename is listed there. Withdrawn posts stay listed (with `"withdrawn": "YYYY-MM-DD"`) for the same reason: their `.txt` often still contains `#publish`. Never drop entries. Anything that lists posts on the site must use `state.live_posts()`.
- **Filenames are compared in NFC** (`state.normalize_filename`). macOS lists accented filenames in NFD; without this an accented post gets published again on every run.
- **`publisher.publish` adds the new post to an in-memory copy of the state** before building the index, feed and archive, because the caller records it in `state.json` only after the upload succeeds. That ordering means a failed upload leaves nothing recorded, and the next run retries.
- **`_extract_post_body` reads a post back out of its generated page** (the index shows the newest post; the feed carries full text). It looks for the exact `<div class="post-body">` and the last `</div>` before `</article>`. Keep the post-body div the last div in the article. The withdrawn page's div is `post-body withdrawn-note` precisely so it is *not* read back as a post.
- **Titles and bodies are split in one place, `editor.split_title`**, which strips control tags first. `#publish` on the line above the heading would otherwise be taken for the title. `text_to_html` gets text without a title and must not drop a leading `#` line: it may be a `## subheading`.
- **`style.css` isn't uploaded to a site that had posts before `state.json` had a `style` entry**, until the file changes: the copy on the server may have been put there by hand and differ. See `publish_style_if_changed`.
- **Root-relative links go through `Site.base`**, because a site can live in a folder (`https://someone.github.io/blog`). A literal `href="/…"` breaks those.
- **Every network call needs a timeout.** launchd doesn't start a second run while one hangs, so one silent server would stop publishing for good.
- **The SFTP server's key is remembered in `known_hosts`** on first connect, and checked before the password is sent. Don't go back to a bare `paramiko.Transport`, which checks nothing.
- **Post pages don't contain the entries list**; a script fetches it from `index.html`. Otherwise every post page would need re-uploading on each publish.
- **Uploads never delete.** A changed `#date` or title leaves the old page on the server. `withdraw --all` offers a confirmed cleanup.
- **The Claude CLI reports API failures on stdout**, often with exit code 0 and empty stderr: `{"is_error": true, "api_error_status": 401, …}`. `claude_cli.call_claude` checks `is_error` before the exit code. An expired login can say `authentication_error` (401) or a bare `Not logged in` with no status; `_AUTH_MARKERS` matches both.
- **`claude setup-token` only prints the token.** It must be stored as `claude_oauth_token` in `config.yaml` (`set_claude_token.sh` does that), and `_claude_env` passes it to the CLI as `CLAUDE_CODE_OAUTH_TOKEN`. The launchd job has a bare environment, so a shell `export` doesn't reach it.
- **A failed copy-edit never blocks publishing.** `editor.edit` always returns a post; `claude_error` in it makes the caller send a heads-up email.
- **`safe_rglob` materialises the walk** and retries the whole thing on `InterruptedError` (iCloud-synced folders raise EINTR mid-`scandir`). A generator can't be resumed after it raises.
- **Veto replies are matched by `In-Reply-To`/`References` against the Message-ID we set** (`notifier._send_email` sets one explicitly; smtplib doesn't), or by any message from `email.to` dated after the draft was queued. Only unread messages count, and a matched one is marked read.
- **`find_source` skips `#nopublish` files and excluded folders**, so a backup copy with the same filename, or another blog's draft in a shared folder, is never used.

## Conventions

- No personal data in tracked files: no real names, addresses, email addresses or draft titles in code, examples, tests or logs. `logs/` and `state.json` are ignored for that reason.
- Messages to the writer (emails, CLI output) are short, factual and calm. They say what happened and what, if anything, to do. No exclamation marks, no pep talk.
- Run `python -m unittest discover tests` after changes. Add a test for any new mode behaviour.
- Update this file when you find something non-obvious.
