import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import sys
import unittest

try:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    from mcp.shared.memory import create_connected_server_and_client_session
    from publisher.mcp_server import PublisherApi, PublisherApiError, build_server
except ModuleNotFoundError as exc:
    if exc.name != "mcp":
        raise
    raise unittest.SkipTest("Install optional dependency mcp to test the MCP adapter.") from None


class _TestHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.server.requests.append((self.path, self.headers.get("Authorization")))
        if self.path == "/v1/jobs":
            self.reply({"jobs": [
                {"id": "job-123", "title": "Una prueba", "state": "draft", "private": True,
                 "token": "NEVER_RETURN_TOKEN", "detail": "NEVER_RETURN_PRIVATE_DETAIL",
                 "tenant": "NEVER_RETURN_TENANT", "path": "NEVER_RETURN_PATH"}
            ]})
        elif self.path == "/v1/jobs/job-123":
            self.reply({"job": {"id": "job-123", "state": "draft"}})
        elif self.path == "/v1/jobs/redirect":
            self.send_response(302)
            self.send_header("Location", "/never-follow")
            self.end_headers()
        elif self.path == "/v1/jobs/reject":
            self.reply({"message": "NEVER_RETURN_SERVER_BODY"}, status=403)
        else:
            self.reply({}, status=404)

    def reply(self, payload, status=200):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class TestMcp(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _TestHandler)
        self.server.requests = []
        self.worker = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.worker.start()
        self.api = PublisherApi(f"http://127.0.0.1:{self.server.server_port}", "test-only")
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def test_publisher_api(self):
        self.assertEqual(self.api.list_jobs(), [
            {"id": "job-123", "title": "Una prueba", "state": "draft", "private": True}
        ])
        self.assertEqual(self.api.get_job("job-123"), {"id": "job-123", "state": "draft"})
        self.assertEqual(
            self.server.requests, [
                ("/v1/jobs", "Bearer test-only"), ("/v1/jobs/job-123", "Bearer test-only")
            ]
        )

    def test_prevents_exposing_token(self):
        for url in (
            "http://elsewhere.test:8787", "http://localhost:8787", "https://x@y.com",
            "https://trusted.test/x", "https://trusted.test?q=x", "https://trusted.test/#fragment",
            "https://trusted.test\\@elsewhere.test",
        ):
            with self.subTest(url=url), self.assertRaises(PublisherApiError):
                PublisherApi(url, "test-only")
        with self.assertRaises(PublisherApiError):
            PublisherApi("https://trusted.test", "test-only\r\nInjected")
        with self.assertRaises(PublisherApiError):
            self.api.get_job("../selected")
        self.assertEqual(self.server.requests, [])
        with self.assertRaises(PublisherApiError):
            self.api.get_job("redirect")
        self.assertEqual(self.server.requests, [("/v1/jobs/redirect", "Bearer test-only")])
        with self.assertRaises(PublisherApiError) as x:
            self.api.get_job("reject")
        self.assertNotIn("NEVER_RETURN_SERVER_BODY", str(x.exception))

    def test_mcp_protocol(self):
        async def round_trip():
            async with create_connected_server_and_client_session(build_server(self.api)) as session:
                tools = {tool.name: tool for tool in (await session.list_tools()).tools}
                self.assertEqual(set(tools), {"get_job", "list_jobs"})
                self.assertTrue(all(tool.annotations.readOnlyHint for tool in tools.values()))
                result = await session.call_tool("get_job", {"job_id": "job-123"})
                self.assertFalse(result.isError)
                self.assertIn("draft", str(result.structuredContent or result.content))
                jobs = await session.call_tool("list_jobs", {})
                self.assertFalse(jobs.isError)
                self.assertIn("Una prueba", str(jobs.structuredContent or jobs.content))
                self.assertNotIn("NEVER_RETURN", str(jobs))
        asyncio.run(round_trip())


    def test_stdio_entrypoint(self):
        async def round_trip():
            server = StdioServerParameters(
                command=sys.executable, args=["-m", "publisher.mcp_server"],
                env={"PUBLISHER_API_URL": self.api.base_url, "PUBLISHER_API_TOKEN": "test-only"}
            )
            async with stdio_client(server) as (incoming, outgoing):
                async with ClientSession(incoming, outgoing) as session:
                    await session.initialize()
                    result = await session.call_tool("get_job", {"job_id": "job-123"})
                    self.assertFalse(result.isError)
                    self.assertIn("draft", str(result.structuredContent or result.content))
        asyncio.run(round_trip())


if __name__ == "__main__":
    unittest.main()
