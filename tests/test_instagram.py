import json
import unittest
from unittest.mock import patch

from publisher.instagram import InstagramError, InstagramPublisher, _request


def reply(payload, code=200):
    return code, json.dumps(payload).encode("utf-8")


TOKEN = "PRIVATE_TEST_TOKEN"
SIGNED = "https://storage.example.com/clip.mp4?signature=PRIVATE_SIGNED_URL"
ACCOUNT = {"id": "99", "user_id": "123", "username": "pueblo.test"}
BASE = "/v27.0/"


class InstagramTests(unittest.TestCase):
    def setUp(self):
        self.client = InstagramPublisher(TOKEN)

    @patch("publisher.instagram._request")
    def test_account_uses_user_id_and_bearer_not_query(self, call):
        call.return_value = reply(ACCOUNT)
        self.assertEqual(self.client.account(), {"id": "123", "username": "pueblo.test"})
        self.assertEqual(call.call_args.args, ("GET", BASE + "me?fields=user_id%2Cusername"))
        self.assertEqual(call.call_args.kwargs["headers"]["Authorization"], "Bearer " + TOKEN)
        self.assertNotIn(TOKEN, repr(call.call_args.args))

    @patch("publisher.instagram._request")
    def test_prepare_only_creates_a_container(self, call):
        call.side_effect = [reply(ACCOUNT), reply({"id": "456"})]
        self.assertEqual(self.client.prepare(SIGNED, caption="Lluvia al revés", account_id="123"), "456")
        self.assertEqual(call.call_count, 2)
        self.assertEqual(call.call_args.args, ("POST", BASE + "123/media"))
        self.assertEqual(json.loads(call.call_args.kwargs["body"]),
                         {"caption": "Lluvia al revés", "media_type": "REELS", "video_url": SIGNED,
                          "share_to_feed": True})

    @patch("publisher.instagram._request")
    def test_prepare_checks_destination_and_url_before_writing(self, call):
        bad = (
            "http://example.com/file", "https://127.0.0.1/secret", "https://[::1]/secret",
            "https://example.com:444/file", "https://user@example.com/file",
            "https://localhost.localdomain/secret", "https://storage.example.com/f#foo",
            "https://good.example.com\\evil.example.com/video.mp4", "https://storage.example.com/",
            "https://storage.example.com/video.mp4\n", "https://0177.0.0.1/secret",
        )
        for url in bad:
            with self.subTest(url=url), self.assertRaises(InstagramError):
                self.client.prepare(url, caption="ok", account_id="123")
        with self.assertRaises(InstagramError):
            self.client.prepare(SIGNED, caption="x" * 2201, account_id="123")
        call.assert_not_called()
        call.return_value = reply(ACCOUNT)
        with self.assertRaises(InstagramError):
            self.client.prepare(SIGNED, caption="ok", account_id="99")
        call.assert_called_once()

    @patch("publisher.instagram._request")
    def test_publish_requires_finished_and_post_is_unique(self, call):
        call.side_effect = [reply(ACCOUNT), reply({"id": "456", "status_code": "FINISHED"}),
                            reply({"id": "789"})]
        self.assertEqual(self.client.publish("456", account_id="123"), "789")
        self.assertEqual([e.args for e in call.call_args_list], [
            ("GET", BASE + "me?fields=user_id%2Cusername"),
            ("GET", BASE + "456?fields=status_code"),
            ("POST", BASE + "123/media_publish"),
        ])
        self.assertEqual(json.loads(call.call_args.kwargs["body"]), {"creation_id": "456"})

    @patch("publisher.instagram._request")
    def test_publish_blocks_existing_or_incomplete_and_mismatched_container(self, call):
        for cid, status in (("456", "IN_PROGRESS"), ("456", "PUBLISHED"), ("999", "FINISHED")):
            call.reset_mock()
            call.side_effect = [reply(ACCOUNT), reply({"id": cid, "status_code": status})]
            with self.subTest(cid=cid, status=status), self.assertRaises(InstagramError):
                self.client.publish("456", account_id="123")
            self.assertEqual([e.args[0] for e in call.call_args_list], ["GET", "GET"])

    @patch("publisher.instagram._request")
    def test_partial_success_preserves_id_but_not_raw_error(self, call):
        call.side_effect = [reply(ACCOUNT), reply({"id": "456", "status_code": "FINISHED"}),
                            reply({"id": "789", "config_issue": TOKEN})]
        with self.assertRaises(InstagramError) as ctx:
            self.client.publish("456", account_id="123")
        self.assertEqual(ctx.exception.media_id, "789")
        self.assertNotIn(TOKEN, str(ctx.exception))
        self.assertEqual(call.call_count, 3)

    @patch("publisher.instagram._request")
    def test_uncertain_write_never_retries_and_redacts_provider_text(self, call):
        call.side_effect = [reply(ACCOUNT), reply({"id": "456", "status_code": "FINISHED"}),
                            reply({"error": {"message": TOKEN + SIGNED}}, code=503)]
        with self.assertRaises(InstagramError) as ctx:
            self.client.publish("456", account_id="123")
        self.assertEqual(call.call_count, 3)
        self.assertNotIn(TOKEN, str(ctx.exception))
        self.assertNotIn(SIGNED, str(ctx.exception))

    @patch("publisher.instagram._request")
    def test_inspect_confirms_real_instagram_reel_only(self, call):
        base = {"id": "789", "permalink": "https://www.instagram.com/reel/ABC_123/",
                "media_product_type": "REELS"}
        call.return_value = reply(base)
        self.assertEqual(self.client.inspect("789"), base)
        for extra in (
            {"id": "99"},
            {"media_product_type": "FEED"},
            {"permalink": "https://www.instagram.com.evil.test/reel/ABC/"},
            {"permalink": "https://instagram.com:8443/reel/ABC/"},
            {"permalink": "https://www.instagram.com/reel/ABC/?k=secret"},
        ):
            call.return_value = reply(base | extra)
            with self.assertRaises(InstagramError) as ctx:
                self.client.inspect("789")
            self.assertEqual(ctx.exception.media_id, "789")

    @patch("publisher.instagram.http.client.HTTPSConnection")
    def test_transport_never_follows_redirects_or_leaks_exception(self, https):
        https.return_value.request.side_effect = OSError(TOKEN)
        with self.assertRaises(InstagramError) as ctx:
            _request("GET", BASE + "me", headers={"Authorization": "Bearer " + TOKEN})
        self.assertNotIn(TOKEN, str(ctx.exception))
        https.assert_called_once_with("graph.instagram.com", timeout=30)
        https.return_value.close.assert_called_once()
        conn = https.return_value
        conn.request.side_effect = None
        conn.getresponse.return_value.status = 302
        conn.getresponse.return_value.read.return_value = b"{}"
        with self.assertRaises(InstagramError):
            self.client.account()
        self.assertEqual(https.call_count, 2)


if __name__ == "__main__":
    unittest.main()
