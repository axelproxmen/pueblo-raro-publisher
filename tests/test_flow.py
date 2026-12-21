import os
import subprocess
import sys
from pathlib import Path
import tempfile
import unittest

from publisher.assets import file_id, asset_path
from publisher.service import make_queue, run_one

CHANNEL = 'UC' + 'a' * 22
VIDEO = 'abcdefg1234'


class StubYouTube:
    def __init__(self, fail=False):
        self.sent = 0
        self.fail = fail
    def upload(self, path, **options):
        self.sent += 1
        if self.fail:
            raise TimeoutError('unknown')
        self.path = path
        self.options = options
        return VIDEO
    def inspect(self, _):
        return {'channel_id': CHANNEL, 'privacy': 'private', 'publish_at': self.options['publish_at'],
                'upload_status': 'uploaded', 'processing_status': 'processing'}


class FlowTests(unittest.TestCase):
    def test_cli_defaults_and_private_worker(self):
        with tempfile.TemporaryDirectory() as temp:
            data = Path(temp)
            copied = data/'media'/'demo'
            copied.mkdir(parents=True)
            asset = copied/'clip.mp4'
            asset.write_bytes(b'Only used by the simulated adapter')
            aid = file_id(asset)
            asset.rename(copied/(aid+'.mp4'))
            queue = make_queue(data)
            job = queue.create('demo', asset_id=aid, title='Test', description='', channel_id=CHANNEL)
            provider = StubYouTube()
            self.assertIsNone(run_one(queue, data, 'demo', provider))
            self.assertEqual(provider.sent, 0)
            queue.approve('demo', [job['id']])
            dry = subprocess.run([sys.executable, '-m', 'publisher', '--data', temp, 'work'],
                                 capture_output=True, check=True, text=True)
            self.assertIn('"live": false', dry.stdout)
            self.assertEqual(queue.get('demo', job['id'])['state'], 'approved')
            sent = run_one(queue, data, 'demo', provider)
            self.assertEqual((sent['state'], sent['remote_id']), ('uploaded_private', VIDEO))
            self.assertIsNone(provider.options['publish_at'])
            self.assertIsNone(run_one(queue, data, 'demo', provider))
            self.assertEqual(provider.sent, 1)

    def test_uncertain_upload_does_not_retry(self):
        with tempfile.TemporaryDirectory() as temp:
            data = Path(temp); directory = data/'media'/'demo'; directory.mkdir(parents=True)
            p = directory/'x.mp4'; p.write_bytes(b'fixture')
            aid = file_id(p); p.rename(directory/(aid+'.mp4'))
            q = make_queue(data)
            j = q.create('demo', asset_id=aid, title='Test', description='', channel_id=CHANNEL)
            q.approve('demo', [j['id']])
            provider = StubYouTube(fail=True)
            self.assertEqual(run_one(q, data, 'demo', provider)['state'], 'needs_review')
            self.assertIsNone(run_one(q, data, 'demo', provider))
            self.assertEqual(provider.sent, 1)

    def test_media_never_resolves_other_tenant_or_traversal(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(ValueError):
                asset_path(temp, '../secret', 'a'*64)
            with self.assertRaises(ValueError):
                asset_path(temp, 'demo', '../secret')
            with self.assertRaises(FileNotFoundError):
                asset_path(temp, 'other', 'a'*64)
