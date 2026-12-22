"""Things that go wrong, and the tools around publishing: failed uploads, odd
drafts, a real (local) SFTP server, deploy_command, init and preview."""
import os
import socket
import stat
import subprocess
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

import paramiko

from autopublish import builder, cli, config, editor, notifier, onboarding, preview, publisher, scanner, state, veto
from autopublish.converter import text_to_html
from tests.test_pipeline import Base, make_cfg


def prepared(text, filename="file name.txt"):
    return editor.prepare({"filename": filename, "text": text, "modified": 0})


class DraftTextTest(unittest.TestCase):
    def test_publish_tag_above_the_heading(self):
        self.assertEqual(prepared("#publish\n# Real title\n\nBody.")["title"], "Real title")

    def test_publish_tag_on_the_first_line_is_not_a_title(self):
        p = prepared("#publish\nFirst sentence.\n\nMore.")
        self.assertEqual((p["title"], p["edited_text"]), ("file name", "First sentence.\n\nMore."))

    def test_subheading_right_after_the_title_is_kept(self):
        html = text_to_html(prepared("# T #publish\n\n## Part one\nBody.")["edited_text"])
        self.assertEqual(html, "<h2>Part one</h2>\n<p>Body.</p>")

    def test_wrapped_list_items_keep_their_text(self):
        self.assertIn("<li>one goes on</li>", text_to_html("- one\ngoes on\n- two"))

    def test_underscores_and_stars_that_are_not_emphasis(self):
        text = "https://x.example/a_b_c my_file_name 2 * 3 * 4"
        self.assertEqual(text_to_html(text), f"<p>{text}</p>")
        self.assertEqual(text_to_html("_a_, *b* and **c**"), "<p><em>a</em>, <em>b</em> and <strong>c</strong></p>")

    def test_impossible_date_is_ignored(self):
        from autopublish import tags
        self.assertIsNone(tags.date_tag("#date 2026-13-45"))
        self.assertEqual(tags.date_tag("#date 2026-03-04"), "2026-03-04")


class HtmlTest(Base):
    def test_quotes_in_a_title_and_description(self):
        site = builder.Site(make_cfg(self.root))
        page = builder.render_post_page(site, 'Say "no"', "2026-01-01-x", "2026-01-01",
                                        "<p>A &amp; <em>b</em>, \"c\"</p>", [])
        self.assertIn('og:title" content="Say &quot;no&quot;"', page)
        self.assertIn('og:description" content="A &amp; b, &quot;c&quot;"', page)

    def test_site_in_a_folder(self):
        cfg = make_cfg(self.root, site_url="https://someone.example/blog/")
        self.draft("one.txt", "# One #publish\n\nHi.")
        cli.run_mode(cfg, self.state)
        page = self.site(f"posts/{self.reload()['published'][0]['slug']}.html")
        self.assertIn('href="/blog/style.css"', page)
        self.assertIn('data-fetch="/blog/"', page)
        self.assertIn('<a href="/blog/" class="mast-title">', page)


class OddDraftsTest(Base):
    def test_same_title_and_date_get_their_own_pages(self):
        cfg = make_cfg(self.root)
        self.draft("a.txt", "# Same #publish #date 2026-01-01\n\nFirst.")
        self.draft("b.txt", "# Same #publish #date 2026-01-01\n\nSecond.", age_minutes=50)
        cli.run_mode(cfg, self.state)
        slugs = [p["slug"] for p in self.reload()["published"]]
        self.assertEqual(slugs, ["2026-01-01-same", "2026-01-01-same-2"])
        self.assertIn("First.", self.site(f"posts/{slugs[0]}.html"))

    def test_empty_draft_waits_and_bom_is_ignored(self):
        cfg = make_cfg(self.root)
        self.draft("empty.txt", "# Only a title #publish\n")
        self.draft("bom.txt", "\ufeff# Titled #publish\n\nHi.")
        cli.run_mode(cfg, self.state)
        self.assertEqual([p["title"] for p in self.reload()["published"]], ["Titled"])


