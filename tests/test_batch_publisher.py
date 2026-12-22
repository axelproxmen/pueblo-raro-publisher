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
from unittest.mock import Mock

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from publisher.assets import stage
from publisher.control import numbered_manifest, preview, spaced_entries
from publisher.mcp_server import PublisherApi, PublisherApiError
from publisher.queue import QueueConflict
from publisher.service import make_queue
from publisher import control, operator, tiktok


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

    def test_bridge_to_four_offline_workers(self):
        root = self.root / "bridge"
        tenant = "owner"
        asset = stage(root, tenant, self.root / "1.mp4")
        numbered_manifest(root, tenant, [asset])
        due = (datetime.now(timezone.utc) + timedelta(hours=2)).replace(microsecond=0)
        destinations = {"youtube": "UC"+"A"*22, "instagram": "123", "facebook": "456", "tiktok_inbox": "creator"}

        async def run():
            params = StdioServerParameters(command=sys.executable, args=["-m", "publisher.bridge"],
                env={"PUBLISHER_DATA": str(root), "PUBLISHER_TENANT": tenant,
                     "PUBLISHER_ALLOW_REMOTE_APPROVAL": "1"})
            async with stdio_client(params) as (reader, writer):
                async with ClientSession(reader, writer) as session:
                    await session.initialize()
                    tools = {t.name for t in (await session.list_tools()).tools}
                    self.assertNotIn("approve_schedule", tools)
                    self.assertIn("prepare_tiktok_inbox", tools)

                    async def call(name, **args):
                        reply = await session.call_tool(name, args)
                        self.assertFalse(reply.isError, str(reply.content))
                        if reply.structuredContent is None:
                            return json.loads(reply.content[0].text)
                        return reply.structuredContent.get("result", reply.structuredContent)

                    self.assertEqual((await call("list_numbered_batch"))[0]["asset_id"], asset)
                    for network, dest in destinations.items():
                        if network == "tiktok_inbox":
                            draft = await call("prepare_tiktok_inbox", asset_id=asset, open_id=dest, title="Clip")
                        else:
                            draft = await call("create_draft", platform=network, destination_id=dest,
                                               asset_id=asset, title="Clip", private=False, publish_at=due.isoformat())
                        ids = [draft["id"]]
                        review = await call("preview_schedule", platform=network, job_ids=ids)
                        q = control.QUEUE_FACTORIES[network](root)
                        self.assertEqual(q.get(tenant, ids[0])["state"], "draft")
                        control.approve(tenant, network, q, ids, review["review_id"])
                        provider = Mock()
                        provider.account.return_value = provider.page.return_value = {"id": dest}
                        if network == "youtube":
                            provider.upload.return_value = "abc12345678"
                            provider.inspect.return_value = dict(channel_id=dest, privacy="private",
                                                                 publish_at=due.isoformat(), upload_status="uploaded")
                            result = operator.run_youtube(q, root, tenant, provider)
                            expected = "scheduled"
                        elif network == "facebook":
                            provider.upload_local.return_value = "11"
                            provider.inspect.return_value = {"published": True}
                            result = operator.run_facebook(q, root, tenant, provider, now=lambda: due)
                            expected = "published"
                        elif network == "instagram":
                            provider.prepare.return_value = "12"
                            provider.status.return_value = "FINISHED"
                            provider.publish.return_value = "13"
                            provider.inspect.return_value = dict(id="13", media_product_type="REELS",
                                                                 permalink="https://www.instagram.com/reel/test/")
                            result = operator.run_instagram(q, root, tenant, provider, Mock(), now=lambda: due)
                            expected = "published"
                        else:
                            provider.verify.return_value = dest
                            def transfer(stream, size, checkpoint):
                                checkpoint("v_inbox_file~v2.123")
                                return "SEND_TO_USER_INBOX"
                            provider.transfer.side_effect = transfer
                            result = tiktok.run_one(q, root, tenant, provider)
                            expected = "inbox_delivered"
                        self.assertEqual(result["state"], expected)
                        jobs = await call("list_platform_jobs", platform=network)
                        self.assertEqual(jobs[0]["state"], expected)
                        self.assertEqual(jobs[0]["remote_id"], result["remote_id"])
        asyncio.run(run())

    def test_reject_before_creating_unusable_drafts(self):
        queues = control.queues(self.root / "validation")
        for platform, dest, text, minutes in [
            ("instagram", "123", "#" * 31, 60),
            ("instagram", "123", "@" * 21, 60),
            ("youtube", "UC" + "A"*22, "test", 3),
        ]:
            start = (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat(timespec="minutes")
            rows = control.spaced_entries(self.ids, ["A","B"], ["ok",text], dest, start)
            with self.assertRaises(ValueError):
                control.prepare(self.root, "owner", platform, queues[platform], rows)
            self.assertEqual(queues[platform].list("owner"), [])

    def test_campaign_over_stdio(self):
        root = self.root / "campaign"
        assets = []
        for i in range(15):
            clip = self.root / f"campaign-{i}.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-i", self.root / "1.mp4",
                            "-c", "copy", "-metadata", f"title=Clip {i}", clip], check=True, timeout=15)
            assets.append(stage(root, "demo", clip))
        async def run():
            params = StdioServerParameters(command=sys.executable, args=["-m","publisher.bridge"],
                env={"PUBLISHER_DATA":str(root), "PUBLISHER_TENANT":"demo"})
            async with stdio_client(params) as (reader, writer):
                async with ClientSession(reader, writer) as session:
                    await session.initialize()
                    async def call(name, **args):
                        reply = await session.call_tool(name, args)
                        self.assertFalse(reply.isError, str(reply.content))
                        return reply.structuredContent or json.loads(reply.content[0].text)
                    args = dict(asset_ids=assets, titles=[f"Clip {i}" for i in range(15)], descriptions=["Test"]*15,
                                start="2099-01-01T23:45-03:00",
                                destinations={"youtube":"UC"+"A"*22, "instagram":"123","facebook":"456"})
                    result = await call("prepare_campaign", **args)
                    self.assertEqual(set(result), set(control.NETWORKS))
                    jobs = {p: result[p]["job_ids"] for p in result}
                    campaign = await call("preview_campaign", jobs=jobs)
                    self.assertEqual(sum(len(x["jobs"]) for x in campaign["plans"].values()), 45)
                    self.assertNotIn("approve_campaign", {t.name for t in (await session.list_tools()).tools})
                    status = await call("campaign_status", jobs=jobs)
                    for p in jobs:
                        self.assertEqual([r["state"] for r in status[p]], ["draft"]*15)
                        review = await call("preview_schedule", platform=p, job_ids=jobs[p])
                        self.assertEqual(review["jobs"][1]["publish_at_utc_minus_3"], "2099-01-02T00:15:00-03:00")
                    args["destinations"]["facebook"] = "789"
                    again = await call("prepare_campaign", **args)
                    self.assertEqual(again["youtube"]["state"], "unconfirmed")
                    self.assertEqual(again["facebook"]["state"], "draft")
                    self.assertEqual(len(make_queue(root).list("demo")), 15)
                    control.approve_campaign("demo", control.queues(root), jobs, campaign["review_id"])
                    status = await call("campaign_status", jobs=jobs)
                    for p in jobs:
                        self.assertEqual([r["state"] for r in status[p]], ["approved"]*15)
        asyncio.run(run())

    def test_explicit_approval_bridge(self):
        root = self.root / "approval"
        asset = stage(root, "demo", self.root / "1.mp4")
        async def run():
            params = StdioServerParameters(command=sys.executable,
                args=["-m", "publisher.bridge", "--allow-approval"],
                env={"PUBLISHER_DATA": str(root), "PUBLISHER_TENANT": "demo"})
            async with stdio_client(params) as (reader, writer):
                async with ClientSession(reader, writer) as session:
                    await session.initialize()
                    self.assertIn("approve_campaign", {t.name for t in (await session.list_tools()).tools})
                    queue = make_queue(root)
                    job = queue.create("demo", asset_id=asset, channel_id="UC"+"a"*22,
                                       title="Private", description="")
                    selected = {"youtube": [job["id"]]}
                    view = await session.call_tool("preview_campaign", {"jobs": selected})
                    self.assertFalse(view.isError)
                    plan = view.structuredContent or json.loads(view.content[0].text)
                    approval = await session.call_tool("approve_campaign",
                        {"jobs": selected, "review_id": plan["review_id"]})
                    self.assertFalse(approval.isError)
                    self.assertEqual(queue.get("demo", job["id"])["state"], "approved")
                    result = await session.call_tool("prepare_tiktok_inbox",
                        {"asset_id": asset, "open_id": "creator", "title": "Clip"})
                    self.assertFalse(result.isError)
                    queue = tiktok.InboxQueue(root)
                    key = queue.list("demo")[0]["id"]
                    args = {"platform":"tiktok_inbox", "job_ids":[key]}
                    preview = await session.call_tool("preview_schedule", args)
                    review = preview.structuredContent or json.loads(preview.content[0].text)
                    bad = await session.call_tool("approve_schedule", dict(args, review_id="0"*64))
                    self.assertTrue(bad.isError)
                    self.assertEqual(queue.get("demo", key)["state"], "draft")
                    good = await session.call_tool("approve_schedule", dict(args, review_id=review["review_id"]))
                    self.assertFalse(good.isError)
                    self.assertEqual(queue.get("demo", key)["state"], "approved")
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
