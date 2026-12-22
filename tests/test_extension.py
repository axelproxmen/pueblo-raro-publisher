import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from mcp.shared.memory import create_connected_server_and_client_session

from publisher import control
from publisher.extension import Native, build_extension
from publisher.queue import QueueConflict


class NativeTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.native = Native(Path(directory.name), "fixture")
        self.channel = "UC" + "a"*22
        self.queue = self.native.queues["youtube"]
        self.job = self.queue.create("fixture", asset_id="a"*64, title="Test",
                                     description="", channel_id=self.channel)
        self.jobs = {"youtube": [self.job["id"]]}
        self.review = control.preview_campaign("fixture", self.native.queues, self.jobs)["review_id"]

    def test_missing_preview_or_changed_channel_cannot_dispatch(self):
        with patch.object(self.native, "command") as launch:
            with self.assertRaises(ValueError):
                self.native.publish(self.jobs, self.review)
            self.native.reviewed.add(self.review)
            with patch.object(self.native, "verify", return_value="UC"+"b"*22):
                with self.assertRaises(ValueError):
                    self.native.publish(self.jobs, self.review)
            launch.assert_not_called()
        self.assertEqual(self.queue.get("fixture", self.job["id"])["state"], "draft")

    def test_one_dispatch_only_exact_ids(self):
        self.native.reviewed.add(self.review)
        with patch.object(self.native, "verify", return_value=self.channel), \
             patch.object(self.native, "command", return_value="worker_started") as dispatch:
            self.native.publish(self.jobs, self.review)
            with self.assertRaises((ValueError, QueueConflict)):
                self.native.publish(self.jobs, self.review)
            dispatch.assert_called_once_with("youtube", "work", "--platforms", "youtube", "--ids",
                                             self.job["id"], "--watch", "--live", live=True)

    def test_connection_checks_meta_id_before_saving(self):
        with patch("publisher.extension.select", return_value="fake.json"), \
             patch("publisher.extension.meta_login.login", return_value=[("456","Test","test-token")]), \
             patch.object(self.native, "verify", return_value="456") as verify, \
             patch("publisher.extension.credential") as save:
            self.assertFalse(self.native.connect("facebook","123"))
            verify.assert_not_called()
            save.assert_not_called()
            self.assertTrue(self.native.connect("facebook","456"))
            self.assertEqual(json.loads(save.call_args.kwargs["save"])["PUBLISHER_FB_PAGE_ID"], "456")

    def test_extension_discovery_and_read_only_preview(self):
        async def run():
            async with create_connected_server_and_client_session(build_extension(self.native)) as session:
                tools = {x.name:x for x in (await session.list_tools()).tools}
                self.assertTrue(tools["publish_campaign"].annotations.destructiveHint)
                self.assertTrue(tools["list_numbered_batch"].annotations.readOnlyHint)
                self.assertNotIn("request_setup", tools)
                result = await session.call_tool("preview_campaign", {"jobs":self.jobs})
                self.assertFalse(result.isError)
                self.assertIn(self.review, self.native.reviewed)
                self.assertEqual(self.queue.get("fixture", self.job["id"])["state"], "draft")
        asyncio.run(run())

    def test_native_manifest(self):
        base = Path(__file__).resolve().parents[1]
        market = json.loads((base/".agents/plugins/marketplace.json").read_text(encoding="utf-8"))
        folder = base/market["plugins"][0]["source"]["path"]
        manifest = json.loads((folder/".codex-plugin/plugin.json").read_text(encoding="utf-8"))
        self.assertTrue((folder/manifest["skills"]/"pueblo-raro/SKILL.md").is_file())
        mcp = json.loads((folder/manifest["mcpServers"]).read_text(encoding="utf-8"))
        cfg = mcp["mcpServers"]["pueblo_raro_local"]
        self.assertEqual(cfg["args"][-1], "publisher.extension")
        self.assertEqual(cfg["tools"]["publish_campaign"]["approval_mode"], "prompt")
