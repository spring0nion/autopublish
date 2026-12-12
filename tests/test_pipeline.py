"""End-to-end tests with a temporary drafts folder and site folder.

No network: Claude is off, there's no SFTP host and no email, except where a
test fakes them. Run with:  python -m unittest discover tests
"""
import os
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from autopublish import cli, config, publisher, schedule, scanner, state, tags, veto


def make_cfg(root, **overrides):
    cfg = {
        "drafts_path": str(root / "drafts"),
        "site_path": str(root / "site"),
        "site_url": "https://example.com",
        "claude": False,
        "site": {"name": "test blog", "links": [{"label": "Elsewhere", "url": "https://elsewhere.example"}],
                 "footer": "© someone", "contact_email": "hi@example.com"},
    }
    cfg.update(overrides)
    return config.normalize(cfg)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "drafts").mkdir()
        (self.root / "site").mkdir()
        self.state = state.load(self.root / "state.json")

    def tearDown(self):
        self.tmp.cleanup()

    def draft(self, name, text, age_minutes=60):
        p = self.root / "drafts" / name
        p.write_text(text, encoding="utf-8")
        t = time.time() - age_minutes * 60
        os.utime(p, (t, t))
        return p

    def site(self, rel):
        return (self.root / "site" / rel).read_text(encoding="utf-8")

    def reload(self):
        self.state = state.load(self.root / "state.json")
        return self.state


class TagsTest(unittest.TestCase):
    def test_publish_tag_is_whole_word(self):
        self.assertTrue(tags.has_publish_tag("x #publish y"))
        self.assertFalse(tags.has_publish_tag("x #published y"))
        self.assertFalse(tags.has_publish_tag("x ##publish"))

    def test_control_tags_are_stripped(self):
        self.assertEqual(tags.strip_control_tags("Hello #publish\n#priority\nworld"), "Hello\nworld")


class TagModeTest(Base):
    def test_tagged_settled_draft_is_published_and_untagged_is_not(self):
        cfg = make_cfg(self.root)
        self.draft("one.txt", "# First post #publish\n\nHello there.")
        self.draft("two.txt", "# Not ready\n\nNo tag here.")
        self.draft("fresh.txt", "# Too fresh #publish\n\nStill typing", age_minutes=1)
        self.draft("about.txt", "# About me #publish\n\nNot a post.")

        cli.run_mode(cfg, self.state)

        self.reload()
        sources = [p["source"] for p in self.state["published"]]
        self.assertEqual(sources, ["one.txt"])
        slug = self.state["published"][0]["slug"]
        page = self.site(f"posts/{slug}.html")
        self.assertIn("First post", page)
        self.assertNotIn("#publish", page)
        self.assertIn("test blog", page)
        self.assertIn("Elsewhere", page)
        self.assertIn("mailto:hi@example.com", page)
        self.assertIn("First post", self.site("index.html"))
        self.assertIn("First post", self.site("rss.xml"))
        self.assertIn("First post", self.site("archive/index.html"))

    def test_nopublish_wins(self):
        cfg = make_cfg(self.root)
        self.draft("x.txt", "# X #publish #nopublish\n\nText.")
        cli.run_mode(cfg, self.state)
        self.assertEqual(self.reload()["published"], [])

    def test_edit_after_publishing_updates_the_page(self):
        cfg = make_cfg(self.root)
        p = self.draft("one.txt", "# Post #publish\n\nOld words.")
        cli.run_mode(cfg, self.state)
        self.reload()
        p.write_text("# Post #publish\n\nNew words.", encoding="utf-8")
        os.utime(p, (time.time(), time.time()))
        publisher.republish_if_changed(cfg, self.state)
        slug = self.reload()["published"][0]["slug"]
        self.assertIn("New words.", self.site(f"posts/{slug}.html"))
        self.assertIn("Last revised", self.site(f"posts/{slug}.html"))

    def test_about_and_imprint_pages_and_links(self):
        cfg = make_cfg(self.root, imprint_file="imprint.txt")
        self.draft("about.txt", "# About\n\nI write things.")
        publisher.publish_pages_if_changed(cfg, self.state)
        self.assertIn("I write things.", self.site("about.html"))
        self.assertIn('href="/about.html"', self.site("index.html"))
        self.assertNotIn("/imprint.html", self.site("index.html"))

    def test_withdraw_one_post(self):
        cfg = make_cfg(self.root)
        self.draft("one.txt", "# Gone soon #publish\n\nSecret.")
        cli.run_mode(cfg, self.state)
        slug = self.reload()["published"][0]["slug"]
        publisher.withdraw(cfg, self.state, {slug}, None, "2026-12-10")
        page = self.site(f"posts/{slug}.html")
        self.assertNotIn("Secret.", page)
        self.assertIn(publisher.DEFAULT_WITHDRAWN_TEXT.replace("'", "&#x27;")[:10], page)
        self.assertNotIn("Gone soon", self.site("index.html"))
        # and it never comes back
        cli.run_mode(cfg, self.reload())
        self.assertEqual(len(self.reload()["published"]), 1)


