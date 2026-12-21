from datetime import datetime, timezone, timedelta
from pathlib import Path
import tempfile
import unittest

from publisher.assets import file_id
from publisher.instagram_cli import InstagramQueue, run_one

ID = "17841000000000001"


class Fake:
    def __init__(self, status='FINISHED', fail=False, account_id=ID):
        self.account_id, self.state, self.fail = account_id, status, fail
        self.publishes = 0
    def account(self):
        return {'id':self.account_id}
    def prepare(self, *args, **kwargs):
        return '123'
    def status(self, creation):
        return self.state
    def publish(self, container, **kwargs):
        self.publishes += 1
        if self.fail:
            raise TimeoutError()
        return '456'
    def inspect(self, mid):
        return {'id':mid,'media_product_type':'REELS','permalink':'https://www.instagram.com/reel/example/'}


class WorkerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.time = datetime.now(timezone.utc) + timedelta(hours=1)
        self.q = InstagramQueue(self.root)
        d=self.root/'media'/'test'; d.mkdir(parents=True)
        f=d/'temp.mp4';f.write_bytes(b'fixture')
        aid=file_id(f); f.rename(d/(aid+'.mp4'))
        self.job=self.q.create('test',asset_id=aid,title='Un Reel',description='Borrador',
                               channel_id=ID,publish_at=self.time.isoformat())
        self.staged = 0
    def stage(self,*args,**kwargs):
        self.staged+=1
        return 'https://bucket.example/reel'
    def process(self, provider, at):
        return run_one(self.q,self.root,'test',provider,self.stage,now=lambda:at,pause=lambda _:None)

    def test_only_after_approval_and_due(self):
        p=Fake()
        self.assertIsNone(self.process(p,self.time))
        self.q.approve('test',[self.job['id']])
        self.assertIsNone(self.process(p,self.time-timedelta(seconds=1)))
        self.assertEqual(self.staged,0)
        r=self.process(p,self.time)
        self.assertEqual(r['state'],'published')
        self.assertEqual(p.publishes,1)
        self.assertIsNone(self.process(p,self.time))

    def test_unknown_publish_is_not_retried(self):
        p=Fake(fail=True)
        self.q.approve('test',[self.job['id']])
        r=self.process(p,self.time)
        self.assertEqual(r['state'],'needs_review')
        self.assertIn('123',r['detail'])
        self.assertIsNone(self.process(p,self.time))
        self.assertEqual(p.publishes,1)

    def test_wrong_account_never_stages(self):
        self.q.approve('test',[self.job['id']])
        self.assertEqual(self.process(Fake(account_id='other'),self.time)['state'],'needs_review')
        self.assertEqual(self.staged,0)

    def test_old_job_is_not_published_late(self):
        self.q.approve('test',[self.job['id']])
        self.assertIsNone(self.process(Fake(),self.time+timedelta(minutes=16)))
        self.assertEqual(self.q.get('test',self.job['id'])['state'],'needs_review')
        self.assertEqual(self.staged,0)
