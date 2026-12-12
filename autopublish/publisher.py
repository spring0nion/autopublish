"""Building pages into site_path and uploading them.

Uploading is optional: without `sftp.host` in config.yaml everything is built
in site_path and nothing leaves your computer, which suits hosts that deploy
from a folder (or a first try-out).
"""
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Optional

from autopublish import builder, config, fsutil, notifier, scanner, tags
from autopublish import state as state_module
from autopublish.converter import text_to_html

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Finding source files
# ---------------------------------------------------------------------------

def find_source(drafts_path: Path, source_name: str, exclude_dirs=None) -> Optional[Path]:
    """A source .txt anywhere under drafts_path, by bare filename.

    state.json stores only the filename, so you can move published files into
    subfolders to tidy up. (Renaming one breaks the link: update its "source"
    in state.json if you do.)

    Skips files tagged #nopublish, so a backup copy with the same name is never
    used, and anything under exclude_dirs.
    """
    def _ok(p: Path) -> bool:
        if not p.is_file() or scanner.is_excluded(p, drafts_path, exclude_dirs or []):
            return False
        try:
            return not tags.has_nopublish_tag(p.read_text(encoding="utf-8"))
        except Exception:
            return False

    direct = drafts_path / source_name
    if direct.exists() and _ok(direct):
        return direct
    for candidate in fsutil.safe_rglob(drafts_path, source_name):
        if _ok(candidate):
            return candidate
    return None


def _find(cfg, name):
    """find_source for a config filename; None if unset, missing or unreadable."""
    if not name:
        return None
    try:
        return find_source(Path(cfg["drafts_path"]), name, cfg["exclude_dirs"])
    except InterruptedError:
        log.warning("Couldn't scan the drafts folder for %s (interrupted); trying next run", name)
        return None


# ---------------------------------------------------------------------------
# Uploading
# ---------------------------------------------------------------------------

def _sftp_connect(cfg):
    import paramiko
    s = cfg["sftp"]
    transport = paramiko.Transport((s["host"], int(s.get("port", 22))))
    pkey = None
    if s.get("key_file"):
        pkey = paramiko.PKey.from_path(str(Path(s["key_file"]).expanduser())) \
            if hasattr(paramiko.PKey, "from_path") \
            else paramiko.RSAKey.from_private_key_file(str(Path(s["key_file"]).expanduser()))
    transport.connect(username=s["username"], password=s.get("password") or None, pkey=pkey)
    return transport, paramiko.SFTPClient.from_transport(transport)


def _remote(cfg, rel):
    return f"{cfg['sftp'].get('remote_root', '/')}/{rel}".replace("//", "/")


def upload(cfg, relative_paths):
    """Upload files (relative to site_path). Does nothing without sftp.host."""
    if not relative_paths:
        return
    if not config.upload_on(cfg):
        log.info("Built %d files in %s (no upload set up)", len(relative_paths), cfg["site_path"])
        return
    site_path = Path(cfg["site_path"])
    transport, sftp = _sftp_connect(cfg)
    try:
        ensured = set()
        for rel in relative_paths:
            parent = str(Path(rel).parent)
            if parent in (".", "", "/") or parent in ensured:
                continue
            try:
                sftp.stat(_remote(cfg, parent))
            except FileNotFoundError:
                sftp.mkdir(_remote(cfg, parent))
            ensured.add(parent)
        for rel in relative_paths:
            sftp.put(str(site_path / rel), _remote(cfg, rel))
            log.info("Uploaded %s", rel)
        sftp.close()
    finally:
        transport.close()


def remote_list(cfg, remote_dirs):
    """Files in remote_dirs (relative to remote_root, not recursive). Read-only."""
    if not config.upload_on(cfg):
        return []
    transport, sftp = _sftp_connect(cfg)
    found = []
    try:
        for d in remote_dirs:
            try:
                names = sftp.listdir(_remote(cfg, d))
            except FileNotFoundError:
                continue
            found += [f"{d}/{n}" if d else n for n in sorted(names)]
        sftp.close()
    finally:
        transport.close()
    return found


def remote_remove(cfg, relative_paths):
    transport, sftp = _sftp_connect(cfg)
    try:
        for rel in relative_paths:
            sftp.remove(_remote(cfg, rel))
            log.info("Removed %s from the server", rel)
        sftp.close()
    finally:
        transport.close()


# ---------------------------------------------------------------------------
# Writing pages
# ---------------------------------------------------------------------------

def _site(cfg):
    p = Path(cfg["site_path"])
    (p / "posts").mkdir(parents=True, exist_ok=True)
    (p / "archive").mkdir(parents=True, exist_ok=True)
    return p


def _newest_first(posts):
    return sorted(posts, key=lambda p: p["slug"][:10], reverse=True)


def _pages_present(cfg):
    """Which optional pages exist, so the masthead/footer only link to real ones."""
    return {key: bool(_find(cfg, cfg.get(f"{key}_file"))) for key in ("about", "imprint")}


def _ctx(cfg):
    return builder.Site(cfg, _pages_present(cfg))


