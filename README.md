# autopublish

A small tool that publishes your writing for you, so you don't have to decide "is it ready?" again every single time.

You write in plain `.txt` files. autopublish turns them into a simple website and puts it online. How a draft gets from your folder onto the site is up to you: you tag it when it's ready, or it waits for a publish day, or the tool picks a draft itself and gives you a few hours to say no.

It was made for one blog, [fromtheabysmal.net](https://fromtheabysmal.net), by someone who found publishing harder than writing. It's here in case it helps you too. Clone it and change whatever you like. There's no support and no roadmap, but issues and forks are welcome.

---

## Three ways it can work

Pick one in `config.yaml` (`mode:`). You can switch any time.

**`tag`: you decide, it does the rest.** Put `#publish` anywhere in a draft. About half an hour later it's online, and you get an email with the link. There are no other steps and no publish button.

**`schedule`: you decide, it picks the day.** Tag drafts `#publish` whenever you like. They wait in line and go out on your publish days (say, Wednesdays at noon), one at a time. If you tag five drafts on a good evening, that's five weeks of posts.

**`veto`: it decides, you can say no.** On publish days the tool picks a draft by itself and emails it to you: *this goes out at 16:00*. Reply with anything at all and it doesn't go out; it goes back into your drafts. Don't reply and it's published. You can let it choose from every draft, or only from the ones you've tagged. Optionally, a friend gets a short note each time you hold one back. Nothing else is shared with them, not the post or its title. This mode is for when deciding is the hard part.

In every mode:

- **Nothing goes out while you're typing.** A draft waits until it hasn't been saved for 10 minutes.
- **Edits keep syncing.** Change a published `.txt` and the page updates within half an hour.
- **You can take things down again.** `python -m autopublish withdraw <post>` takes one post down, and `--all` takes down everything. The URL then shows a short note you write (or a default one). Your `.txt` files are never touched.
- **`#nopublish` always wins.** A draft with it never goes out, whatever else it says.
- **`paused: true`** in `config.yaml` stops anything new from going out until you set it back.

### Optional: a light copy-edit by Claude

If you use [Claude Code](https://claude.com/claude-code), autopublish can ask Claude to fix typos and broken punctuation before a post goes out. That's all it does: no rewriting, no smoothing, no "improvements". Your email lists every fix it made. The prompt is in `autopublish/prompts.py`; read it, and change it if it doesn't fit how you write. In veto mode, Claude also picks the draft.

Set `claude: false` and posts go out exactly as you wrote them. Veto mode then picks by a simple score instead: drafts tagged `#priority` first, then longer drafts you worked on recently that look like they have an ending.

---

## What you need

- **A Mac.** The scheduling uses macOS's launchd. The Python itself is plain, so a cron job on Linux should work, but that's untested.
- **Python 3.9 or newer.** `python3 --version` tells you.
- **Somewhere to write `.txt` files.** Any editor that saves plain text to a folder works. [iA Writer](https://ia.net/writer) is what this was built with.
- **Web hosting you can upload to with SFTP** (most shared hosting can). This is optional: without it, the site is only built in a folder on your computer, and you can put it online however you like.
- **Optional:** an email account for notifications (required for veto mode), and Claude Code for the copy-edit.

---

## Setting it up

This takes maybe half an hour, mostly filling in `config.yaml`. Every step can be undone.

```bash
git clone https://github.com/spring0nion/autopublish.git
cd autopublish
bash setup.sh
cp config.example.yaml config.yaml
```

1. **Fill in `config.yaml`.** Every setting is explained in the file. The only required ones are `drafts_path`, `site_path` and `site_url`. Leave `sftp`, `email` and `claude` for later if you like.
2. **Check it.** This changes nothing; it lists what works and what doesn't yet:
   ```bash
   source venv/bin/activate
   python -m autopublish check
   ```
3. **Give the site its look.** Link the stylesheet into your site folder (`check` prints the exact command), and upload `style.css` to your host once.
4. **See what would happen.** `python -m autopublish scan` lists the drafts that would go out next, and in what order. It publishes nothing.
5. **Start the job.** `bash install_job.sh` runs autopublish every 30 minutes while you're logged in. To stop it, run `bash install_job.sh --remove`.

If you use Claude: run `claude setup-token`, then `bash set_claude_token.sh`. The script stores the token and tests it. The token lasts a year.

### macOS privacy

Some apps' folders (iA Writer's included) are protected by macOS. A terminal without access doesn't get an error: it sees an empty folder, so "0 drafts" may just mean "not allowed to look". `check` tells you which it is. The installed job usually has access. For your terminal, go to System Settings > Privacy & Security > Full Disk Access.

---

## Writing

A draft is any `.txt` file in your drafts folder, including subfolders. The first line, if it starts with `#`, is the title. Otherwise the filename is.

| Tag | What it does |
|-----|-----|
| `#publish` | Ready (in `tag` and `schedule` mode, and `veto` with `from: tagged`). |
| `#nopublish` | Never publish this. Wins over everything. |
| `#priority` | Goes first. |
| `#date 2026-03-04` | Uses this date for the post instead of the file's. |

Tags can go anywhere in the file, and they're removed from the published page.

Formatting is a small piece of Markdown: `**bold**`, `*italic*`, `[a link](https://…)`, `- lists` (indent with tabs), `> quotes`, `---` for a divider, and footnotes written inline like `[^the footnote text]`.

Two more files are optional, both written like posts: `about.txt` becomes an About page, and `imprint.txt` an Imprint page, if your country requires one. If a file isn't there, neither is its page or link.

---

## Making it look like yours

- **Name, links, footer:** the `site:` block in `config.yaml`.
- **Everything visual:** `assets/style.css`. By default every piece of text is the same size in the system font, black on white, with the list of posts on the left and the text on the right. Upload `style.css` yourself after changing it; the pipeline doesn't.
- **The HTML itself:** `autopublish/builder.py`.

After changing `config.yaml`'s site settings or `builder.py`, run `python -m autopublish rebuild` to redo every page.

---

## When something goes wrong

When a run fails, you get an email if email is set up, plus a macOS notification. A failure that keeps repeating is emailed at most once a day. The details are in `logs/autopublish.log`.

Some things that have actually happened:

- **The Claude login expired.** Posts still go out, just without the copy-edit, and you get an email about it. To fix it, run `claude setup-token`, then `bash set_claude_token.sh`.
- **An iCloud-synced folder** sometimes interrupts the scan. It retries automatically.
- **The computer was asleep** at publish time. The first run after it wakes catches up, but only once: if it was off for a week, you won't get a week's posts at once.

`state.json` is the record of what has been published. Don't delete entries from it: that's how the tool knows a draft is already out, so a deleted entry gets published again.

---

## Commands

Run these from the `autopublish` folder after `source venv/bin/activate`.

```bash
python -m autopublish check          # is everything set up? (changes nothing)
python -m autopublish scan           # what would happen next (changes nothing)
python -m autopublish publish        # publish tagged drafts now, whatever the mode (--now skips the 10 minutes, --dry-run changes nothing)
python -m autopublish poll           # exactly what the scheduled job runs
python -m autopublish rebuild        # redo every page and upload it
python -m autopublish withdraw 2026-03-04-some-post   # take a post down (--all for everything, --dry-run to preview)
```

Tests: `python -m unittest discover tests`.

---

## For AI coding assistants

`AGENTS.md` describes how the code fits together and what's easy to break. Claude Code, Codex and similar tools read it automatically.

## License

MIT. See `LICENSE`.