class ScheduleModeTest(Base):
    def cfg(self):
        return make_cfg(self.root, mode="schedule", schedule={"days": ["wed"], "hour": 12, "per_day": 1})

    def test_slots(self):
        cfg = self.cfg()
        wed_noon = datetime(2026, 12, 9, 12, 0)
        self.assertEqual(schedule.latest_slot(cfg, datetime(2026, 12, 10, 9, 0)), wed_noon)
        self.assertEqual(schedule.latest_slot(cfg, wed_noon), wed_noon)
        self.assertEqual(schedule.next_slot(cfg, datetime(2026, 12, 9, 11, 59)), wed_noon)
        self.assertEqual(schedule.next_slot(cfg, wed_noon), wed_noon + timedelta(days=7))

    def test_first_run_waits_then_one_per_publish_day(self):
        cfg = self.cfg()
        self.draft("a.txt", "# A #publish\n\nA.")
        self.draft("b.txt", "# B #publish #priority\n\nB.")
        thu = datetime(2026, 12, 10, 9, 0)
        with mock.patch("autopublish.schedule.datetime", wraps=datetime) as dt:
            dt.now.return_value = thu
            cli.run_mode(cfg, self.state)                     # first run: only notes the slot
            self.assertEqual(self.reload()["published"], [])
            dt.now.return_value = datetime(2026, 12, 16, 12, 30)  # next Wednesday
            cli.run_mode(cfg, self.state)
            self.assertEqual([p["source"] for p in self.reload()["published"]], ["b.txt"])  # priority first
            cli.run_mode(cfg, self.state)                     # same day again: nothing more
            self.assertEqual(len(self.reload()["published"]), 1)


class PauseTest(Base):
    def test_publish_days_missed_while_paused_are_skipped(self):
        cfg = make_cfg(self.root, mode="schedule", schedule={"days": ["wed"], "hour": 12})
        self.draft("a.txt", "# A #publish\n\nA.")
        self.state["last_slot"] = "2026-11-25T12:00:00"          # weeks ago
        state.save(self.state)
        paused = dict(cfg, paused=True)
        real_load, path = state.load, self.root / "state.json"
        with mock.patch.object(cli.config, "load", return_value=paused), \
             mock.patch.object(cli.state, "load", side_effect=lambda *a: real_load(path)):
            cli.cmd_poll(None)
        self.assertIsNone(self.reload()["last_slot"])
        with mock.patch("autopublish.schedule.datetime", wraps=datetime) as dt:
            dt.now.return_value = datetime(2026, 12, 10, 9, 0)  # unpaused on a Thursday
            cli.run_mode(cfg, self.state)
        self.assertEqual(self.reload()["published"], [])          # nothing fires for the old Wednesday


class UploadTest(Base):
    def test_sftp_upload_puts_each_file(self):
        cfg = make_cfg(self.root, sftp={"host": "h", "username": "u", "password": "p", "remote_root": "/www"})
        (self.root / "site" / "posts").mkdir()
        (self.root / "site" / "index.html").write_text("x")
        (self.root / "site" / "posts" / "a.html").write_text("y")
        sftp = mock.MagicMock()
        sftp.stat.side_effect = FileNotFoundError
        with mock.patch.object(publisher, "_sftp_connect", return_value=(mock.MagicMock(), sftp)):
            publisher.upload(cfg, ["index.html", "posts/a.html"])
        sftp.mkdir.assert_called_once_with("/www/posts")
        self.assertEqual([c[0][1] for c in sftp.put.call_args_list], ["/www/index.html", "/www/posts/a.html"])

    def test_sftp_connect_uses_paramiko(self):
        cfg = make_cfg(self.root, sftp={"host": "h", "username": "u", "password": "p"})
        with mock.patch("paramiko.Transport") as transport, mock.patch("paramiko.SFTPClient") as client:
            publisher._sftp_connect(cfg)
        transport.assert_called_once_with(("h", 22))
        transport.return_value.connect.assert_called_once_with(username="u", password="p", pkey=None)
        client.from_transport.assert_called_once()


