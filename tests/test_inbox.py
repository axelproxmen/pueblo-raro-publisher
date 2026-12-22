import json
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch

from publisher import control, tiktok
from publisher.assets import file_id


class InboxTests(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        folder = self.root / "media" / "demo"
        folder.mkdir(parents=True)
        path = folder / "clip.mp4"
        path.write_bytes(b"12345678901")
        asset = file_id(path)
        path.rename(folder / (asset + ".mp4"))
        self.q = tiktok.InboxQueue(self.root)
        job = self.q.create("demo", asset_id=asset, title="Clip", description="", channel_id="account")
        self.ids = [job["id"]]
        self.args = ("demo", "tiktok_inbox", self.q, self.ids)
        self.api = tiktok.TikTokInbox("fake", "account")
        self.remote = "v_inbox_file~v2.123"
        self.url = "https://open-upload.tiktokapis.com/video/?upload_id=1&upload_token=secret"

    def run_job(self):
        return tiktok.run_one(self.q, self.root, "demo", self.api)

    def approve(self):
        review = control.preview(*self.args)
        self.assertIn("editor", review["action"])
        control.approve(*self.args, review["review_id"])

    def response(self, **data):
        return 200, json.dumps({"data": data, "error": {"code": "ok"}}).encode()

    @patch("publisher.tiktok.time.sleep")
    @patch("publisher.tiktok.request")
    def test_processing_rechecks_status_only(self, request, sleep):
        self.approve()
        request.side_effect = [self.response(user={"open_id":"account"}),
                               self.response(publish_id=self.remote, upload_url=self.url),
                               (201, b""), self.response(status="PROCESSING_UPLOAD"),
                               self.response(status="SEND_TO_USER_INBOX")]
        self.assertEqual(self.run_job()["state"], "inbox_delivered")
        self.assertEqual(request.call_args_list[-1], request.call_args_list[-2])
        self.assertEqual(sum(c.args[1] == "PUT" for c in request.call_args_list), 1)
        sleep.assert_called_once()

    @patch("publisher.tiktok.CHUNK", 5)
    @patch("publisher.tiktok.request")
    def test_approved_inbox_only(self, request):
        self.assertIsNone(self.run_job())
        request.assert_not_called()
        self.approve()
        request.side_effect = [self.response(user={"open_id":"account"}),
                               self.response(publish_id=self.remote, upload_url=self.url),
                               (206, b""), (201, b""), self.response(status="SEND_TO_USER_INBOX")]
        job = self.run_job()
        self.assertEqual((job["state"], job["remote_id"]), ("inbox_delivered", self.remote))
        self.assertIsNone(self.run_job())
        calls = request.call_args_list
        self.assertEqual(len(calls), 5)
        self.assertEqual(calls[1].args[2], "/v2/post/publish/inbox/video/init/")
        self.assertEqual([c.args[3]["Content-Range"] for c in calls[2:4]], ["bytes 0-4/11","bytes 5-10/11"])
        self.assertTrue(all("Authorization" not in c.args[3] for c in calls[2:4]))

    @patch("publisher.tiktok.request")
    def test_wrong_account(self, request):
        self.approve()
        request.return_value = self.response(user={"open_id":"another"})
        self.assertEqual(self.run_job()["state"], "needs_review")
        request.assert_called_once()

    @patch("publisher.tiktok.request")
    def test_wrong_host_blocked(self, request):
        self.approve()
        request.side_effect = [self.response(user={"open_id":"account"}),
                               self.response(publish_id=self.remote, upload_url=self.url.replace(".com/", ".com.invalid/"))]
        self.assertEqual(self.run_job()["state"], "needs_review")
        self.assertEqual(request.call_count, 2)

    @patch("publisher.tiktok.request")
    def test_uncertain_put_no_replay(self, request):
        self.approve()
        request.side_effect = [self.response(user={"open_id":"account"}),
                               self.response(publish_id=self.remote, upload_url=self.url), TimeoutError("secret")]
        result = self.run_job()
        self.assertEqual((result["state"], result["remote_id"]), ("needs_review", self.remote))
        self.assertNotIn("secret", str(result))
        self.assertIsNone(tiktok.InboxQueue(self.root).claim("demo"))
        self.assertEqual(request.call_count, 3)
