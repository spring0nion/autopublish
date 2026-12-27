"""autopublish: publishes your drafts, so you don't have to decide every time.

    python -m autopublish init           a few questions, then writes config.yaml
    python -m autopublish preview        see the site on your computer first [DRAFT ...]
    python -m autopublish check          is everything set up? (changes nothing)
    python -m autopublish scan           what would happen next (changes nothing)
    python -m autopublish poll           what the scheduled job runs
    python -m autopublish publish        publish tagged drafts now [--now] [--dry-run]
    python -m autopublish rebuild        rebuild and upload every page
    python -m autopublish withdraw SLUG  take a post down again (or --all) [--dry-run]
"""
import argparse
import contextlib
import fcntl
import logging
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path

from autopublish import (builder, config, editor, notifier, onboarding, preview, publisher, scanner,
                         schedule, state, veto)

log = logging.getLogger("autopublish")

LOCK_PATH = config.ROOT / ".lock"


@contextlib.contextmanager
def _only_one():
    """One changing command at a time. Without this, a `publish` by hand during
    a scheduled run could send the same draft out twice. Yields False if
    another one is going. The system drops the lock even after a crash."""
    with open(LOCK_PATH, "w") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True


def _drafts_readable(cfg):
    """False when this process can't read the drafts folder. On macOS that's
    usually privacy protection, and it looks exactly like an empty folder."""
    try:
        with os.scandir(cfg["drafts_path"]) as entries:
            next(entries, None)
        return True
    except InterruptedError:   # iCloud sync; the folder is there (see fsutil)
        return True
    except OSError:
        return False


def _n(count, word):
    return f"{count} {word}{'' if count == 1 else 's'}"


def _need_drafts(cfg):
    if not _drafts_readable(cfg):
        sys.exit(f"Can't read {cfg['drafts_path']} from here. If it exists, this is probably macOS "
                 "privacy protection: run this in Terminal, or give your terminal app access under "
                 "System Settings > Privacy & Security.")


def _publish_one(cfg, current_state, pick, dry_run=False):
    edited = editor.edit(pick, cfg, dry_run=dry_run)
    if edited.get("claude_error"):
        notifier.notify_pipeline_error(
            cfg, "copy-edit", edited["claude_error"],
            hint=f'"{edited["title"]}" went out as you wrote it, without the copy-edit.',
            fatal=False)
    for change in edited["changes"]:
        log.info("  '%s' → '%s' (%s)", change.get("original"), change.get("fixed"), change.get("reason"))
    if dry_run:
        log.info("Dry run: would publish %r as posts/%s.html", edited["title"], edited["date_slug"])
        return
    publisher.deliver(cfg, current_state, pick["filename"], pick["modified"], edited)


def publish_tagged(cfg, current_state, dry_run=False, now=False, limit=None):
    """Publish settled #publish drafts, #priority first, then oldest first.
    One failure doesn't stop the others, and doesn't count towards limit.
    Returns (how many went out, how many failed)."""
    candidates = scanner.scan_drafts(cfg, current_state, pool="tagged")
    if not now:
        settle = float(cfg["settle_minutes"])
        for c in candidates:
            if not scanner.is_settled(c, settle):
                log.info("Saved less than %g minutes ago, waiting: %s", settle, c["filename"])
        candidates = [c for c in candidates if scanner.is_settled(c, settle)]

    done = failed = 0
    for pick in candidates:
        if limit is not None and done >= limit:
            break
        log.info("Publishing %s (%d words)", pick["filename"], pick["word_count"])
        try:
            _publish_one(cfg, current_state, pick, dry_run=dry_run)
            done += 1
        except Exception as e:
            failed += 1
            log.exception("Publishing %s failed", pick["filename"])
            if not dry_run:
                notifier.notify_error_throttled(
                    cfg, current_state, f"publish:{pick['filename']}", "publishing", str(e),
                    hint=f'"{pick["filename"]}" is still waiting; the next run tries again.')
    return done, failed