class FailureTest(Base):
    def test_failed_edit_upload_leaves_the_record_as_it_was(self):
        cfg = make_cfg(self.root)
        p = self.draft("one.txt", "# Old #publish #date 2026-01-01\n\nx")
        cli.run_mode(cfg, self.state)
        p.write_text("# New #publish #date 2026-02-02\n\nx")
        with mock.patch.object(publisher, "upload", side_effect=OSError("no network")):
            with self.assertRaises(OSError):
                publisher.republish_if_changed(cfg, self.state)
        post = self.state["published"][0]
        self.assertEqual((post["title"], post["slug"]), ("Old", "2026-01-01-old"))
        publisher.republish_if_changed(cfg, self.state)
        post = self.reload()["published"][0]
        self.assertEqual((post["title"], post["slug"]), ("New", "2026-02-02-old"))
        self.assertFalse((self.root / "site/posts/2026-01-01-old.html").exists())

    def test_failed_publish_day_is_tried_again(self):
        cfg = make_cfg(self.root, mode="schedule", schedule={"days": "daily", "hour": 0})
        self.draft("a.txt", "# A #publish\n\nA.")
        self.state["last_slot"] = "2020-01-01T00:00:00"
        with mock.patch.object(publisher, "upload", side_effect=OSError("no network")):
            cli.run_mode(cfg, self.state)
        self.assertEqual(self.reload()["last_slot"], "2020-01-01T00:00:00")
        cli.run_mode(cfg, self.state)
        self.assertEqual(len(self.reload()["published"]), 1)
        self.assertNotEqual(self.state["last_slot"], "2020-01-01T00:00:00")

    def veto_cfg(self):
        return make_cfg(self.root, mode="veto", veto={"from": "all", "min_words": 1},
                        schedule={"days": "daily", "hour": 0},
                        email={"from_address": "bot@example.com", "password": "x", "to": "me@example.com"})

    def test_veto_upload_failure_keeps_the_queue(self):
        cfg = self.veto_cfg()
        self.draft("a.txt", "# A\n\nSome words.")
        later = datetime.now() + timedelta(hours=9)
        with mock.patch.object(notifier, "_send_email", return_value="<id>"), \
             mock.patch.object(veto, "reply_received", return_value=False):
            veto.queue_next(cfg, self.state)
            with mock.patch.object(publisher, "upload", side_effect=OSError("no network")):
                with self.assertRaises(OSError):
                    veto.process_queue(cfg, self.state, now=later)
            self.assertIsNotNone(self.reload()["queue"])
            veto.process_queue(cfg, self.state, now=later)
        self.assertEqual(len(self.reload()["published"]), 1)
        self.assertIsNone(self.state["queue"])

    def test_veto_day_waits_until_email_works(self):
        cfg = self.veto_cfg()
        self.draft("a.txt", "# A\n\nSome words.")
        self.state["last_slot"] = "2020-01-01T00:00:00"
        with mock.patch.object(notifier, "_send_email", return_value="<id>"):
            with mock.patch.object(notifier, "smtp_login_error", return_value="offline"):
                cli.run_mode(cfg, self.state)
            self.assertIsNone(self.reload()["queue"])
            with mock.patch.object(notifier, "smtp_login_error", return_value=None):
                cli.run_mode(cfg, self.state)
        self.assertEqual(self.reload()["queue"]["source"], "a.txt")

    def test_copy_edit_that_changes_too_much_is_not_used(self):
        cfg = make_cfg(self.root, claude=True)
        text = "word " * 200
        draft = {"filename": "a.txt", "text": text, "modified": 0}
        for answer in ({"edited_text": "word " * 100}, {"edited_text": ""}, {"edited_text": None}, []):
            with mock.patch.object(editor, "call_claude", return_value=answer):
                post = editor.edit(draft, cfg)
            self.assertEqual(post["edited_text"], text.strip())
            self.assertIn("claude_error", post)
        with mock.patch.object(editor, "call_claude", return_value={"edited_text": text + "end.", "changes": None}):
            self.assertNotIn("claude_error", editor.edit(draft, cfg))

    def test_only_one_changing_command_at_a_time(self):
        with mock.patch.object(cli, "LOCK_PATH", self.root / "lock"):
            with cli._only_one() as first, cli._only_one() as second:
                self.assertEqual((first, second), (True, False))
            with cli._only_one() as again:
                self.assertTrue(again)


