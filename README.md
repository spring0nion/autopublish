# autopublish

A small tool that publishes your writing for you, so you don't have to decide "is it ready?" again every single time.

You write in plain `.txt` files. autopublish turns them into a simple website and puts it online. How a draft gets from your folder onto the site is up to you: you tag it when it's ready, or it waits for a publish day, or the tool picks a draft itself and gives you a few hours to say no.

It was made for one blog, [fromtheabysmal.net](https://fromtheabysmal.net), by someone who found publishing harder than writing. It's here in case it helps you too. Clone it and change whatever you like. There's no support and no roadmap, but issues and forks are welcome.

![The default look: a list of posts on the left, the newest one on the right](docs/screenshot.png)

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

If you use [Claude Code](https://claude.com/claude-code), autopublish can ask Claude to fix typos and broken punctuation before a post goes out. That's all it does: no rewriting, no smoothing, no "improvements". If the text comes back noticeably longer or shorter, it's thrown away and your own version goes out. Your email lists every fix it made. The prompt is in `autopublish/prompts.py`; read it, and change it if it doesn't fit how you write. In veto mode, Claude also picks the draft.

This is off unless you turn it on, because it sends drafts to Anthropic. With `claude: false`, posts go out exactly as you wrote them, and veto mode picks by a simple score: drafts tagged `#priority` first, then longer drafts you worked on recently that look like they have an ending.

---

## What you need

- **A Mac.** The scheduling uses macOS's launchd. On Linux, `bash install_job.sh` prints a cron line that does the same; nobody has used it that way for long yet. Windows isn't supported.
- **Python 3.9 or newer.** `python3 --version` tells you.
- **Somewhere to write `.txt` files.** Any editor that saves plain text to a folder works. [iA Writer](https://ia.net/writer) is what this was built with. (TextEdit saves `.rtf` until you choose Format > Make Plain Text.)
- **Somewhere to put a website.** Either hosting with SFTP (most shared hosting has it), or one that publishes from a git repository, like GitHub Pages, which is free. You can leave this for later: without it, the site is only built in a folder on your computer.
- **Optional:** an email account for notifications (required for veto mode), and Claude Code for the copy-edit.

---

## Setting it up

First, get it and look at an example site. This needs no settings and puts nothing online:

```bash
git clone https://github.com/spring0nion/autopublish.git
cd autopublish
bash setup.sh
source venv/bin/activate
python -m autopublish preview --example
```

Then make it yours. Every step can be undone.

1. **Answer six questions.** `python -m autopublish init` asks where your drafts are and what the blog is called, and writes `config.yaml`. Every other setting is in that file too, with an explanation.
2. **Look at it.** `python -m autopublish preview` opens your site in the browser, with the drafts you've tagged `#publish` in it. Only you can see it. To see how an untagged draft would look, name it: `python -m autopublish preview "some draft.txt"`.
3. **Connect your host.** See below.
4. **Check it.** `python -m autopublish check` changes nothing; it lists what works and what doesn't yet. With email set up, `check --send-test-email` sends you one.
5. **See what would happen.** `python -m autopublish scan` lists the drafts that would go out next, and in what order. It publishes nothing.
6. **Start the job.** `bash install_job.sh` runs autopublish every 30 minutes while you're logged in. To stop it, run `bash install_job.sh --remove`.

If you use Claude: set `claude: true`, run `claude setup-token`, then `bash set_claude_token.sh`. The script stores the token and tests it. The token lasts a year.

### Connecting your host

**With SFTP:** fill in the `sftp:` block in `config.yaml` with the details your host gives you. `remote_root` is the folder on the server that holds the website.

**With GitHub Pages** (Netlify and Cloudflare Pages work much the same way):

1. Create an empty repository on GitHub, for example `my-blog`. It has to be public on a free account.
2. Clone it to the folder you gave as `site_path`: `git clone git@github.com:you/my-blog.git ~/Sites/my-blog`. (The folder has to be empty or not exist yet.)
3. In `config.yaml`, set `site_url: https://you.github.io/my-blog` and `deploy_command` to the line given in the file's comments.
4. After the first post is out, choose the branch under the repository's Settings > Pages. From then on it updates by itself.

`git push` has to work without asking for a password, because the job can't answer.

One thing to know first: git keeps history. If you take a post down, it's gone from the site, but anyone who looks can still find it in a public repository's older versions. If that matters to you, use SFTP or a host that works with private repositories.

### macOS privacy

Some apps' folders (iA Writer's included) are protected by macOS. A terminal without access doesn't get an error: it sees an empty folder, so "0 drafts" may just mean "not allowed to look". `check` points it out. The installed job usually has access. For your terminal, go to System Settings > Privacy & Security > Full Disk Access.

---

## Writing

A draft is any `.txt` file in your drafts folder, including subfolders. The first line, if it starts with `#`, is the title. Otherwise the filename is.

| Tag | What it does |
|-----|-----|
| `#publish` | Ready (in `tag` and `schedule` mode, and `veto` with `from: tagged`). |
| `#nopublish` | Never publish this. Wins over everything. |
| `#priority` | Goes first. |
| `#date 2026-03-04` | Shows this date for the post instead of the file's. |

Tags can go anywhere in the file, and they're removed from the published page. A draft with nothing in it but a title and tags waits until there's more.

Formatting is a small piece of Markdown: `**bold**`, `*italic*`, `[a link](https://…)`, `## subheadings`, `- lists` (after an empty line; indent with tabs), `> quotes`, `---` for a divider, and footnotes written inline like `[^the footnote text]`. Images and numbered lists aren't supported. `examples/drafts` shows most of it in use.

Two more files are optional, both written like posts: `about.txt` becomes an About page, and `imprint.txt` an Imprint page, if your country requires one. If a file isn't there, neither is its page or link.

---

## Making it look like yours

- **Name, links, footer:** the `site:` block in `config.yaml`.
- **Everything visual:** `style.css` in your site folder. It starts as a copy of `assets/style.css`, and when you change it, the next run uploads it. By default every piece of text is the same size in the system font, black on white, with the list of posts on the left and the text on the right.
- **The HTML itself:** `autopublish/builder.py`.

After changing `config.yaml`'s site settings or `builder.py`, run `python -m autopublish rebuild` to redo every page.

---

## When something goes wrong

When a run fails, you get an email if email is set up, plus a macOS notification. A failure that keeps repeating is emailed at most once a day. The details are in `logs/autopublish.log`.

Some things that have actually happened:

- **The Claude login expired.** Posts still go out, just without the copy-edit, and you get an email about it. To fix it, run `claude setup-token`, then `bash set_claude_token.sh`.
- **An iCloud-synced folder** sometimes interrupts the scan. It retries automatically.
- **"…identifies itself differently than before."** autopublish remembers your SFTP server the first time it connects, and sends nothing (your password included) if a different one answers. If your host moved to a new server, delete the `known_hosts` file in this folder.
- **The computer was asleep** at publish time, or offline. The first run that works catches up, but only once: if it was off for a week, you won't get a week's posts at once.

`state.json` is the record of what has been published. Don't delete entries from it: that's how the tool knows a draft is already out, so a deleted entry gets published again.

---

## Commands

Run these from the `autopublish` folder after `source venv/bin/activate`.

```bash
python -m autopublish init           # a few questions, then writes config.yaml
python -m autopublish preview        # see the site on your computer (add a draft's name to include it, --example for the example site)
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