def run_mode(cfg, current_state):
    """The publishing half of a poll, by mode."""
    mode = cfg["mode"]
    if mode == "tag":
        # Forget the last publish day, so switching to schedule or veto mode
        # later starts fresh instead of firing for a day long gone.
        if current_state.get("last_slot"):
            current_state["last_slot"] = None
            state.save(current_state)
        publish_tagged(cfg, current_state)
        return

    if mode == "veto":
        try:
            veto.process_queue(cfg, current_state)
        except Exception as e:
            log.exception("The queued draft couldn't be handled")
            notifier.notify_error_throttled(
                cfg, current_state, "veto-queue", "publishing", str(e),
                hint=f'"{current_state["queue"]["title"]}" is still waiting; the next run tries again.'
                     if current_state.get("queue") else None)

    slot = schedule.due(cfg, current_state)
    state.save(current_state)   # due() notes the first slot it sees
    if slot is None:
        return
    if mode == "schedule":
        done, failed = publish_tagged(cfg, current_state, limit=int(cfg["schedule"]["per_day"]))
        if failed and not done:
            return   # the network may be down; try this publish day again next run
        if done == 0:
            log.info("Publish day, but no tagged drafts are ready.")
    elif current_state.get("queue"):
        log.info("Publish day, but %r is still waiting out its veto window.", current_state["queue"]["title"])
    else:
        if config.email_on(cfg):
            err = notifier.smtp_login_error(cfg)
            if err:   # no email, no chance to say no. Try this publish day again next run.
                notifier.notify_error_throttled(
                    cfg, current_state, "veto-email", "sending of the veto email", err,
                    hint="No draft was picked. The next run tries again.")
                return
        veto.queue_next(cfg, current_state)
    schedule.mark_done(current_state, slot)
    state.save(current_state)


def _sync_style(cfg, current_state):
    try:
        publisher.publish_style_if_changed(cfg, current_state)
    except Exception as e:
        log.exception("Syncing the stylesheet failed")
        notifier.notify_error_throttled(cfg, current_state, "sync:style", "syncing the stylesheet", str(e),
                                        hint="The next run tries again.")


def cmd_poll(args):
    """The scheduled job: publish (by mode), then sync edits and pages."""
    cfg = config.load()
    current_state = state.load()
    if not _drafts_readable(cfg):
        log.error("Can't read %s (macOS privacy protection?). Nothing checked.", cfg["drafts_path"])
        return

    _sync_style(cfg, current_state)   # first, so the first post doesn't go out unstyled

    if cfg["paused"]:
        log.info("paused: true in config.yaml, so nothing new goes out. Edits still sync.")
        # Publish days missed while paused are skipped, not made up on unpausing.
        if current_state.get("last_slot"):
            current_state["last_slot"] = None
            state.save(current_state)
    else:
        try:
            run_mode(cfg, current_state)
        except Exception as e:
            log.exception("Publishing failed")
            notifier.notify_error_throttled(cfg, current_state, "run", "publishing", str(e),
                                            hint="The next run tries again.")
        current_state = state.load()

    for name, step in [("edits", publisher.republish_if_changed),
                       ("about and imprint pages", publisher.publish_pages_if_changed),
                       ("withdrawn pages", publisher.publish_withdrawn_if_changed)]:
        try:
            step(cfg, current_state)
        except Exception as e:
            log.exception("Syncing the %s failed", name)
            notifier.notify_error_throttled(cfg, current_state, f"sync:{name}", f"syncing the {name}", str(e),
                                   hint="The next run tries again.")


def cmd_publish(args):
    cfg = config.load()
    _need_drafts(cfg)
    current_state = state.load()
    if not args.dry_run:
        _sync_style(cfg, current_state)
    done, failed = publish_tagged(cfg, current_state, dry_run=args.dry_run, now=args.now)
    if failed:
        sys.exit(f"{_n(failed, 'draft')} couldn't be published; the reason is above.")
    if done == 0:
        print("Nothing to publish: no unpublished drafts tagged #publish"
              + ("" if args.now else f" that have been left alone for {cfg['settle_minutes']} minutes")
              + ".")


def cmd_rebuild(args):
    cfg = config.load()
    _need_drafts(cfg)
    current_state = state.load()
    _sync_style(cfg, current_state)
    publisher.full_rebuild(cfg, current_state)


def cmd_init(args):
    onboarding.run()


def cmd_preview(args):
    logging.getLogger().setLevel(logging.WARNING)
    if args.example:
        cfg, current_state = preview.example_cfg(), {"published": []}
    else:
        cfg, current_state = config.load(), state.load()
        _need_drafts(cfg)
    preview.run(cfg, current_state, args.drafts, port=args.port, open_browser=not args.no_open)