class StyleTest(Base):
    def test_new_site_gets_the_default_and_edits_are_uploaded(self):
        cfg = make_cfg(self.root)
        with mock.patch.object(publisher, "upload") as up:
            publisher.publish_style_if_changed(cfg, self.state)
            publisher.publish_style_if_changed(cfg, self.state)
            self.assertEqual(up.call_count, 1)
            (self.root / "site/style.css").write_text("body{}")
            publisher.publish_style_if_changed(cfg, self.reload())
            self.assertEqual(up.call_count, 2)

    def test_existing_site_is_not_overwritten(self):
        cfg = make_cfg(self.root)
        self.state["published"] = [{"slug": "2026-01-01-x", "title": "x"}]
        with mock.patch.object(publisher, "upload") as up:
            publisher.publish_style_if_changed(cfg, self.state)
            self.assertFalse((self.root / "site/style.css").exists())
            (self.root / "site/style.css").write_text("body{}")
            publisher.publish_style_if_changed(cfg, self.state)
            up.assert_not_called()


class DeployCommandTest(Base):
    def test_git_push_from_the_example_config(self):
        line = next(l for l in onboarding.EXAMPLE_PATH.read_text().splitlines() if "#    deploy_command:" in l)
        import yaml
        cfg = make_cfg(self.root, **yaml.safe_load(line.lstrip("# ")))
        git = lambda *a, cwd: subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True).stdout
        git("init", "-q", "--bare", "remote.git", cwd=self.root)
        git("clone", "-q", "remote.git", "clone", cwd=self.root)
        cfg["site_path"] = str(self.root / "clone")
        for k, v in (("user.name", "t"), ("user.email", "t@example.com"),
                     ("commit.gpgsign", "false")):
            git("config", k, v, cwd=self.root / "clone")
        self.draft("a.txt", "# A #publish\n\nA.")
        cli.run_mode(cfg, self.state)
        self.assertIn("posts/", git("ls-tree", "-r", "--name-only", "HEAD", cwd=self.root / "remote.git"))
        publisher.upload(cfg, ["index.html"])   # nothing new to commit is not a failure

    def test_failing_command_records_nothing(self):
        cfg = make_cfg(self.root, deploy_command="echo went wrong; exit 3")
        self.draft("a.txt", "# A #publish\n\nA.")
        with mock.patch.object(notifier, "notify_pipeline_error") as notify:
            self.assertEqual(cli.publish_tagged(cfg, self.state), (0, 1))
        self.assertIn("went wrong", notify.call_args[0][2])
        self.assertEqual(self.reload()["published"], [])


class _Handle(paramiko.SFTPHandle):
    def stat(self):
        return paramiko.SFTPAttributes.from_stat(os.fstat(self.writefile.fileno()))


class _Files(paramiko.SFTPServerInterface):
    root = None

    def _p(self, path):
        return self.root + self.canonicalize(path)

    def _attr(self, path):
        try:
            return paramiko.SFTPAttributes.from_stat(os.stat(self._p(path)))
        except OSError as e:
            return paramiko.SFTPServer.convert_errno(e.errno)
    stat = lstat = _attr

    def list_folder(self, path):
        try:
            names = os.listdir(self._p(path))
        except OSError as e:
            return paramiko.SFTPServer.convert_errno(e.errno)
        out = []
        for n in names:
            a = paramiko.SFTPAttributes.from_stat(os.stat(os.path.join(self._p(path), n)))
            a.filename = n
            out.append(a)
        return out

    def mkdir(self, path, attr):
        os.mkdir(self._p(path))
        return paramiko.SFTP_OK

    def open(self, path, flags, attr):
        h = _Handle(flags)
        h.writefile = h.readfile = open(self._p(path), "w+b")
        h.filename = path
        return h


class _Auth(paramiko.ServerInterface):
    tried = 0

    def check_auth_password(self, username, password):
        _Auth.tried += 1
        return paramiko.AUTH_SUCCESSFUL if (username, password) == ("u", "p") else paramiko.AUTH_FAILED

    def get_allowed_auths(self, username):
        return "password"

    def check_channel_request(self, kind, chanid):
        return paramiko.OPEN_SUCCEEDED


