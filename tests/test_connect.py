from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch, Mock
from uuid import uuid4
import sys

from publisher import connect


class LauncherTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(TemporaryDirectory()))
        client = root / "PuebloRaroPublisher/tools/v0.0.23/tunnel-client.exe"
        client.parent.mkdir(parents=True)
        client.touch()
        stack.enter_context(patch.dict("os.environ", dict(LOCALAPPDATA=str(root),
            CONTROL_PLANE_TUNNEL_ID="tunnel_test", PUBLISHER_TENANT="demo",
            PUBLISHER_FB_PAGE_TOKEN="private", PUBLISHER_ALLOW_REMOTE_APPROVAL="1")))
        stack.enter_context(patch.object(connect, "file_digest")).return_value.hexdigest.return_value = (
            "c1a06b0ee0f6f5c50eef66069d97a1936188420717f20f9461e39d5f127932a4")
        self.launch = stack.enter_context(patch.object(connect.subprocess, "call", return_value=0))
        self.vault = stack.enter_context(patch.object(connect, "credential"))
        self.startup = stack.enter_context(patch.object(connect, "startup"))
        self.prompt = stack.enter_context(patch.object(connect, "getpass", return_value="sk-demo"))

    def run_mode(self, flag):
        with patch.object(sys, "argv", ["connect", flag]), patch.object(sys, "stdin", Mock()), patch("builtins.print"):
            return connect.main()

    def test_automatic_drafts_only(self):
        self.vault.return_value = "sk-demo"
        self.assertEqual(self.run_mode("--automatic"), 0)
        self.prompt.assert_not_called()
        command = self.launch.call_args.args[0]
        self.assertNotIn("sk-demo", str(command))
        self.assertNotIn("--allow-approval", str(command))
        env = self.launch.call_args.kwargs["env"]
        self.assertEqual(env["CONTROL_PLANE_API_KEY"], "sk-demo")
        self.assertNotIn("PUBLISHER_FB_PAGE_TOKEN", env)
        self.assertNotIn("PUBLISHER_ALLOW_REMOTE_APPROVAL", env)

    def test_setup_requires_explicit_confirmation(self):
        with patch("builtins.input", return_value=""):
            self.assertEqual(self.run_mode("--setup"), 1)
        self.vault.assert_not_called()
        self.startup.assert_not_called()
        self.launch.assert_not_called()
        with patch("builtins.input", return_value="GUARDAR"):
            self.assertEqual(self.run_mode("--setup"), 0)
        self.vault.assert_called_once_with("PuebloRaroPublisher/Tunnels/demo", save="sk-demo")
        self.startup.assert_called_once()

    def test_disable_does_not_launch(self):
        self.assertEqual(self.run_mode("--disable"), 0)
        self.vault.assert_called_once_with("PuebloRaroPublisher/Tunnels/demo", remove=True)
        self.assertTrue(self.startup.call_args.kwargs["remove"])
        self.launch.assert_not_called()


@unittest.skipUnless(sys.platform == "win32", "Windows Credential Manager")
class WindowsVaultTests(unittest.TestCase):
    def test_disposable_entry(self):
        name = "PuebloRaroPublisher/Test/" + uuid4().hex
        self.addCleanup(connect.credential, name, remove=True)
        connect.credential(name, save="synthetic-test")
        self.assertEqual(connect.credential(name), "synthetic-test")
        connect.credential(name, remove=True)
        self.assertIsNone(connect.credential(name))