def cmd_scan(args):
    """What the next runs would do. Changes nothing."""
    cfg = config.load()
    current_state = state.load()
    _need_drafts(cfg)
    mode = cfg["mode"]
    settle = float(cfg["settle_minutes"])

    print(f"\nMode: {mode}", end="")
    if mode in ("schedule", "veto"):
        print(f", publish days: {schedule.describe(cfg)}. "
              f"Next: {schedule.next_slot(cfg):%A %d %B, %H:%M}.", end="")
    print()
    if cfg["paused"]:
        print("Paused (paused: true in config.yaml): nothing new goes out.")

    if mode == "veto":
        q = current_state.get("queue")
        if q:
            print(f'\nWaiting out its veto window: "{q["title"]}", goes out at '
                  f'{datetime.fromisoformat(q["deadline"]):%A %H:%M} unless you reply.')
        pool = cfg["veto"]["from"]
        candidates = scanner.scan_drafts(cfg, current_state, pool=pool)
        what = "tagged #publish" if pool == "tagged" else f"with at least {cfg['veto']['min_words']} words"
        print(f"\n{_n(len(candidates), 'draft')} {what} to pick from, readiest-looking first "
              f"(Claude makes the actual pick):\n" if cfg["claude"] and candidates else
              f"\n{_n(len(candidates), 'draft')} {what} to pick from, readiest first:\n")
        candidates.sort(key=scanner.readiness_score, reverse=True)
    else:
        candidates = scanner.scan_drafts(cfg, current_state, pool="tagged")
        if mode == "tag":
            print(f"\n{_n(len(candidates), 'draft')} tagged #publish. The next run publishes all of them "
                  f"that haven't been saved for {settle:g} minutes:\n")
        else:
            print(f"\n{_n(len(candidates), 'draft')} tagged #publish, in the order they'll go out, "
                  f"{cfg['schedule']['per_day']} per publish day:\n")

    for i, c in enumerate(candidates, 1):
        flags = []
        if c["priority"]:
            flags.append("#priority")
        if c.get("veto_count"):
            flags.append(f"vetoed {c['veto_count']}x")
        if not scanner.is_settled(c, settle):
            flags.append(f"saved under {settle:g} min ago, waits")
        print(f"  {i}. {c['filename']}  ({c['word_count']} words{', ' + ', '.join(flags) if flags else ''})")
    print()


