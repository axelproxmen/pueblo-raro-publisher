from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from publisher.youtube import (
    YouTubeError, YouTubePublisher, OAUTH_SCOPES, refresh_access_token,
)

CHANNEL = "UC" + "j" * 22
OTHER = "UC" + "k" * 22
VIDEO = "y" * 11
URL = "https://www.googleapis.com/upload/youtube/v3/videos?upload_id=abcdef"
TOKEN = "access-secret-T"
FUTURE = (datetime.now(timezone.utc) + timedelta(hours=1)).replace(microsecond=0)
UTC_STR = FUTURE.isoformat().replace("+00:00", "Z")


def _response(data, status=200, headers=None):
    return status, headers or {}, json.dumps(data).encode()


def _channel(id=CHANNEL):
    return _response({"items": [{"id": id}]})


def _video(privacy="private", scheduled=None):
    status = {"privacyStatus": privacy, "uploadStatus": "processed"}
    if scheduled:
        status["publishAt"] = scheduled
    return {"id": VIDEO, "snippet": {"channelId": CHANNEL}, "status": status}


class YouTubeIntegration(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.file = Path(self.directory.name) / "sample.mp4"
        self.file.write_bytes(b"test fake clip data")
        self.api = YouTubePublisher(TOKEN)

    def upload(self, **changes):
        args = {"title": "Prueba privada", "description": "Solo una prueba", "channel_id": CHANNEL}
        args.update(changes)
        return self.api.upload(self.file, **args)

    @patch("publisher.youtube._request")
    def test_private_stream_and_schedule(self, req):
        for scheduled in (None, FUTURE.astimezone(timezone(-timedelta(hours=3)))):
            put_bytes = []

            def call(host, method, target, **kw):
                if method == "GET":
                    self.assertEqual(target, "/youtube/v3/channels?part=id&mine=true")
                    return _channel()
                if method == "POST":
                    self.assertTrue(target.startswith("/upload/youtube/v3/videos?uploadType=resumable"))
                    meta = json.loads(kw["body"])["status"]
                    self.assertEqual(meta["privacyStatus"], "private")
                    self.assertEqual(meta.get("publishAt"), UTC_STR if scheduled else None)
                    self.assertEqual(meta.get("containsSyntheticMedia"), True)
                    self.assertEqual(kw["headers"]["X-Upload-Content-Length"], "19")
                    return _response({}, headers={"location": URL})
                self.assertEqual("PUT", method)
                self.assertEqual(host, "www.googleapis.com")
                self.assertEqual(kw["headers"]["Authorization"], f"Bearer {TOKEN}")
                put_bytes.append(kw["body"].read())
                return _response(_video(scheduled=UTC_STR if scheduled else None), status=201)

            req.reset_mock()
            req.side_effect = call
            vid = self.upload(publish_at=scheduled, synthetic=True)
            self.assertEqual(vid, VIDEO)
            self.assertEqual(req.call_count, 3)
            self.assertEqual(put_bytes, [self.file.read_bytes()])

    @patch("publisher.youtube._request")
    def test_channel_guard(self, req):
        req.return_value = _channel(OTHER)
        with self.assertRaisesRegex(YouTubeError, "does not match"):
            self.upload()
        req.assert_called_once()

    @patch("publisher.youtube._request")
    def test_unsafe_location_rejected_before_put(self, req):
        for loc in ("https://www.googleapis.com.evil.invalid/upload/youtube/v3/videos?upload_id=x",
                    URL.replace("https", "http"), URL.replace("?upload_id=abcdef", ""),
                    URL.replace("www.googleapis.com", "secret@www.googleapis.com")):
            req.reset_mock()
            req.side_effect = [_channel(), _response({}, headers={"location":loc})]
            with self.assertRaisesRegex(YouTubeError, "trusted"):
                self.upload()
            self.assertEqual(req.call_count, 2)

    @patch("publisher.youtube._request")
    def test_uncertain_upload_never_retries(self, req):
        req.side_effect = [_channel(), _response({}, headers={"location": URL}),
                           _response({"token": TOKEN}, status=503)]
        with self.assertRaises(YouTubeError) as got:
            self.upload()
        self.assertNotIn(TOKEN, str(got.exception))
        self.assertEqual(req.call_count, 3)

    @patch("publisher.youtube._request")
    def test_retains_video_id_for_manual_reconciliation(self, req):
        req.side_effect = [_channel(), _response({}, headers={"location": URL}),
                           _response(_video(privacy="public"), status=201)]
        with self.assertRaises(YouTubeError) as got:
            self.upload()
        self.assertEqual(got.exception.video_id, VIDEO)
        self.assertEqual(req.call_count, 3)

    @patch("publisher.youtube._request")
    def test_invalid_schedule_does_not_contact_provider(self, req):
        for invalid in (datetime.now(), "2000-12-01T04:00:00Z", "nonsense"):
            with self.assertRaises(YouTubeError):
                self.upload(publish_at=invalid)
        req.assert_not_called()

    @patch("publisher.youtube._request")
    def test_inspect_confirms_owner_and_provider_state(self, req):
        video = _video(scheduled=UTC_STR)
        video["processingDetails"] = {"processingStatus": "succeeded"}
        req.side_effect = [_channel(), _response({"items": [video]})]
        result = self.api.inspect(VIDEO)
        self.assertEqual(result["privacy"], "private")
        self.assertEqual(result["channel_id"], CHANNEL)
        self.assertEqual(result["publish_at"], UTC_STR)
        self.assertEqual(result["processing_status"], "succeeded")

    @patch("publisher.youtube._request")
    def test_inspect_refuses_cross_channel_object(self, req):
        req.side_effect = [_channel(OTHER), _response({"items": [_video(privacy="public")]})]
        with self.assertRaises(YouTubeError):
            self.api.inspect(VIDEO)

    @patch("publisher.youtube._request")
    def test_oauth_refresh_has_fixed_provider_and_sanitizes_responses(self, req):
        req.return_value = _response({"access_token":TOKEN})
        self.assertEqual(refresh_access_token("cid", "secret", "refresh"), TOKEN)
        self.assertEqual(req.call_args.args, ("oauth2.googleapis.com", "POST", "/token"))
        req.return_value = _response({"error_description":TOKEN}, status=400)
        with self.assertRaises(YouTubeError) as got:
            refresh_access_token("cid","secret","refresh")
        self.assertNotIn(TOKEN, str(got.exception))
        self.assertTrue(any(s.endswith("youtube.readonly") for s in OAUTH_SCOPES))


if __name__ == "__main__":
    unittest.main()