class VetoModeTest(Base):
    def cfg(self, **veto_cfg):
        v = {"hours": 4, "from": "all", "min_words": 3}
        v.update(veto_cfg)
        return make_cfg(self.root, mode="veto", veto=v,
                        email={"from_address": "bot@example.com", "password": "x", "to": "me@example.com"})

    def test_pick_queue_and_publish_after_deadline(self):
        cfg = self.cfg()
        self.draft("long.txt", "# Long one\n\n" + "word " * 400 + "The end.")
        self.draft("short.txt", "# Short\n\nTwo words")
        with mock.patch.object(veto.notifier, "_send_email", return_value="<id@example.com>") as send:
            veto.queue_next(cfg, self.state)
            q = self.reload()["queue"]
            self.assertEqual(q["source"], "long.txt")
            self.assertIn("goes out at", send.call_args[0][2])
            with mock.patch.object(veto, "reply_received", return_value=False):
                veto.process_queue(cfg, self.state, now=datetime.now())                     # not yet
                self.assertEqual(self.reload()["published"], [])
                veto.process_queue(cfg, self.state, now=datetime.now() + timedelta(hours=5))
        self.reload()
        self.assertEqual([p["source"] for p in self.state["published"]], ["long.txt"])
        self.assertIsNone(self.state["queue"])

    def test_reply_vetoes_and_witness_is_told(self):
        cfg = self.cfg(witness="friend@example.com")
        self.draft("long.txt", "# Long one\n\n" + "word " * 400)
        with mock.patch.object(veto.notifier, "_send_email", return_value="<id@example.com>") as send:
            veto.queue_next(cfg, self.state)
            with mock.patch.object(veto, "reply_received", return_value=True):
                veto.process_queue(cfg, self.reload())
            recipients = [c[0][1] for c in send.call_args_list]
        self.reload()
        self.assertIsNone(self.state["queue"])
        self.assertEqual(self.state["published"], [])
        self.assertEqual(self.state["veto_counts"], {"long.txt": 1})
        self.assertIn("friend@example.com", recipients)

    def test_removing_publish_tag_stops_it(self):
        cfg = self.cfg(**{"from": "tagged"})
        p = self.draft("t.txt", "# Tagged #publish\n\nSome text here.")
        with mock.patch.object(veto.notifier, "_send_email", return_value="<id>"):
            veto.queue_next(cfg, self.state)
            p.write_text("# Tagged\n\nSome text here.", encoding="utf-8")
            veto.process_queue(cfg, self.reload(), now=datetime.now() + timedelta(hours=5))
        self.assertEqual(self.reload()["published"], [])
        self.assertIsNone(self.state["queue"])

    def test_nothing_is_queued_if_the_veto_email_fails(self):
        cfg = self.cfg()
        self.draft("long.txt", "# Long one\n\n" + "word " * 400)
        with mock.patch.object(veto.notifier, "_send_email", return_value=None):
            self.assertIsNone(veto.queue_next(cfg, self.state))
        self.assertIsNone(self.reload()["queue"])

    def test_unreadable_inbox_holds_the_post_at_the_deadline(self):
        cfg = self.cfg()
        self.draft("long.txt", "# Long one\n\n" + "word " * 400)
        with mock.patch.object(veto.notifier, "_send_email", return_value="<id>"):
            veto.queue_next(cfg, self.state)
            with mock.patch.object(veto, "reply_received", return_value=None), \
                 mock.patch.object(veto, "inbox_login_error", return_value="login failed"):
                veto.process_queue(cfg, self.reload(), now=datetime.now() + timedelta(hours=5))
        self.reload()
        self.assertEqual(self.state["published"], [])
        self.assertIsNotNone(self.state["queue"])
        self.assertIn("veto-inbox", self.state["error_emails"])

    def test_reply_matching(self):
        from email.message import Message
        from email.utils import format_datetime
        queued_at = datetime(2026, 12, 9, 12, 0)
        q = {"message_id": "<abc@example.com>"}
        m = Message(); m["In-Reply-To"] = "<abc@example.com>"; m["From"] = "someone@else"
        self.assertTrue(veto._is_veto(m, q, "me@example.com", queued_at))
        old = Message(); old["From"] = "Me <me@example.com>"
        old["Date"] = format_datetime(datetime(2026, 12, 8, 9, 0).astimezone())
        self.assertFalse(veto._is_veto(old, q, "me@example.com", queued_at))
        new = Message(); new["From"] = "Me <me@example.com>"
        new["Date"] = format_datetime(datetime(2026, 12, 9, 13, 0).astimezone())
        self.assertTrue(veto._is_veto(new, q, "me@example.com", queued_at))
        stranger = Message(); stranger["From"] = "spam@example.com"
        self.assertFalse(veto._is_veto(stranger, q, "me@example.com", queued_at))

    def test_readiness_prefers_priority_and_endings(self):
        a = {"word_count": 800, "modified": time.time(), "text": "ends.", "priority": False}
        b = dict(a, text="trails off")
        c = dict(b, priority=True)
        self.assertGreater(scanner.readiness_score(a), scanner.readiness_score(b))
        self.assertGreater(scanner.readiness_score(c), scanner.readiness_score(a))


if __name__ == "__main__":
    unittest.main()
