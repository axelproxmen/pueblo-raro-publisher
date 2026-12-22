from datetime import datetime, timedelta, timezone
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from publisher import control
from publisher.verification import verify


class VerificationTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.queues = control.queues(tmp.name)
        self.due = datetime.now(timezone.utc) + timedelta(hours=1)
        self.after = (self.due + timedelta(minutes=2)).isoformat()
        self.provider = Mock()
        self.connect = Mock(return_value=("123", self.provider))

    def job(self, platform, remote="12345678901"):
        q = self.queues[platform]
        key = q.create("demo", asset_id=remote, title="Clip", description="",
                       channel_id="123", private=False, publish_at=self.due.isoformat())["id"]
        q.approve("demo", [key])
        if platform == "youtube":
            q.claim("demo")
            q.finish("demo", key, "scheduled", remote_id=remote)
        else:
            q.claim("demo", now=self.due)
            q.finish("demo", key, "needs_review", remote_id=remote)
        return key

    def test_youtube_after_due_and_stale_result(self):
        q = self.queues["youtube"]
        key = self.job("youtube")
        remote = dict(id="12345678901", channel_id="123", privacy="private", upload_status="processed")
        self.provider.inspect.return_value = remote
        with patch("publisher.verification._now", return_value=self.after):
            row = verify(q, "demo", "youtube", [key], self.connect)[0]
            self.assertEqual(row["remote_state"], "still_private")
            remote["privacy"] = "public"
            row = verify(q, "demo", "youtube", [key], self.connect)[0]
        self.assertEqual(row["remote_state"], "published")
        self.assertTrue(row["verified_url"].endswith(remote["id"]))
        q.record_check("demo", key, remote["id"], self.due.isoformat(), "scheduled", None)
        self.assertEqual(q.results("demo", [key])[0], row)
        self.assertEqual(q.get("demo", key)["state"], "scheduled")
        self.provider.upload.assert_not_called()
        with self.assertRaises(KeyError):
            q.results("other", [key])

    def test_unexpected_public_before_due(self):
        key = self.job("youtube")
        self.provider.inspect.return_value = dict(id="12345678901", channel_id="123", privacy="public")
        row = verify(self.queues["youtube"], "demo", "youtube", [key], self.connect)[0]
        self.assertEqual(row["remote_state"], "unexpected_public")

    def test_instagram_timeout_isolated_and_no_replay(self):
        q = self.queues["instagram"]
        ids = [self.job("instagram", i) for i in ("11","12")]
        self.provider.inspect.side_effect = [TimeoutError("secret"), dict(
            id="12", media_product_type="REELS", permalink="https://www.instagram.com/reel/clip/")]
        rows = verify(q, "demo", "instagram", ids, self.connect)
        self.assertEqual([r["remote_state"] for r in rows], ["unconfirmed", "reel_confirmed"])
        self.assertNotIn("secret", str(rows))
        self.assertIsNone(q.claim("demo", now=self.due))
        self.provider.publish.assert_not_called()

    def test_facebook_requires_matching_page(self):
        q = self.queues["facebook"]
        ids = [self.job("facebook")]
        self.provider.inspect.return_value = dict(id="12345678901", page_id="other", published=True)
        self.assertEqual(verify(q, "demo", "facebook", ids, self.connect)[0]["remote_state"], "owner_unconfirmed")
        self.provider.inspect.return_value["page_id"] = "123"
        self.assertEqual(verify(q, "demo", "facebook", ids, self.connect)[0]["remote_state"], "published")
        self.provider.finish.assert_not_called()

    def test_missing_remote_and_wrong_profile_do_not_contact_provider(self):
        q = self.queues["facebook"]
        key = q.create("demo", asset_id="a", title="Clip", description="",
                       channel_id="123", publish_at=self.due.isoformat())["id"]
        self.assertEqual(verify(q, "demo", "facebook", [key], self.connect)[0]["error"], "missing_remote_id")
        with self.assertRaises(KeyError):
            verify(q, "other", "facebook", [key], self.connect)
        self.connect.assert_not_called()