def write_lists(cfg, current_state):
    """index.html, rss.xml, every month page and the archive. Returns paths."""
    site = _site(cfg)
    ctx = _ctx(cfg)
    posts = _newest_first(state_module.live_posts(current_state))
    (site / "index.html").write_text(builder.render_index(ctx, posts, site), encoding="utf-8")
    (site / "rss.xml").write_text(builder.render_rss(ctx, posts, site), encoding="utf-8")
    paths = ["index.html", "rss.xml"]
    for (y, m) in builder.month_pages(posts):
        (site / "archive" / f"{y}-{m}.html").write_text(
            builder.render_month_archive(ctx, y, m, posts), encoding="utf-8")
        paths.append(f"archive/{y}-{m}.html")
    (site / "archive" / "index.html").write_text(builder.render_archive_page(ctx, posts), encoding="utf-8")
    paths.append("archive/index.html")
    return paths


def write_post(cfg, title, slug, text, revision_dates):
    body_html = text_to_html(title, text)
    html = builder.render_post_page(_ctx(cfg), title, slug, slug[:10], body_html, revision_dates)
    (_site(cfg) / "posts" / f"{slug}.html").write_text(html, encoding="utf-8")
    return f"posts/{slug}.html"


def publish(cfg, current_state, edited):
    """Write the new post and the lists, upload them. Returns the paths.

    The post is added to an in-memory copy of the state so the lists include
    it; the caller records it in state.json only after this succeeds, so a
    failed upload leaves state.json as it was and the next run tries again.
    """
    slug = edited["date_slug"]
    paths = [write_post(cfg, edited["title"], slug, edited["edited_text"], [])]
    preview = dict(current_state)
    preview["published"] = list(current_state["published"]) + [
        {"slug": slug, "title": edited["title"], "date": slug[:10], "edit_history": []}]
    paths += write_lists(cfg, preview)
    upload(cfg, paths)
    return paths


def deliver(cfg, current_state, source, source_mtime, edited):
    """publish, record in state.json, tell the writer."""
    publish(cfg, current_state, edited)
    state_module.record_publish(current_state, source, edited["date_slug"], edited["title"],
                                source_mtime=source_mtime)
    notifier.notify_published(cfg, edited)
    log.info("Published %s", edited["date_slug"])


# ---------------------------------------------------------------------------
# Edits to published posts
# ---------------------------------------------------------------------------

def republish_if_changed(cfg, current_state):
    """Re-publish every live post whose .txt changed since it was last uploaded.
    A #date tag added to the file moves the post to that date."""
    from autopublish.editor import _title_from_text

    drafts_path = Path(cfg["drafts_path"])
    today = datetime.now().strftime("%Y-%m-%d")
    changed = False

    for post in current_state.get("published", []):
        if state_module.is_withdrawn(post) or post.get("source_mtime") is None:
            continue
        try:
            src = find_source(drafts_path, post["source"], cfg["exclude_dirs"])
        except InterruptedError:
            log.warning("Couldn't scan for %r (interrupted); trying next run", post["title"])
            continue
        if src is None:
            continue
        mtime = src.stat().st_mtime
        if mtime <= post["source_mtime"]:
            continue

        text = src.read_text(encoding="utf-8")
        log.info("%r changed, re-publishing", post["title"])
        new_title, _ = _title_from_text(text)
        if new_title and new_title != post["title"]:
            post["title"] = new_title
        m = re.search(r"#date[:\s]+(\d{4}-\d{2}-\d{2})", text, re.IGNORECASE)
        new_date = m.group(1) if m else post["slug"][:10]
        text = tags.strip_control_tags(text)

        old_slug = post["slug"]
        new_slug = f"{new_date}-{'-'.join(old_slug.split('-', 3)[3:])}"
        paths = [write_post(cfg, post["title"], new_slug, text, post.get("edit_history", []) + [today])]
        if new_slug != old_slug:
            (Path(cfg["site_path"]) / "posts" / f"{old_slug}.html").unlink(missing_ok=True)
            post["slug"] = new_slug
        paths += write_lists(cfg, current_state)
        upload(cfg, paths)

        state_module.record_revision(current_state, new_slug, today)
        state_module.update_source_mtime(current_state, new_slug, mtime)
        notifier.notify_revised(cfg, post["title"], new_slug, today)
        changed = True
    return changed


# ---------------------------------------------------------------------------
# About and imprint pages
# ---------------------------------------------------------------------------

PAGES = {"about": "About", "imprint": "Imprint"}


def write_page(cfg, key, src, live):
    """Render about.html or imprint.html from its .txt. A `# Heading` is the title."""
    from autopublish.editor import _title_from_text
    text = src.read_text(encoding="utf-8")
    title, _ = _title_from_text(text)
    title = title or PAGES[key]
    body_html = text_to_html(title, tags.strip_control_tags(text))
    html = builder.render_page(_ctx(cfg), key, title, body_html, _newest_first(live))
    (_site(cfg) / f"{key}.html").write_text(html, encoding="utf-8")
    return f"{key}.html"


