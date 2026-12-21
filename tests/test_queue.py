from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from publisher.queue import Queue, QueueConflict


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.db = Path(self.directory.name) / "queue.sqlite"
        self.q = Queue(self.db)

    def create(self, tenant="creator", **params):
        opts = dict(asset_id="asset_1", title="Un corto", description="Un video", channel_id="UCExample")
        opts.update(params)
        return self.q.create(tenant, **opts)

    def test_private_approval_and_no_duplicate_retry(self):
        job = self.create()
        self.assertIs(job["private"], True)
        self.assertIsNone(self.q.claim("creator"))
        with self.assertRaises(QueueConflict):
            self.create()
        self.q.approve("creator", [job["id"]])
        with self.assertRaises(QueueConflict):
            self.q.approve("creator", [job["id"]])
        self.assertEqual(self.q.claim("creator")["id"], job["id"])
        self.assertIsNone(Queue(self.db).claim("creator"))
        self.assertEqual(self.q.finish("creator", job["id"], "uploaded_private", remote_id="abc")["remote_id"], "abc")
        with self.assertRaises(QueueConflict):
            self.q.finish("creator", job["id"], "uploaded_private", remote_id="abc")

    def test_tenant_authorization_and_batch_rollback(self):
        own = self.create()["id"]
        other = self.create("other")["id"]
        self.assertEqual([j["id"] for j in self.q.list("creator")], [own])
        for call in [lambda: self.q.get("creator", other), lambda: self.q.cancel("creator", other),
                     lambda: self.q.approve("creator", [own, other])]:
            with self.assertRaises(KeyError):
                call()
        self.assertEqual(self.q.get("creator", own)["state"], "draft")

    def test_schedule_needs_timezone_and_future_and_keeps_approval_state(self):
        when = (datetime.now(timezone(timedelta(hours=-3))) + timedelta(hours=2)).isoformat()
        for opts in [{"private": False}, {"publish_at": when}, {"private": False, "publish_at": "2000-01-01T00:00Z"},
                     {"private": False, "publish_at": "2099-01-01T00:01"}]:
            with self.assertRaises(ValueError):
                self.create(**opts)
        job = self.create(private=False, publish_at=when)
        self.assertTrue(job["publish_at"].endswith("+00:00"))
        self.q.approve("creator", [job["id"]])
        self.q.claim("creator")
        with self.assertRaises(QueueConflict):
            self.q.finish("creator", job["id"], "uploaded_private", remote_id="abc")
        self.assertEqual(self.q.finish("creator", job["id"], "scheduled", remote_id="abc")["state"], "scheduled")

    def test_expired_schedule_is_held_not_sent(self):
        base = datetime.now(timezone.utc)
        job = self.create(private=False, publish_at=(base + timedelta(hours=1)).isoformat())
        self.q.approve("creator", [job["id"]])
        with patch("publisher.queue._now", return_value=(base + timedelta(hours=2)).isoformat()):
            self.assertIsNone(self.q.claim("creator"))
        self.assertEqual(self.q.get("creator", job["id"])["state"], "needs_review")

    def test_concurrent_claim_does_not_duplicate(self):
        job = self.create()
        self.q.approve("creator", [job["id"]])
        with ThreadPoolExecutor(max_workers=10) as pool:
            claims = list(pool.map(lambda _: self.q.claim("creator"), range(10)))
        self.assertEqual([x["id"] for x in claims if x], [job["id"]])

    def test_cancel_transitions(self):
        job = self.create()
        self.q.approve("creator", [job["id"]])
        self.assertEqual(self.q.cancel("creator", job["id"])["state"], "cancelled")
        self.assertIsNone(self.q.claim("creator"))
        with self.assertRaises(QueueConflict):
            self.q.cancel("creator", job["id"])

    def test_validation_tenant_metadata_and_approval_size(self):
        for opts in [{"asset_id": "../mp4"}, {"channel_id": "UC Example"}, {"title": "A" * 101},
                     {"description": "é" * 2501}, {"title": "foo\nbar"}, {"private": "yes"}]:
            with self.assertRaises(ValueError):
                self.create(**opts)
        with self.assertRaises(ValueError):
            self.create("bad/tenant")
        job = self.create()
        with self.assertRaises(ValueError):
            self.q.approve("creator", [job["id"], job["id"]])


if __name__ == "__main__":
    unittest.main()
