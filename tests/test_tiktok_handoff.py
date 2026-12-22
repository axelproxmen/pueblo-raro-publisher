import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from publisher.assets import stage
from publisher.tiktok_handoff import ApprovedTikTokAsset, STUDIO_URL, build_plan


class HandoffMetadataTest(unittest.TestCase):
    def test_empty_plan_fails(self):
        with self.assertRaisesRegex(ValueError, "al menos"):
            build_plan(".", "axel", [])

    def test_naive_timestamp_fails_before_accessing_asset(self):
        row = ApprovedTikTokAsset("abc", "a" * 64, "Descripción", "2027-01-05T17:00")
        with self.assertRaisesRegex(ValueError, "zona"):
            build_plan(".", "axel", [row])


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires FFmpeg")
class HandoffIntegrationTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.asset_ids = []
        for color in ("black", "blue"):
            path = self.root / f"{color}.mp4"
            subprocess.run([
                "ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                f"color=color={color}:size=90x160:rate=25",
                "-f", "lavfi", "-i", "anullsrc", "-t", "0.4",
                "-c:v", "libx264", "-c:a", "aac", str(path)
            ], check=True, timeout=20, capture_output=True)
            self.asset_ids.append(stage(self.root, "axel", path))

    def row(self, idx, job="reel-03", when="2027-01-05T17:00:00-03:00"):
        return ApprovedTikTokAsset(job, self.asset_ids[idx], "Guión\n #PuebloRaro", when)

    def cli(self, *rows):
        manifest = self.root / "approved.json"
        manifest.write_text(json.dumps([row.__dict__ for row in rows]), "utf-8")
        return subprocess.run(
            [sys.executable, "-m", "publisher.tiktok_handoff", "--root", str(self.root),
             "--tenant", "axel", str(manifest)],
            timeout=30, text=True, capture_output=True, check=True,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        )

    def test_cli_order_account_neutral_and_manual(self):
        plan = json.loads(self.cli(
            self.row(0, "later", "2027-01-05T17:00:00-03:00"),
            self.row(1, "earlier", "2027-01-05T19:30:00+00:00"),
        ).stdout)
        self.assertEqual(plan["state"], "manual_required")
        self.assertIs(plan["live"], False)
        self.assertEqual(plan["studio_url"], STUDIO_URL)
        self.assertEqual([item["job_id"] for item in plan["items"]], ["earlier", "later"])
        self.assertEqual(plan["items"][1]["requested_at_utc"], "2027-01-05T20:00:00+00:00")
        self.assertEqual(plan["items"][1]["caption"], self.row(0).caption)
        self.assertTrue(Path(plan["items"][0]["asset_path"]).is_file())

    def test_modified_asset_fails_even_if_still_an_mp4(self):
        path = self.root / "media" / "axel" / f"{self.asset_ids[0]}.mp4"
        shutil.copyfile(self.root / "blue.mp4", path)
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            build_plan(self.root, "axel", [self.row(0)])

    def test_duplicate_job_or_asset_fails(self):
        with self.assertRaisesRegex(ValueError, "duplicados"):
            build_plan(self.root, "axel", [self.row(0), self.row(1)])
        with self.assertRaisesRegex(ValueError, "duplicados"):
            build_plan(self.root, "axel", [self.row(0), self.row(0, "another")])

    def test_tenant_scope(self):
        with self.assertRaises(FileNotFoundError):
            build_plan(self.root, "another", [self.row(0)])
        with self.assertRaisesRegex(ValueError, "Perfil"):
            build_plan(self.root, "../axel", [self.row(0)])


if __name__ == "__main__":
    unittest.main()