def publish_pages_if_changed(cfg, current_state):
    """Re-render and upload the about and imprint pages when their .txt changed.

    The first time a page appears, every other page is rebuilt too, so the
    masthead and footer link to it.
    """
    live = state_module.live_posts(current_state)
    for key in PAGES:
        src = _find(cfg, cfg.get(f"{key}_file"))
        if src is None:
            continue
        mtime = src.stat().st_mtime
        seen = current_state.get("pages", {}).get(key)
        if seen is not None and mtime <= seen:
            continue
        log.info("%s page changed, re-publishing", PAGES[key])
        paths = [write_page(cfg, key, src, live)]
        if seen is None:
            paths += write_lists(cfg, current_state)
        upload(cfg, paths)
        current_state.setdefault("pages", {})[key] = mtime
        state_module.save(current_state)


# ---------------------------------------------------------------------------
# Rebuilding everything
# ---------------------------------------------------------------------------

def full_rebuild(cfg, current_state):
    """Rebuild every page from the .txt files and upload it all. For after
    changing the templates or config.yaml's site settings."""
    paths = []
    withdrawn_src = None
    if state_module.withdrawn_posts(current_state):
        withdrawn_src = _find(cfg, cfg.get("withdrawn_file"))
        paths += write_withdrawn_pages(cfg, current_state, withdrawn_src)

    live = state_module.live_posts(current_state)
    for post in live:
        src = _find(cfg, post["source"])
        if src is None:
            log.warning("Couldn't find %s for %r; left as it is", post["source"], post["title"])
            continue
        text = tags.strip_control_tags(src.read_text(encoding="utf-8"))
        paths.append(write_post(cfg, post["title"], post["slug"], text, post.get("edit_history", [])))
    log.info("Rebuilt %d posts", sum(p.startswith("posts/") for p in paths))

    paths += write_lists(cfg, current_state)
    page_mtimes = {}
    for key in PAGES:
        src = _find(cfg, cfg.get(f"{key}_file"))
        if src is not None:
            paths.append(write_page(cfg, key, src, live))
            page_mtimes[key] = src.stat().st_mtime

    upload(cfg, paths)
    current_state.setdefault("pages", {}).update(page_mtimes)
    if withdrawn_src is not None:
        current_state["withdrawn_page"] = withdrawn_src.stat().st_mtime
    state_module.save(current_state)
    log.info("Rebuild done: %d files", len(paths))


# ---------------------------------------------------------------------------
# Withdrawn posts
#
# A withdrawn post stays in state.json's published list with "withdrawn":
# "YYYY-MM-DD", so it is never published again, and is left out of every
# list. Its URL shows its title, date and the text of withdrawn.txt.
# ---------------------------------------------------------------------------

DEFAULT_WITHDRAWN_TEXT = "This piece isn't here any more."


def withdrawn_body_html(src):
    """withdrawn.txt as body HTML, or a one-line default without it. A
    heading line is dropped (the page's heading is the post's own title)."""
    from autopublish.editor import _title_from_text
    if src is None:
        return f"<p>{DEFAULT_WITHDRAWN_TEXT}</p>"
    text = src.read_text(encoding="utf-8")
    title, _ = _title_from_text(text)
    return text_to_html(title or "", tags.strip_control_tags(text))


def write_withdrawn_pages(cfg, current_state, src):
    body_html = withdrawn_body_html(src)
    ctx = _ctx(cfg)
    site = _site(cfg)
    written = []
    for post in state_module.withdrawn_posts(current_state):
        html = builder.render_withdrawn(ctx, post["title"], post["slug"], post["slug"][:10], body_html)
        (site / "posts" / f"{post['slug']}.html").write_text(html, encoding="utf-8")
        written.append(f"posts/{post['slug']}.html")
    return written


def publish_withdrawn_if_changed(cfg, current_state):
    """Re-render the withdrawn pages when withdrawn.txt changed."""
    if not state_module.withdrawn_posts(current_state):
        return
    src = _find(cfg, cfg.get("withdrawn_file"))
    if src is None:
        return
    mtime = src.stat().st_mtime
    if mtime <= (current_state.get("withdrawn_page") or 0):
        return
    log.info("withdrawn page text changed, re-publishing the withdrawn pages")
    upload(cfg, write_withdrawn_pages(cfg, current_state, src))
    current_state["withdrawn_page"] = mtime
    state_module.save(current_state)


def withdraw(cfg, current_state, slugs, src, today):
    """Mark slugs withdrawn, write their withdrawn pages and the lists
    without them, and upload. Returns the paths uploaded."""
    for post in current_state["published"]:
        if post["slug"] in slugs and not state_module.is_withdrawn(post):
            post["withdrawn"] = today
    paths = write_withdrawn_pages(cfg, current_state, src)
    paths += write_lists(cfg, current_state)
    live = state_module.live_posts(current_state)
    for key in PAGES:
        page_src = _find(cfg, cfg.get(f"{key}_file"))
        if page_src is not None:
            paths.append(write_page(cfg, key, page_src, live))
    upload(cfg, paths)
    if src is not None:
        current_state["withdrawn_page"] = src.stat().st_mtime
    state_module.save(current_state)
    return paths
