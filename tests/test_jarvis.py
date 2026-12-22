import asyncio
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import unittest
from unittest.mock import Mock, patch

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from publisher import control, meta_login
from publisher.jarvis import Session
from publisher.queue import QueueConflict


class JarvisTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.panel = Mock(root=Path(tmp.name), tenant="owner", busy=set(), outcomes={},
                          verified={"youtube": "UC"+"a"*22, "instagram": "123", "facebook": "456"})
        self.panel.queues = control.queues(tmp.name)
        self.session = Session(self.panel, control.NETWORKS)
        self.jobs = {}
        for p in control.NETWORKS:
            key = self.panel.queues[p].create("owner", asset_id="a"*64, title="Clip",
                description="", channel_id=self.panel.verified[p], private=False,
                publish_at="2099-01-01T20:00Z")["id"]
            self.jobs[p] = [key]
        plan = control.preview_campaign("owner", self.panel.queues, self.jobs)
        self.data = dict(jobs=self.jobs, review_id=plan["review_id"])
        env = patch.dict(os.environ, {"PUBLISHER_IG_S3_BUCKET": "test-private-bucket"})
        env.start()
        self.addCleanup(env.stop)

    def test_unverified_or_disabled_never_launches(self):
        disabled = Session(self.panel, ["youtube"])
        with self.assertRaises(ValueError):
            disabled.handle("publish", self.data)
        self.panel.verified.pop("facebook")
        with self.assertRaises(QueueConflict):
            self.session.handle("publish", self.data)
        for p in self.jobs:
            self.assertEqual(self.panel.queues[p].list("owner")[0]["state"], "draft")
        self.panel.launch_jobs.assert_not_called()

    def test_wrong_revision_and_busy_network(self):
        with self.assertRaises(QueueConflict):
            self.session.handle("publish", self.data | {"review_id":"0"*64})
        self.panel.busy.add("youtube")
        with self.assertRaises(QueueConflict):
            self.session.handle("publish", self.data)
        self.panel.launch_jobs.assert_not_called()

    def test_missing_storage_blocks_approval(self):
        with patch.dict(os.environ, {"PUBLISHER_IG_S3_BUCKET":""}), self.assertRaises(ValueError):
            self.session.handle("publish", self.data)
        self.panel.launch_jobs.assert_not_called()

    def test_no_setup_with_paths_or_tokens(self):
        for data in ({"task":"C:/file"}, {"task":"youtube","token":"private"}):
            with self.assertRaises(ValueError):
                self.session.handle("setup", data)
        self.panel.window.after.assert_not_called()

    def test_closed_or_different_profile(self):
        with self.assertRaises(ValueError):
            self.session.invoke("other", "publish", self.data)
        self.session.stop()
        with self.assertRaises(ValueError):
            self.session.invoke("owner", "publish", self.data)
        self.panel.launch_jobs.assert_not_called()

    def test_desktop_stdio_roundtrip_and_single_dispatch(self):
        async def run():
            loop = asyncio.get_running_loop()
            self.panel.window.after.side_effect = lambda ms, fn: loop.call_later(ms/1000, fn)
            self.panel.launch_jobs.side_effect = lambda jobs: self.panel.outcomes.update(
                {name:"worker_started" for name in jobs})
            with patch("publisher.connect.client_config", return_value=("fake", "tunnel_test")), \
                 patch("publisher.jarvis.subprocess.Popen") as launch:
                launch.return_value.poll.return_value = None
                self.session.start("sk-test")
                env = launch.call_args.kwargs["env"].copy()
            try:
                self.assertNotIn("PUBLISHER_IG_S3_BUCKET", env)
                env.pop("CONTROL_PLANE_API_KEY")
                server = StdioServerParameters(command=sys.executable, args=["-m","publisher.mcp_server"], env=env)
                async with stdio_client(server) as (reader, writer):
                    async with ClientSession(reader,writer) as mcp:
                        await mcp.initialize()
                        async def call(name, args):
                            result = await mcp.call_tool(name, args)
                            self.assertFalse(result.isError, str(result.content))
                            return result.structuredContent or json.loads(result.content[0].text)
                        status = await call("jarvis_status", {})
                        self.assertEqual(status["facebook"]["destination_id"], "456")
                        self.assertEqual((await call("request_setup", {"task":"folder"}))["state"], "requested")
                        review = await call("preview_campaign", {"jobs":self.jobs})
                        self.assertEqual(review["review_id"], self.data["review_id"])
                        result = await call("publish_campaign", self.data)
                        self.assertEqual(result["approved"], self.jobs)
                        self.assertEqual(set(result["dispatch"].values()), {"worker_started"})
                        self.assertTrue((await mcp.call_tool("publish_campaign", self.data)).isError)
                        await call("refresh_campaign", {"jobs":self.jobs})
                        self.panel.lookup.assert_called_once_with(self.jobs)
                        self.panel.launch_jobs.assert_called_once_with(self.jobs)
                        self.panel.request_setup.assert_called_once_with("folder")
            finally:
                self.session.stop()
        asyncio.run(run())


