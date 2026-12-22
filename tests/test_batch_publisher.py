from datetime import datetime, timedelta, timezone
from pathlib import Path
import asyncio
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from publisher.assets import stage
from publisher.control import numbered_manifest, preview, spaced_entries
from publisher.mcp_server import PublisherApi, PublisherApiError
from publisher.queue import QueueConflict
from publisher.service import make_queue


class BatchFlow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.root = Path(cls.tmp.name)
        cls.ids=[]
        for n,c in enumerate(("red","blue"),1):
            source=cls.root/f"{n}.mp4"
            subprocess.run(["ffmpeg","-nostdin","-v","error","-f","lavfi","-i",f"color={c}:s=540x960:r=24",
                            "-f","lavfi","-i","anullsrc=r=48000:cl=mono","-t","4.2","-threads","2",
                            "-c:v","libx264","-preset","ultrafast","-c:a","aac",source],check=True,timeout=30)
            cls.ids.append(stage(cls.root,"owner",source))
        numbered_manifest(cls.root,"owner",cls.ids)
        with socket.socket() as s:
            s.bind(("127.0.0.1",0))
            port=s.getsockname()[1]
        cls.base=f"http://127.0.0.1:{port}"
        cls.draft="d"*40
        cls.publisher="p"*40
        env={**os.environ,"PUBLISHER_TENANT_TOKENS":json.dumps({"owner":cls.draft,"other":"o"*40}),
             "PUBLISHER_PUBLISH_TOKENS":json.dumps({"owner":cls.publisher}),
             "PUBLISHER_ALLOW_REMOTE_APPROVAL":"1"}
        cls.proc=subprocess.Popen([sys.executable,"-m","publisher","--data",str(cls.root),"serve","--port",str(port)],
                                  env=env,stderr=subprocess.DEVNULL,stdout=subprocess.DEVNULL)
        def stop():
            cls.proc.terminate()
            cls.proc.wait(timeout=5)
        cls.addClassCleanup(stop)
        cls.api=PublisherApi(cls.base,cls.draft)
        cls.author=PublisherApi(cls.base,cls.publisher)
        for _ in range(60):
            try:
                cls.api._get("/v2/platforms")
                break
            except PublisherApiError:
                time.sleep(.03)
        else:
            raise RuntimeError("local API did not start")

    def test_three_networks_through_installed_mcp_entrypoint(self):
        async def run():
            p=StdioServerParameters(command=sys.executable,args=["-m","publisher.mcp_server"],env={
                "PUBLISHER_API_URL":self.base,"PUBLISHER_API_TOKEN":self.publisher,
                "PUBLISHER_ALLOW_REMOTE_APPROVAL":"1"})
            async with stdio_client(p) as (i,o):
                async with ClientSession(i,o) as session:
                    await session.initialize()
                    tools={x.name:x for x in (await session.list_tools()).tools}
                    self.assertTrue(tools["approve_schedule"].annotations.destructiveHint)
                    async def call(tool,args):
                        r=await session.call_tool(tool,args)
                        self.assertFalse(r.isError, str(r.content))
                        z=r.structuredContent
                        if z is None:
                            values=[json.loads(v.text) for v in r.content]
                            return values[0] if len(values)==1 else values
                        return z.get("result",z)
                    m=await call("list_numbered_batch",{})
                    self.assertEqual(m,[{"number":1,"asset_id":self.ids[0]},{"number":2,"asset_id":self.ids[1]}])
                    statuses=await call("platform_status",{})
                    self.assertEqual(statuses["tiktok"]["mode"],"manual")
                    expected=(datetime.now(timezone.utc)+timedelta(hours=2)).isoformat(timespec="minutes")
                    for platform,dest in [("youtube","UC"+"A"*22),("instagram","124"),("facebook","125")]:
                        args=dict(platform=platform,asset_ids=self.ids,titles=["Uno","Dos"],
                                  descriptions=["A","B"],destination_id=dest,start=expected)
                        drafts=await call("create_batch_drafts",args)
                        self.assertEqual([x["state"] for x in drafts],["draft","draft"])
                        j=[x["id"] for x in drafts]
                        v=await call("preview_schedule",{"platform":platform,"job_ids":j})
                        t0,t1=(datetime.fromisoformat(row["publish_at"]) for row in v["jobs"])
                        self.assertEqual(t1-t0,timedelta(minutes=30))
                        with self.assertRaises(PublisherApiError):
                            self.api.request("/v2/"+platform+"/approve",{"job_ids":j,"review_id":v["review_id"]})
                        with self.assertRaises(PublisherApiError):
                            self.author.request("/v2/"+platform+"/approve",{"job_ids":j[::-1],"review_id":v["review_id"]})
                        approved=await call("approve_schedule",{"platform":platform,"job_ids":j,"review_id":v["review_id"]})
                        self.assertEqual([x["state"] for x in approved],["approved","approved"])
                        self.assertTrue(all(x.get("remote_id") is None for x in approved))
                        self.assertEqual(PublisherApi(self.base,"o"*40)._get("/v2/"+platform+"/jobs"),[])
            return None
        asyncio.run(run())

    def test_invalid_interval_or_mixed_batch_rolls_back(self):
        expected=(datetime.now(timezone.utc)+timedelta(hours=3)).isoformat(timespec="minutes")
        with self.assertRaises(ValueError):
            spaced_entries(self.ids,["Uno","Dos"],["A","B"],"owner",expected,True)
        queue=make_queue(self.root/"atomic")
        entries=spaced_entries(self.ids,["Uno","Dos"],["A","B"],"owner",expected)
        with self.assertRaises(QueueConflict):
            queue.create_many("owner",[entries[0],entries[0]])
        self.assertEqual(queue.list("owner"),[])
        rows=queue.create_many("owner",entries)
        self.assertEqual(len(rows),2)
        with self.assertRaises(KeyError):
            preview("other","youtube",queue,[rows[0]["id"]])
