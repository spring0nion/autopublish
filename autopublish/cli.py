"""autopublish: publishes your drafts, so you don't have to decide every time.

    python -m autopublish check          is everything set up? (changes nothing)
    python -m autopublish scan           what would happen next (changes nothing)
    python -m autopublish poll           what the scheduled job runs
    python -m autopublish publish        publish tagged drafts now [--now] [--dry-run]
    python -m autopublish rebuild        rebuild and upload every page
    python -m autopublish withdraw SLUG  take a post down again (or --all) [--dry-run]
"""
import argparse
import logging
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path

from autopublish import (builder, config, editor, notifier, publisher, scanner, schedule,
                         state, veto)

log = logging.getLogger("autopublish")

def _drafts_readable(cfg):
    """False when this process can't read the drafts folder. On macOS that's
    usually privacy protection, and it looks exactly like an empty folder."""
    p = cfg["drafts_path"]
    return os.path.isdir(p) and os.access(p, os.R_OK)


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
    One failure doesn't stop the others. Returns how many went out."""
    candidates = scanner.scan_drafts(cfg, current_state, pool="tagged")
    if not now:
        settle = float(cfg["settle_minutes"])
        for c in candidates:
            if not scanner.is_settled(c, settle):
                log.info("Saved less than %g minutes ago, waiting: %s", settle, c["filename"])
        candidates = [c for c in candidates if scanner.is_settled(c, settle)]
    if limit is not None:
        candidates = candidates[:limit]

    done = 0
    for pick in candidates:
        log.info("Publishing %s (%d words)", pick["filename"], pick["word_count"])
        try:
            _publish_one(cfg, current_state, pick, dry_run=dry_run)
            done += 1
        except Exception as e:
            log.exception("Publishing %s failed", pick["filename"])
            if not dry_run:
                notifier.notify_error_throttled(
                    cfg, current_state, f"publish:{pick['filename']}", "publishing", str(e),
                    hint=f'"{pick["filename"]}" is still waiting; the next run tries again.')
    return done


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
        veto.process_queue(cfg, current_state)

    slot = schedule.due(cfg, current_state)
    state.save(current_state)   # due() notes the first slot it sees
    if slot is None:
        return
    if mode == "schedule":
        n = publish_tagged(cfg, current_state, limit=int(cfg["schedule"]["per_day"]))
        if n == 0:
            log.info("Publish day, but no tagged drafts are ready.")
    elif current_state.get("queue"):
        log.info("Publish day, but %r is still waiting out its veto window.", current_state["queue"]["title"])
    else:
        veto.queue_next(cfg, current_state)
    schedule.mark_done(current_state, slot)
    state.save(current_state)


def cmd_poll(args):
    """The scheduled job: publish (by mode), then sync edits and pages."""
    cfg = config.load()
    current_state = state.load()
    if not _drafts_readable(cfg):
        log.error("Can't read %s (macOS privacy protection?). Nothing checked.", cfg["drafts_path"])
        return

    if cfg["paused"]:
        log.info("paused: true in config.yaml, so nothing new goes out. Edits still sync.")
        # Publish days missed while paused are skipped, not made up on unpausing.
        if current_state.get("last_slot"):
            current_state["last_slot"] = None
            state.save(current_state)
    else:
        run_mode(cfg, current_state)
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
    n = publish_tagged(cfg, state.load(), dry_run=args.dry_run, now=args.now)
    if n == 0:
        print("Nothing to publish: no unpublished drafts tagged #publish"
              + ("" if args.now else f" that have been left alone for {cfg['settle_minutes']} minutes")
              + ".")


def cmd_rebuild(args):
    cfg = config.load()
    _need_drafts(cfg)
    publisher.full_rebuild(cfg, state.load())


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
        line(True, f"drafts folder readable, {_n(n, '.txt file')} in it")
    else:
        line(False, f"can't read the drafts folder {cfg['drafts_path']}",
             "Check the path. On macOS, run this in Terminal or give your terminal app access "
             "under System Settings > Privacy & Security.")

    site = Path(cfg["site_path"])
    line(site.is_dir(), f"site folder {site}", "" if site.is_dir() else "Create it (it can start empty).")
    if site.is_dir():
        css = site / "style.css"
        line(True if css.exists() else None, "style.css in the site folder" if css.exists()
             else "no style.css in the site folder: pages will look unstyled",
             "" if css.exists() else f"ln -s \"{config.ROOT / 'assets' / 'style.css'}\" \"{css}\"")
    line(True if cfg["site_url"] else False, f"site_url {cfg['site_url'] or '(missing)'}")

    if config.upload_on(cfg):
        try:
            publisher.remote_list(cfg, [""])
            line(True, f"logged in to {cfg['sftp']['host']}")
        except Exception as e:
            line(False, f"couldn't log in to {cfg['sftp']['host']}: {e}")
    else:
        line(None, "no sftp.host: pages are built in the site folder, not uploaded")

    if config.email_on(cfg):
        line(True, f"email set up, notifications go to {cfg['email']['to']}")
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
        out.write_text(html.replace('href="/style.css"', f'href="{css}"'), encoding="utf-8")
        print(f"\nDry run, nothing changed. Preview of one page: {out}")
        return

    if input("\nGo ahead? [y/N] ").strip().lower() != "y":
        print("Nothing changed.")
        return
    paths = publisher.withdraw(cfg, current_state, {p["slug"] for p in targets}, src,
                               datetime.now().strftime("%Y-%m-%d"))
    print(f"\nDone. {len(paths)} files {'uploaded' if config.upload_on(cfg) else 'rebuilt'}.")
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
        {"check": cmd_check, "scan": cmd_scan, "poll": cmd_poll, "publish": cmd_publish,
         "rebuild": cmd_rebuild, "withdraw": cmd_withdraw}[args.command](args)
    except config.ConfigError as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main()
