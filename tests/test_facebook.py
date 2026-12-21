import http.client
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from publisher.facebook import FacebookError, FacebookPublisher


TOKEN = "mock-secret"
PAGE = {"id": "123", "name": "Pueblo Raro", "category": "Entertainment"}
START = {"video_id": "321", "upload_url": "https://rupload.facebook.com/video-upload/v27.0/321"}


class Wire:
    def __init__(self, *responses):
        self.responses = iter(responses)
        self.calls = []

    def connect(self, host, *, timeout):
        wire = self

        class Connection:
            def request(self, method, path, *, headers, body):
                self.response = next(wire.responses)
                wire.calls.append((host, method, path, headers, body.read() if hasattr(body, "read") else body))
                if isinstance(self.response, Exception):
                    raise self.response

            def getresponse(self):
                code, payload = self.response

                class Response:
                    status = code

                    def read(self, size):
                        return json.dumps(payload).encode()[:size]

                return Response()

            def close(self):
                pass

        return Connection()


class FacebookTests(unittest.TestCase):
    def setUp(self):
        self.publisher = FacebookPublisher(TOKEN)

    def sample(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = Path(temp.name) / "test.mp4"
        path.write_bytes(b"sample")
        return path

    def use(self, *responses):
        wire = Wire(*responses)
        mock = patch.object(http.client, "HTTPSConnection", side_effect=wire.connect)
        mock.start()
        self.addCleanup(mock.stop)
        return wire

    def test_upload_streams_file_without_publishing(self):
        wire = self.use((200, PAGE), (200, START), (200, {"success": True}))
        self.assertEqual(self.publisher.upload_local(self.sample(), page_id="123"), "321")
        self.assertEqual(len(wire.calls), 3)
        graph1, graph2, upload = wire.calls
        self.assertEqual(graph1[:2], ("graph.facebook.com", "GET"))
        self.assertEqual(graph2[:3], ("graph.facebook.com", "POST", "/v27.0/me/video_reels"))
        self.assertEqual(parse_qs(graph2[4].decode()), {"upload_phase": ["start"]})
        self.assertEqual(upload[:3], ("rupload.facebook.com", "POST", "/video-upload/v27.0/321"))
        self.assertEqual(upload[4], b"sample")
        for key, value in {"Authorization": "OAuth " + TOKEN, "file_size": "6",
                           "Content-Length": "6", "offset": "0"}.items():
            self.assertEqual(upload[3][key], value)
        self.assertTrue(all(TOKEN not in call[2] for call in wire.calls))

    def test_wrong_page_never_starts_upload(self):
        wire = self.use((200, {**PAGE, "id": "124"}))
        with self.assertRaises(FacebookError):
            self.publisher.upload_local(self.sample(), page_id="123")
        self.assertEqual(len(wire.calls), 1)

    def test_bad_upload_url_never_reached_and_retains_id(self):
        wire = self.use((200, PAGE), (200, {**START, "upload_url": START["upload_url"] + "0"}))
        with self.assertRaises(FacebookError) as ctx:
            self.publisher.upload_local(self.sample(), page_id="123")
        self.assertEqual(ctx.exception.video_id, "321")
        self.assertEqual(len(wire.calls), 2)

    def test_ambiguous_upload_error_keeps_id_and_does_not_retry(self):
        wire = self.use((200, PAGE), (200, START), OSError(TOKEN))
        with self.assertRaises(FacebookError) as ctx:
            self.publisher.upload_local(self.sample(), page_id="123")
        self.assertEqual(ctx.exception.video_id, "321")
        self.assertNotIn(TOKEN, str(ctx.exception))
        self.assertEqual(len(wire.calls), 3)

    def test_finish_single_post(self):
        wire = self.use((200, PAGE), (200, {"success": True}))
        self.assertIsNone(self.publisher.finish("321", page_id="123", title="Acá", description="Reel ☀"))
        self.assertEqual(len(wire.calls), 2)
        self.assertEqual(parse_qs(wire.calls[1][4].decode()), {
            "upload_phase": ["finish"], "video_id": ["321"], "video_state": ["PUBLISHED"],
            "title": ["Acá"], "description": ["Reel ☀"],
        })

    def test_finish_uncertain_retains_id_and_does_not_retry(self):
        wire = self.use((200, PAGE), OSError(TOKEN))
        with self.assertRaises(FacebookError) as ctx:
            self.publisher.finish("321", page_id="123", title="Acá", description="")
        self.assertEqual(ctx.exception.video_id, "321")
        self.assertNotIn(TOKEN, str(ctx.exception))
        self.assertEqual(len(wire.calls), 2)

    def test_inspect_confirms_published_only_with_owner_status(self):
        wire = self.use((200, PAGE), (200, {"id": "321", "from": {"id": "123"},
              "status": {"video_status": "ready", "publishing_phase": {"status": "complete"}},
              "permalink_url": "/reel/321"}))
        actual = self.publisher.inspect("321", page_id="123")
        self.assertEqual(actual, {"id": "321", "page_id": "123", "published": True,
              "video_status": "ready", "publishing_status": "complete",
              "permalink": "https://www.facebook.com/reel/321"})
        self.assertEqual(parse_qs(urlsplit(wire.calls[-1][2]).query)["fields"],
                         ["id,from,status,permalink_url"])

    def test_inspect_refuses_wrong_owner(self):
        self.use((200, PAGE), (200, {"id": "321", "from": {"id": "124"},
                 "status": {"video_status": "ready", "publishing_phase": {"status": "complete"}}}))
        with self.assertRaises(FacebookError) as ctx:
            self.publisher.inspect("321", page_id="123")
        self.assertEqual(ctx.exception.video_id, "321")

    def test_inspect_processing_not_published(self):
        self.use((200, PAGE), (200, {"id": "321", "from": {"id": "123"},
                 "status": {"video_status": "processing", "publishing_phase": {"status": "not_started"}},
                 "permalink_url": "/reel/321"}))
        result = self.publisher.inspect("321", page_id="123")
        self.assertEqual(result["publishing_status"], "not_started")
        self.assertFalse(result["published"])
        self.assertIsNone(result["permalink"])

    def test_inspect_optional_fields_fall_back_safely(self):
        wire = self.use((200, PAGE), (400, {"error": {"code": 100}}),
                        (400, {"error": {"code": 100}}), (200, {"id": "321", "status": {
                            "video_status": "ready", "publishing_phase": {"status": "complete"}}}))
        result = self.publisher.inspect("321", page_id="123")
        self.assertFalse(result["published"])
        self.assertIsNone(result["page_id"])
        self.assertTrue(all(call[1] == "GET" for call in wire.calls))

    def test_inspect_does_not_return_unsafe_permalink(self):
        self.use((200, PAGE), (200, {"id": "321", "from": {"id": "123"},
                 "status": {"video_status": "ready", "publishing_phase": {"status": "complete"}},
                 "permalink_url": "https://facebook.com.example/reel/321"}))
        result = self.publisher.inspect("321", page_id="123")
        self.assertTrue(result["published"])
        self.assertIsNone(result["permalink"])
