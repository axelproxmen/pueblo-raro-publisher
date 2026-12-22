from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import unittest
from unittest.mock import patch

from publisher import control
from publisher.api import make_server
from publisher.mcp_server import PublisherApi, PublisherApiError
from publisher.queue import QueueConflict


class CampaignTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.queues = control.queues(self.root)
        self.when = datetime.now(timezone.utc) + timedelta(hours=1)
        self.jobs = {}
        for p in control.NETWORKS:
            dest = "UC" + "x"*22 if p == "youtube" else "123"
            self.jobs[p] = [self.queues[p].create("owner", asset_id=str(i), channel_id=dest,
                             title="Test", description="", private=False,
                             publish_at=self.when.isoformat())["id"] for i in (1,2)]
        self.args = ("owner", self.queues, self.jobs)
        self.review = control.preview_campaign(*self.args)["review_id"]

    def test_changed_order_or_subset_fails(self):
        for change in ({"youtube": self.jobs["youtube"]},
                       self.jobs | {"instagram": self.jobs["instagram"][::-1]}):
            with self.assertRaises(QueueConflict):
                control.approve_campaign("owner", self.queues, change, self.review)
        for p in self.jobs:
            self.assertEqual({j["state"] for j in self.queues[p].list("owner")}, {"draft"})

    def test_cancel_one_stops_whole_approval(self):
        self.queues["facebook"].cancel("owner", self.jobs["facebook"][0])
        with self.assertRaises(QueueConflict):
            control.approve_campaign(*self.args, self.review)
        for p in self.jobs:
            self.assertNotIn("approved", [j["state"] for j in self.queues[p].list("owner")])

    def test_database_error_rolls_back_other_networks(self):
        import sqlite3
        with self.queues["facebook"]._write() as conn:
            conn.execute("""CREATE TRIGGER stop BEFORE UPDATE ON publisher_jobs
                            BEGIN SELECT RAISE(ABORT, 'simulated failure'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            control.approve_campaign(*self.args, self.review)
        for p in self.jobs:
            self.assertEqual({j["state"] for j in self.queues[p].list("owner")}, {"draft"})

    def test_racing_approvals(self):
        def attempt(_):
            try:
                control.approve_campaign(*self.args, self.review)
                return True
            except QueueConflict:
                return False
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum(pool.map(attempt, range(2))), 1)

    def test_selected_workers_cannot_claim_other_approvals(self):
        control.approve_campaign(*self.args, self.review)
        for p, ids in self.jobs.items():
            q = self.queues[p]
            with self.assertRaises(QueueConflict):
                q.restrict_to("owner", ids, "wrong")
            q.restrict_to("owner", [ids[1]])
            kw = {} if p == "youtube" else {"now": self.when}
            self.assertEqual(q.claim("owner", **kw)["id"], ids[1])
            self.assertIsNone(q.claim("owner", **kw))
            self.assertEqual(q.get("owner",ids[0])["state"], "approved")

    def test_scoped_dry_run_does_not_contact_account(self):
        from publisher import operator
        control.approve_campaign(*self.args, self.review)
        key = self.jobs["youtube"][1]
        args = ["operator", "--data", str(self.root), "--tenant", "owner", "work",
                "--platforms", "youtube", "--ids", key]
        with patch.object(sys, "argv", args), patch.object(operator, "detect") as detect, patch("builtins.print") as emit:
            self.assertEqual(operator.main(), 0)
            detect.assert_not_called()
            self.assertIn(key, str(emit.call_args))
            self.assertNotIn(self.jobs["youtube"][0], str(emit.call_args))

    def test_scoped_worker_exits_after_selected_jobs_with_fake_provider(self):
        from publisher import operator
        control.approve_campaign(*self.args, self.review)
        first, second = self.jobs["youtube"]
        args = ["operator", "--data", str(self.root), "--tenant", "owner", "work",
                "--platforms", "youtube", "--ids", second, "--watch", "--live"]
        def simulate(q, root, tenant, provider):
            job = q.claim(tenant)
            self.assertEqual(job["id"], second)
            return q.finish(tenant, second, "scheduled", remote_id="a"*11)
        with patch.object(sys, "argv", args), patch("builtins.print"), patch.object(
                operator, "detect", return_value=("UC"+"x"*22, None, simulate, None)):
            self.assertEqual(operator.main(), 0)
        self.assertEqual(self.queues["youtube"].get("owner", first)["state"], "approved")

    def test_permissions_and_replay(self):
        from threading import Thread
        with make_server(self.queues["youtube"], self.root, {"owner": "d"*36},
                         publisher_tokens={"owner": "p"*36}, port=0) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                base = f"http://127.0.0.1:{server.server_port}"
                args = ("/v2/campaign/approve", dict(jobs=self.jobs, review_id=self.review))
                with self.assertRaises(PublisherApiError):
                    PublisherApi(base, "d"*36).request(*args)
                author = PublisherApi(base, "p"*36)
                self.assertEqual(author.request(*args)["approved"], self.jobs)
                with self.assertRaises(PublisherApiError):
                    author.request(*args)
            finally:
                server.shutdown()
                thread.join()

    @unittest.skipUnless(sys.platform == "win32", "Windows desktop")
    def test_windows_panel_offline(self):
        from publisher import panel
        window = panel.tk.Tk()
        window.withdraw()
        self.addCleanup(window.destroy)
        with patch("publisher.panel.subprocess.Popen") as process:
            ui = panel.Panel(window, self.root, "owner")
            window.update_idletasks()
            ui.select_drafts()
            self.assertEqual(len(ui.table.selection()), 6)
            with patch.object(ui, "show") as show:
                ui.review()
                self.assertIn("YouTube", show.call_args.args[0])
                show.call_args.args[1]()
            with patch.object(panel.messagebox, "askyesno", return_value=False):
                ui.start()
            process.assert_not_called()
            self.assertTrue(all(row["state"] == "approved" for row in ui.rows.values()))