def cmd_check(args):
    """Is everything set up? Changes nothing (unless --send-test-email)."""
    ok = True

    def line(good, text, fix=""):
        nonlocal ok
        ok = ok and good is not False
        mark = {True: "ok  ", False: "FIX ", None: "--  "}[good]
        print(f"  {mark} {text}" + (f"\n         {fix}" if fix else ""))

    print()
    try:
        cfg = config.load()
    except config.ConfigError as e:
        print(f"  FIX  {e}")
        sys.exit(1)
    line(True, f"config.yaml read (mode: {cfg['mode']})")

    if _drafts_readable(cfg):
        n = len(list(Path(cfg["drafts_path"]).rglob("*.txt")))
        line(True if n else None, f"drafts folder readable, {_n(n, '.txt file')} in it",
             "" if n else "If there should be some: it's the wrong folder, they aren't .txt files, or macOS "
                          "is hiding them (System Settings > Privacy & Security > Full Disk Access).")
    else:
        line(False, f"can't read the drafts folder {cfg['drafts_path']}",
             "Check the path. On macOS, run this in Terminal or give your terminal app access "
             "under System Settings > Privacy & Security.")

    site = Path(cfg["site_path"])
    line(site.is_dir(), f"site folder {site}", "" if site.is_dir() else "Create it (it can start empty).")
    if site.is_dir():
        css = site / "style.css"
        if css.exists():
            line(True, "style.css in the site folder")
        elif state.load()["published"]:
            line(None, "no style.css in the site folder: pages will look unstyled there",
                 f"cp \"{publisher.DEFAULT_STYLE}\" \"{css}\"")
        else:
            line(None, "no style.css in the site folder yet: the first run puts the default one there")
    url = cfg["site_url"]
    if not url.startswith(("https://", "http://")):
        line(False, f"site_url {url or '(missing)'}", "It has to be the full address, starting with https://.")
    elif url == "https://example.com":
        line(False, f"site_url is still {url}", "Set it to your site's address; links and the feed use it.")
    else:
        line(True, f"site_url {url}")

    if config.upload_on(cfg):
        try:
            publisher.check_remote_root(cfg)
            line(True, f"logged in to {cfg['sftp']['host']}")
        except Exception as e:
            line(False, f"{cfg['sftp']['host']}: {e}")
    if cfg["deploy_command"]:
        line(None, f"deploy_command (not run by this check): {cfg['deploy_command']}")
    if not config.goes_online(cfg):
        line(None, "no sftp.host or deploy_command: pages are built in the site folder, not put online")

    if config.email_on(cfg):
        err = notifier.smtp_login_error(cfg)
        line(err is None, f"can send email, notifications go to {cfg['email']['to']}" if err is None
             else f"can't send email: {err}",
             "" if err is None else "Check email.smtp_host, smtp_port and the password (Gmail: an app password).")
        if cfg["mode"] == "veto":
            err = veto.inbox_login_error(cfg)
            line(err is None, "can read the inbox for veto replies" if err is None
                 else f"can't read the inbox for veto replies: {err}",
                 "" if err is None else "Check email.imap_host and the password (Gmail: IMAP must be on).")
        if args.send_test_email:
            sent = notifier._send_email(cfg, cfg["email"]["to"], "autopublish test",
                                        "If you're reading this, email works.\n" + notifier.SIGNATURE)
            line(bool(sent), "test email sent" if sent else "test email failed (see the error above)")
    else:
        line(False if cfg["mode"] == "veto" else None,
             "email not set up" + (": veto mode needs it" if cfg["mode"] == "veto" else
                                   ", so you'll only get macOS notifications"))

    if cfg["claude"]:
        found = shutil.which("claude")
        line(bool(found), f"claude CLI {'found at ' + found if found else 'not found'}",
             "" if found else "Install Claude Code, or set claude: false.")
        if not (cfg.get("claude_oauth_token") or os.environ.get("CLAUDE_CODE_OAUTH_TOKEN")):
            line(None, "no claude_oauth_token: the scheduled job uses the CLI's own login, which expires",
                 "Run `claude setup-token`, then `bash set_claude_token.sh`.")
    else:
        line(None, "claude: false, so posts go out exactly as written")

    if cfg["mode"] in ("schedule", "veto"):
        try:
            line(True, f"publish days: {schedule.describe(cfg)}")
        except ValueError as e:
            line(False, str(e))
    print("\nAll set.\n" if ok else "\nFix the lines marked FIX, then run this again.\n")
    if not ok:
        sys.exit(1)


def cmd_withdraw(args):
    """Take posts off the site. Their URLs show the withdrawn page instead."""
    cfg = config.load()
    current_state = state.load()
    if not args.all and not args.slugs:
        sys.exit("Say which posts: one or more slugs (see state.json, or the post's URL), or --all.")
    _need_drafts(cfg)

    live = state.live_posts(current_state)
    if args.all:
        targets = live
    else:
        by_slug = {p["slug"]: p for p in live}
        missing = [s for s in args.slugs if s.removesuffix(".html") not in by_slug]
        if missing:
            sys.exit(f"Not on the site: {', '.join(missing)}")
        targets = [by_slug[s.removesuffix(".html")] for s in args.slugs]

    src = publisher._find(cfg, cfg.get("withdrawn_file"))
    if not targets:
        print("No posts are on the site, nothing to withdraw.")
        if args.all and not args.dry_run:
            _remove_stale_server_files(cfg, current_state)
        return

    text = (f"the text of {src}" if src else
            f'"{publisher.DEFAULT_WITHDRAWN_TEXT}" (write {cfg.get("withdrawn_file")} in your drafts '
            "folder to say something else)")
    print(f"\nTaking down {_n(len(targets), 'post')}. Each URL will show its title, date and {text}.\n")
    for p in sorted(targets, key=lambda p: p["slug"]):
        print(f"  {p['slug']}")
    print("\nThe .txt files aren't touched, and these won't be published again.")

    if args.dry_run:
        out = config.ROOT / "backups" / "withdrawn-preview.html"
        out.parent.mkdir(exist_ok=True)
        ctx = builder.Site(cfg, {})
        t = targets[0]
        html = builder.render_withdrawn(ctx, t["title"], t["slug"], t["slug"][:10],
                                        publisher.withdrawn_body_html(src))
        css = Path(cfg["site_path"]) / "style.css"
        out.write_text(html.replace(f'href="{ctx.base}/style.css"', f'href="{css}"'), encoding="utf-8")
        print(f"\nDry run, nothing changed. Preview of one page: {out}")
        return

    if input("\nGo ahead? [y/N] ").strip().lower() != "y":
        print("Nothing changed.")
        return
    paths = publisher.withdraw(cfg, current_state, {p["slug"] for p in targets}, src,
                               datetime.now().strftime("%Y-%m-%d"))
    print(f"\nDone. {len(paths)} files {'put online' if config.goes_online(cfg) else 'rebuilt'}.")
    if args.all:
        _remove_stale_server_files(cfg, current_state)


