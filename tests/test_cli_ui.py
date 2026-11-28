"""Exercise the actual Python UI and CLI adapter against the local fake exe."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from textual.widgets import Input, TextArea
from fmsg_client import FmsgApp
from fmsg_core import FmsgClient


@unittest.skipUnless(os.name == "nt", "The test fake is a Windows executable")
class CliUiTests(unittest.IsolatedAsyncioTestCase):
    async def test_group_reply_reaches_cli_and_survives_restart(self):
        fake_path = Path(tempfile.gettempdir()) / f"fmsg-test-{uuid4().hex}.exe"
        self.addCleanup(lambda: fake_path.unlink(missing_ok=True))
        result = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ROOT / "tests" / "Build-Fake.ps1"), "-OutputPath", str(fake_path)],
                                cwd=ROOT, text=True, capture_output=True, check=True)
        fake = result.stdout.strip().splitlines()[-1]
        with tempfile.TemporaryDirectory() as folder:
            state = str(Path(folder) / "state")
            log = Path(folder) / "commands.log"
            with patch.dict(os.environ, {"FMSG_TEST_STATE": state, "FMSG_TEST_LOG": str(log)}, clear=False):
                app = FmsgApp(FmsgClient(fake, ROOT))
                async with app.run_test(size=(100, 30)) as pilot:
                    for _ in range(100):
                        await pilot.pause(0.1)
                        if app.recipient_ready:
                            break
                    self.assertTrue(app.recipient_ready, str(app.query_one("#status").render()))
                    self.assertEqual(app.reply_id, "123")
                    field = app.query_one("#recipients", Input)
                    expected = {"@alice@example.com", "@carol@example.com", "@dave@example.com", "@eve@example.com", "@frank@example.com", "@gina@example.com", "@heidi@example.com"}
                    self.assertEqual({x.strip().lower() for x in field.value.split(",")}, expected)
                    editor = app.query_one("#editor", TextArea)
                    editor.text = "Reply visible 🌟\nSecond line"
                    editor.focus()
                    await pilot.press("ctrl+enter")
                    for _ in range(30):
                        await pilot.pause(0.1)
                        if "456" in app.cards and app.cards["456"].body_text is not None:
                            break
                    self.assertEqual(app.cards["456"].body_text, "Reply visible 🌟\nSecond line")
                commands = log.read_text(encoding="utf-8-sig")
                self.assertIn("draft | create | --pid | 123", commands)
                self.assertIn("draft | send | 456", commands)
                self.assertNotIn("@bob@example.com", commands)
                reopened = FmsgApp(FmsgClient(fake, ROOT))
                async with reopened.run_test(size=(100, 30)) as pilot:
                    for _ in range(30):
                        await pilot.pause(0.1)
                        if "456" in reopened.cards and reopened.cards["456"].body_text is not None:
                            break
                    self.assertEqual(reopened.cards["456"].body_text, "Reply visible 🌟\nSecond line")
