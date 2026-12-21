from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest

from publisher.assets import file_id
from publisher.facebook_cli import FacebookQueue,run_one
from publisher.instagram_cli import InstagramQueue


class FB:
    page_id='478302718111'
    uploaded=0
    sent=0
    def page(self):
        return {'id':self.page_id}
    def upload_local(self,path,**kwargs):
        self.uploaded+=1
        return '456'
    def finish(self,id,**kwargs):
        self.sent+=1
    def inspect(self,id,**kwargs):
        return {'published': True,'permalink':'https://www.facebook.com/reel/456'}


class WorkerTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root=Path(t.name)
        self.now=datetime.now(timezone.utc)+timedelta(minutes=30)
        self.queue=FacebookQueue(self.root)
        d=self.root/'media'/'demo';d.mkdir(parents=True)
        f=d/'frame.mp4';f.write_bytes(b'mock')
        sha=file_id(f);f.rename(d/(sha+'.mp4'))
        self.job=self.queue.create('demo',asset_id=sha,title='Short',description='Test',channel_id=FB.page_id,publish_at=self.now.isoformat())
    def run_job(self,fb,now=None,validate=None):
        return run_one(self.queue,self.root,'demo',fb,now=lambda:now or self.now,pause=lambda _:None,validate=validate or (lambda _:None))

    def test_publish_requires_due_time_and_approval_and_does_not_affect_instagram(self):
        mock=FB()
        self.assertEqual(InstagramQueue(self.root).list('demo'),[])
        self.assertIsNone(self.run_job(mock))
        self.queue.approve('demo',[self.job['id']])
        self.assertIsNone(self.run_job(mock,self.now-timedelta(seconds=1)))
        self.assertEqual(mock.uploaded,0)
        post=self.run_job(mock)
        self.assertEqual(post['state'],'published')
        self.assertEqual(post['remote_id'],'456')
        self.assertEqual(mock.sent,1)
        self.assertIsNone(self.run_job(mock))

    def test_wrong_page_does_not_upload(self):
        mock=FB(); mock.page_id='123'
        self.queue.approve('demo',[self.job['id']])
        self.assertEqual(self.run_job(mock)['state'],'needs_review')
        self.assertEqual(mock.uploaded,0)

    def test_unconfirmed_finish_is_not_repeated(self):
        mock=FB();mock.inspect=lambda *args,**kwargs:{'published':False}
        self.queue.approve('demo',[self.job['id']])
        job=self.run_job(mock)
        self.assertEqual((job['state'],job['remote_id']),('needs_review','456'))
        self.assertIsNone(self.run_job(mock))
        self.assertEqual(mock.sent,1)
