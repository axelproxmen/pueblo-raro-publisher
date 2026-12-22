from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from publisher import control, operator, service
from publisher.assets import default_data, file_id
from publisher.facebook import FacebookPublisher
from publisher.instagram import InstagramPublisher
from publisher.queue import QueueConflict
from publisher.youtube import YouTubeError, YouTubePublisher


class RecoveryTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        media = self.root / "media" / "demo"
        media.mkdir(parents=True)
        path = media / "fixture.mp4"
        path.write_bytes(b"fixture")
        self.asset = file_id(path)
        self.path = path.rename(media / (self.asset + ".mp4"))
        self.due = datetime.now(timezone.utc) + timedelta(hours=1)

    def test_interruption_before_inspection_keeps_id_and_claim(self):
        for network, run, options in [
            ("youtube", service.run_one, {}),
            ("facebook", operator.run_facebook, dict(now=lambda: self.due, validate=Mock())),
            ("instagram", operator.run_instagram, dict(now=lambda: self.due, stager=Mock())),
        ]:
            with self.subTest(network=network):
                q = control.queues(self.root)[network]
                dest = "UC" + "a"*22 if network == "youtube" else "123"
                job = q.create("demo", asset_id=self.asset, title="Test", description="",
                               channel_id=dest, private=False, publish_at=self.due.isoformat())
                key = job["id"]
                q.approve("demo", [key])
                api = Mock()
                api.account.return_value = api.page.return_value = {"id": dest}
                api.prepare.return_value = "345"
                api.status.return_value = "FINISHED"
                api.upload.return_value = api.upload_local.return_value = api.publish.return_value = "12345678901"
                api.inspect.side_effect = KeyboardInterrupt
                with self.assertRaises(KeyboardInterrupt):
                    run(q, self.root, "demo", api, **options)
                reopened = control.queues(self.root)[network]
                saved = reopened.get("demo", key)
                self.assertEqual((saved["state"], saved["remote_id"]), ("uploading", "12345678901"))
                if network == "instagram":
                    self.assertIn("345", saved["detail"])
                self.assertIsNone(reopened.claim("demo", **({} if network == "youtube" else {"now": self.due})))
                with self.assertRaises(QueueConflict):
                    reopened.finish("demo", key, "needs_review", remote_id="999")

    def test_meta_checks_window_after_final_reads(self):
        fb = FacebookPublisher("fake")
        ig = InstagramPublisher("fake")
        with patch.object(fb, "_call", return_value={"id":"1","name":"n","category":"c"}) as request:
            with self.assertRaises(ValueError):
                fb.finish("2", page_id="1", title="x", description="", in_window=lambda: False)
            self.assertEqual([c.args[0] for c in request.call_args_list], ["GET"])
        with patch.object(ig, "_call", side_effect=[{"user_id":"1","username":"n"},
                                                    {"id":"2","status_code":"FINISHED"}]) as request:
            with self.assertRaises(ValueError):
                ig.publish("2", account_id="1", in_window=lambda: False)
            self.assertEqual([c.args[0] for c in request.call_args_list], ["GET","GET"])

    def test_youtube_session_delay_blocks_put(self):
        channel = "UC" + "a"*22
        api = YouTubePublisher("fake")
        url = "https://www.googleapis.com/upload/youtube/v3/videos?upload_id=test"
        with patch.object(api, "channel_id", return_value=channel), \
             patch("publisher.youtube.datetime", wraps=datetime) as clock, \
             patch("publisher.youtube._request", return_value=(200, {"location":url}, b"")) as request:
            clock.now.side_effect = [self.due - timedelta(hours=1)]*2 + [self.due]
            with patch("publisher.youtube._utc_time", return_value=self.due):
                with self.assertRaisesRegex(YouTubeError, "Insufficient"):
                    api.upload(self.path, title="test", description="", channel_id=channel, publish_at=self.due)
            self.assertEqual([c.args[1] for c in request.call_args_list], ["POST"])

    def test_data_root_respects_existing_configuration(self):
        with patch.dict("os.environ", {"PUBLISHER_DATA": str(self.root)}):
            self.assertEqual(default_data(), str(self.root))
        with patch.dict("os.environ", {"LOCALAPPDATA": str(self.root),
                                      "XDG_DATA_HOME": str(self.root)}, clear=True):
            self.assertEqual(Path(default_data()), self.root / "PuebloRaroPublisher")

    def test_youtube_prioritizes_earliest_schedule(self):
        q = service.make_queue(self.root)
        jobs = [q.create("demo", asset_id=str(i), title="Test", description="",
                         channel_id="UC" + "a"*22, private=i == 0,
                         publish_at=(self.due + timedelta(hours=i)).isoformat() if i else None)
                for i in (0, 2, 1)]
        q.approve("demo", [job["id"] for job in jobs])
        self.assertEqual([q.claim("demo")["asset_id"] for _ in jobs], ["1", "2", "0"])

    def test_no_rounding_of_offsets(self):
        with self.assertRaises(ValueError):
            control.spaced_entries(["a"], ["x"], [""], "123", "2099-02-01T10:00-03:00:30")

    def test_independent_startup_with_simulated_workers(self):
        run = Mock(return_value=None)
        def detect(root, tenant, name):
            if name == "facebook":
                raise RuntimeError("secret")
            return "123", Mock(), run, None
        output = StringIO()
        with patch.object(operator, "detect", detect), redirect_stdout(output), \
             patch("sys.argv", ["test", "--data", str(self.root), "work", "--platforms",
                                "facebook", "youtube", "--live"]):
            self.assertEqual(operator.main(), 1)
        run.assert_called_once()
        self.assertIn("configuration_error", output.getvalue())
        self.assertNotIn("secret", output.getvalue())