class RealSftpTest(Base):
    """Against a small SFTP server on this computer."""

    def setUp(self):
        super().setUp()
        self.key = paramiko.ECDSAKey.generate()
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen()
        self.transports = []
        (self.root / "server/www").mkdir(parents=True)
        files = type("Files", (_Files,), {"root": str(self.root / "server")})

        def serve():
            while True:
                try:
                    conn, _ = self.sock.accept()
                except OSError:
                    return
                t = paramiko.Transport(conn)
                self.transports.append(t)
                t.add_server_key(self.key)
                t.set_subsystem_handler("sftp", paramiko.SFTPServer, files)
                try:
                    t.start_server(server=_Auth())
                except Exception:
                    pass
        threading.Thread(target=serve, daemon=True).start()
        self.cfg = make_cfg(self.root, sftp={"host": "127.0.0.1", "port": self.sock.getsockname()[1],
                                             "username": "u", "password": "p", "remote_root": "/www"})
        patch = mock.patch.object(publisher, "KNOWN_HOSTS_PATH", self.root / "known_hosts")
        patch.start()
        self.addCleanup(patch.stop)

    def tearDown(self):
        self.sock.close()
        for t in self.transports:
            t.close()
        super().tearDown()

    def test_publish_uploads_and_a_changed_server_key_stops_it(self):
        self.draft("a.txt", "# A #publish\n\nA.")
        publisher.check_remote_root(self.cfg)
        self.assertEqual(cli.publish_tagged(self.cfg, self.state), (1, 0))
        slug = self.state["published"][0]["slug"]
        self.assertIn("<p>A.</p>", (self.root / f"server/www/posts/{slug}.html").read_text())

        self.key = paramiko.ECDSAKey.generate()   # someone else answers now
        tried = _Auth.tried
        with self.assertRaisesRegex(RuntimeError, "differently than before"):
            publisher.upload(self.cfg, ["index.html"])
        self.assertEqual(_Auth.tried, tried)       # and never got the password

    def test_wrong_remote_root_is_reported(self):
        self.cfg["sftp"]["remote_root"] = "/nope"
        with self.assertRaisesRegex(RuntimeError, "no folder /nope"):
            publisher.check_remote_root(self.cfg)


class ConfigTest(unittest.TestCase):
    def load(self, text):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "config.yaml"
            p.write_text(text)
            return config.load(p)

    def test_mistakes_are_explained(self):
        base = "drafts_path: a\nsite_path: b\n"
        for text, message in [("a: b: c", "near line 1"), ("just words", "setting: value"),
                              (base + "schedule: wed", "indented under it"),
                              (base + "schedule:\n  hour: 25", "from 0 to 23"),
                              (base + "settle_minutes: soon", "has to be a number")]:
            with self.assertRaisesRegex(config.ConfigError, message):
                self.load(text)

    def test_example_config_loads(self):
        self.assertFalse(config.load(onboarding.EXAMPLE_PATH)["claude"])


class InitTest(Base):
    def test_answers_end_up_in_config_yaml(self):
        path = self.root / "config.yaml"
        drafts, site = self.root / "my drafts", self.root / "out"
        answers = [str(drafts).replace(" ", "\\ "), str(site), "example.com", "https://me.example/",
                   'the "best": blog # 1', "nope", "schedule", "n"]
        with mock.patch("builtins.input", side_effect=answers), mock.patch("builtins.print"):
            onboarding.run(path)
        cfg = config.load(path)
        self.assertEqual((cfg["drafts_path"], cfg["site_path"], cfg["site_url"], cfg["mode"], cfg["claude"]),
                         (str(drafts), str(site), "https://me.example", "schedule", False))
        self.assertEqual(cfg["site"]["name"], 'the "best": blog # 1')
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertTrue(drafts.is_dir() and site.is_dir())
        with self.assertRaises(SystemExit):
            onboarding.run(path)


class PreviewTest(Base):
    def test_preview_touches_nothing(self):
        cfg = make_cfg(self.root, deploy_command="touch deployed")
        self.draft("a.txt", "# Tagged #publish\n\nA.", age_minutes=0)
        self.draft("b.txt", "# Named\n\nB.")
        out = self.root / "out"
        out.mkdir()
        self.assertEqual(preview.build(cfg, self.state, ["b.txt"], out), ["Tagged", "Named"])
        index = (out / "index.html").read_text()
        self.assertIn("Tagged", index)
        self.assertNotIn("https://example.com", index)
        self.assertEqual(self.state["published"], [])
        self.assertEqual(list((self.root / "site").iterdir()), [])
        self.assertFalse((self.root / "state.json").exists() or (out / "deployed").exists())

    def test_examples_build(self):
        titles = preview.build(preview.example_cfg(), {"published": []}, [], self.root)
        self.assertIn("Notes from the slow train", titles)
        self.assertEqual(len(titles), 3)


if __name__ == "__main__":
    unittest.main()
