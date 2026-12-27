"""`preview`: the site as it would look, on your own computer. It's built in a
temporary folder and served to this computer only. Nothing is uploaded, and
neither the site folder nor state.json is touched."""
import copy
import functools
import http.server
import shutil
import sys
import tempfile
import webbrowser
from pathlib import Path

from autopublish import config, editor, fsutil, publisher, scanner, state

EXAMPLES = config.ROOT / "examples" / "drafts"


def example_cfg():
    return config.normalize({
        "drafts_path": str(EXAMPLES), "site_path": "unused",
        "site": {"name": "an example blog", "footer": "© someone"},
    })


def build(cfg, current_state, extra, out):
    """Build live posts, tagged drafts and the drafts named in extra into the
    folder out. Returns the titles of the drafts included."""
    css = Path(cfg["site_path"]) / "style.css"
    shutil.copyfile(css if css.is_file() else publisher.DEFAULT_STYLE, out / "style.css")

    cfg = copy.deepcopy(cfg)
    # An empty site_url makes every link relative to this preview, not the real site.
    cfg.update(site_path=str(out), site_url="", sftp={}, deploy_command="")
    st = copy.deepcopy(current_state)
    st["_path"] = str(out / ".state.json")

    drafts = scanner.scan_drafts(cfg, st, pool="tagged")
    for name in extra:
        src = publisher.find_source(Path(cfg["drafts_path"]), Path(name).name, cfg["exclude_dirs"])
        if src is None:
            sys.exit(f"There's no {name} in {cfg['drafts_path']} (or it's tagged #nopublish).")
        if state.is_published(st, src.name) or any(d["filename"] == state.normalize_filename(src.name)
                                                   for d in drafts):
            continue
        drafts.append(scanner.candidate(src, fsutil.read_draft(src), st))

    titles = []
    for d in drafts:
        post = editor.prepare(d)
        st["published"].append({"source": d["filename"], "title": post["title"],
                                "slug": state.free_slug(st, post["date_slug"]), "edit_history": []})
        titles.append(post["title"])

    publisher.full_rebuild(cfg, st)
    return titles


class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def run(cfg, current_state, extra=(), port=8000, open_browser=True):
    with tempfile.TemporaryDirectory(prefix="autopublish-preview-") as tmp:
        titles = build(cfg, current_state, extra, Path(tmp))
        handler = functools.partial(_Quiet, directory=tmp)
        try:
            server = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
        except OSError:   # taken by something else: any free one will do
            server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        url = f"http://localhost:{server.server_address[1]}/"
        if titles:
            print("\nDrafts included, as if they were published (without any copy-edit):")
            for t in titles:
                print(f"  {t}")
        else:
            print("\nNo drafts are tagged #publish. To see one anyway: python -m autopublish preview name.txt")
        print(f"\nThe preview is at {url}\nOnly this computer can see it. Press Ctrl-C to close it.", flush=True)
        if open_browser:
            webbrowser.open(url)
        with server:
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                print("\nClosed. Nothing was published.")