class MetaLoginTests(unittest.TestCase):
    config = dict(client_id="123", client_secret="private", redirect_uri="https://localhost:9443/oauth/instagram")

    @unittest.skipUnless(sys.platform == "win32", "Windows browser callback")
    def test_tls_loopback_with_simulated_browser(self):
        from datetime import datetime, timedelta, timezone
        import http.client
        import socket
        import ssl
        from threading import Thread
        from urllib.parse import parse_qs, urlsplit
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.x509.oid import NameOID
        private = ec.generate_private_key(ec.SECP256R1())
        subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
        now = datetime.now(timezone.utc)
        cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject)
                .public_key(private.public_key()).serial_number(1)
                .not_valid_before(now-timedelta(minutes=1)).not_valid_after(now+timedelta(hours=1))
                .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), False)
                .sign(private, hashes.SHA256()))
        with TemporaryDirectory() as temp:
            crt, key = Path(temp)/"test.pem", Path(temp)/"test.key"
            crt.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
            key.write_bytes(private.private_bytes(serialization.Encoding.PEM,
                            serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
            with socket.socket() as sock:
                sock.bind(("127.0.0.1",0))
                port = sock.getsockname()[1]
            cfg = dict(self.config, certificate=str(crt), private_key=str(key),
                       redirect_uri=f"https://localhost:{port}/oauth/instagram")
            responses = []
            def open_browser(url):
                state = parse_qs(urlsplit(url).query)["state"][0]
                def send():
                    for value in ("wrong", state):
                        conn = http.client.HTTPSConnection("localhost", port, timeout=4,
                            context=ssl.create_default_context(cafile=str(crt)))
                        conn.request("GET", "/oauth/instagram?code=fake&state="+value)
                        response = conn.getresponse()
                        responses.append(response.status)
                        response.read()
                        conn.close()
                self.worker = Thread(target=send)
                self.worker.start()
                return True
            with patch("publisher.meta_login.webbrowser.open", side_effect=open_browser):
                self.assertEqual(meta_login.browser_code("instagram", cfg), "fake")
            self.worker.join(timeout=5)
            self.assertEqual(responses, [400,200])

    def test_authorization_keeps_secret_local(self):
        for name in ("instagram", "facebook"):
            url = meta_login.authorization(name, "123", "https://localhost/oauth/"+name, "state123")
            self.assertNotIn("client_secret", url)
            self.assertIn("state=state123", url)
            self.assertIn("pages_manage_posts" if name == "facebook" else "instagram_business_content_publish", url)

    def test_callback_rejects_cross_login_and_wrong_state(self):
        callback = meta_login.parse_callback
        for target in ("/fb?state=ok&code=test", "/ig?state=no&code=test", "/ig?code=x",
                       "/ig?state=ok&code=x&code=y", "/ig?state=ok&state=no&code=x"):
            with self.assertRaises(ValueError):
                callback(target,"/ig","ok")
        self.assertIsNone(callback("/ig?state=ok&error=denied","/ig","ok"))
        self.assertEqual(callback("/ig?state=ok&code=test","/ig","ok"),"test")

    @patch("publisher.meta_login.InstagramPublisher")
    @patch("publisher.meta_login.request")
    def test_instagram_exchange_and_identity(self, request, client):
        request.side_effect = [{"data":[{"access_token":"short","permissions":",".join(meta_login.OAUTH_SCOPES)}]},
                               {"access_token":"long"}]
        client.return_value.account.return_value = {"id":"222","username":"demo"}
        self.assertEqual(meta_login.exchange("instagram",self.config,"code"),[("222","demo","long")])
        client.assert_called_once_with("long")
        self.assertEqual([c.args[0] for c in request.call_args_list], ["api.instagram.com","graph.instagram.com"])

    @patch("publisher.meta_login.request")
    def test_facebook_selects_only_creator_pages(self, request):
        request.side_effect = [{"access_token":"user"},
            {"data":[dict(permission=s,status="granted") for s in meta_login.FB_SCOPES]},
            {"data":[dict(id="1",name="Page",tasks=["CREATE_CONTENT"],access_token="page"),
                     dict(id="2",name="Other",tasks=[],access_token="other")]}]
        self.assertEqual(meta_login.exchange("facebook",self.config,"code"),[("1","Page","page")])

    @patch("publisher.meta_login.request")
    def test_permission_denied(self, request):
        request.return_value = {"access_token":"short","permissions":"instagram_business_basic"}
        with self.assertRaises(ValueError):
            meta_login.exchange("instagram",self.config,"code")
        request.assert_called_once()