def _remove_stale_server_files(cfg, current_state):
    """Uploads never delete. After withdrawing everything, offer to delete
    pages on the server that nothing builds any more (month pages with no
    posts, post pages under old slugs)."""
    if not config.upload_on(cfg):
        return
    built_posts = {f"posts/{p['slug']}.html" for p in current_state["published"]}
    live_months = {f"archive/{y}-{m}.html" for (y, m) in builder.month_pages(
        sorted(state.live_posts(current_state), key=lambda p: p["slug"][:10], reverse=True))}
    stale = [r for r in publisher.remote_list(cfg, ["posts", "archive"])
             if (r.startswith("posts/") and r.endswith(".html") and r not in built_posts)
             or (r.startswith("archive/") and r.endswith(".html")
                 and r != "archive/index.html" and r not in live_months)]
    if not stale:
        return
    print("\nThese are on the server, and nothing builds them any more:\n")
    for r in stale:
        print(f"  {r}")
    if input("\nDelete them from the server? [y/N] ").strip().lower() == "y":
        publisher.remote_remove(cfg, stale)
        for r in stale:
            (Path(cfg["site_path"]) / r).unlink(missing_ok=True)
        print("Deleted.")
    else:
        print("Left them.")


def main():
    parser = argparse.ArgumentParser(prog="autopublish",
                                     description="Publishes your drafts, so you don't have to decide every time.")
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("init", help="Start here: a few questions, then writes config.yaml")
    p_prev = sub.add_parser("preview", help="See the site on your computer, with your tagged drafts in it. "
                                            "Publishes nothing")
    p_prev.add_argument("drafts", nargs="*", metavar="DRAFT", help="also show these untagged drafts, e.g. idea.txt")
    p_prev.add_argument("--example", action="store_true", help="use the example drafts; needs no config.yaml")
    p_prev.add_argument("--port", type=int, default=8000)
    p_prev.add_argument("--no-open", action="store_true", help="don't open the browser")
    p_check = sub.add_parser("check", help="Is everything set up? Changes nothing")
    p_check.add_argument("--send-test-email", action="store_true")
    sub.add_parser("scan", help="What would happen next. Changes nothing")
    sub.add_parser("poll", help="What the scheduled job runs")
    p_pub = sub.add_parser("publish", help="Publish drafts tagged #publish now, whatever the mode")
    p_pub.add_argument("--dry-run", action="store_true", help="No copy-edit, nothing written or sent")
    p_pub.add_argument("--now", action="store_true", help="Don't wait settle_minutes after the last save")
    sub.add_parser("rebuild", help="Rebuild every page and upload it")
    p_wd = sub.add_parser("withdraw", help="Take posts off the site again")
    p_wd.add_argument("slugs", nargs="*", help="e.g. 2026-03-04-hello-world")
    p_wd.add_argument("--all", action="store_true", help="Every post on the site")
    p_wd.add_argument("--dry-run", action="store_true", help="Show what would happen, change nothing")

    args = parser.parse_args()
    if not args.command:
        parser.print_help()
        sys.exit(1)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%Y-%m-%d %H:%M")
    try:
        changing = {"poll": cmd_poll, "publish": cmd_publish, "rebuild": cmd_rebuild,
                    "withdraw": cmd_withdraw}
        if args.command not in changing or getattr(args, "dry_run", False):
            {"init": cmd_init, "preview": cmd_preview, "check": cmd_check, "scan": cmd_scan,
             **changing}[args.command](args)
            return
        with _only_one() as free:
            if free:
                changing[args.command](args)
            elif args.command == "poll":
                log.info("Another autopublish command is running, skipping this run.")
            else:
                sys.exit("autopublish is already running (probably the scheduled job). Try again in a minute.")
    except KeyboardInterrupt:
        sys.exit("\nStopped.")
    except config.ConfigError as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main()
