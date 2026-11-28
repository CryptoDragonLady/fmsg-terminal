"""Network-free behavioral tests for the fmsg subprocess adapter."""
import asyncio
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from fmsg_core import FmsgClient, FmsgError


def item(mid, sender, recipients=(), parent=None, **extra):
    return {"id": mid, "from": sender, "to": list(recipients),
            "pid": parent, "time": 123.0, **extra}


class FakeClient(FmsgClient):
    """Replace only the CLI boundary; use the real graph and send methods."""
    def __init__(self):
        super().__init__(ROOT / "fake-fmsg", ROOT)
        self.calls = []
        self.fail_command = None
        self.inbox = [
            item(123, "@alice@example.com", ["@me@example.com", "@carol@example.com", "@ALICE@example.com"], 100,
                 add_to=[{"to": ["@dave@example.com", "@me@example.com"]}]),
            item(121, "@eve@example.com", ["@me@example.com"], 100,
                 add_to=[{"to": ["@frank@example.com"]}]),
            item(100, "@gina@example.com", ["@me@example.com"]),
            item(99, "@unrelated@example.com", ["@me@example.com"]),
        ]
        self.sent = [item(120, "@me@example.com", ["@heidi@example.com"], 100)]

    async def invoke(self, *args, input_text=None, timeout=30):
        self.calls.append((args, input_text))
        cmd = args[1:] if args and args[0] == "--json" else args
        if self.fail_command and cmd[:len(self.fail_command)] == self.fail_command:
            raise FmsgError("simulated CLI failure")
        if cmd[0] == "whoami":
            return json.dumps({"address": "@me@example.com"})
        if cmd[0] in ("list", "sent"):
            source = self.inbox if cmd[0] == "list" else self.sent
            limit = int(cmd[cmd.index("--limit") + 1])
            offset = int(cmd[cmd.index("--offset") + 1])
            return json.dumps(source[offset:offset + limit])
        if cmd[0] == "get-data":
            return "first 🌟\nsecond"
        if cmd[:2] == ("draft", "create"):
            return json.dumps({"id": 456})
        if cmd[0] == "update":
            return json.dumps({"id": 456})
        if cmd[:2] == ("draft", "send") or cmd[0] == "send":
            return json.dumps({"id": 456, "time": 123.0})
        raise AssertionError(f"Unexpected CLI command {cmd!r}")


class BackendTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = FakeClient()

    async def test_all_visible_branches_and_added_recipients_exclude_unrelated_and_self(self):
        # Pad the first page so the sibling must be found through pagination.
        sibling = self.client.inbox.pop(1)
        self.client.inbox.extend(item(1000 + i, f"@other{i}@example.com") for i in range(100))
        self.client.inbox.append(sibling)
        recipients, partial = await self.client.participants(self.client.inbox[0])
        self.assertFalse(partial)
        self.assertEqual({r.casefold() for r in recipients}, {
            "@alice@example.com", "@carol@example.com", "@dave@example.com",
            "@eve@example.com", "@frank@example.com", "@gina@example.com", "@heidi@example.com",
        })
        self.assertTrue(any("--offset" in cmd and cmd[cmd.index("--offset") + 1] == "100"
                            for cmd, _ in self.client.calls))

    async def test_missing_parent_marks_participants_partial(self):
        target = item(125, "@alice@example.com", ["@me@example.com"], 900)
        self.client.inbox = [target]
        self.client.sent = []
        recipients, partial = await self.client.participants(target)
        self.assertEqual(recipients, ["@alice@example.com"])
        self.assertTrue(partial)

    async def test_ignore_edit_messages_and_drafts_when_finding_participants(self):
        self.client.inbox.extend([
            item(126, "@edit@example.com", parent=100, edit=True),
            {"id": 127, "from": "@draft@example.com", "to": [], "pid": 100, "time": None},
        ])
        recipients, _ = await self.client.participants(self.client.inbox[0])
        self.assertNotIn("@edit@example.com", recipients)
        self.assertNotIn("@draft@example.com", recipients)

    async def test_reply_creates_one_draft_sets_all_recipients_then_sends(self):
        body = "first 🌟\nsecond 漢字"
        recipients = ["@alice@example.com", "@carol@example.com", "@dave@example.com"]
        result = await self.client.reply(123, recipients, body)
        self.assertEqual(result["id"], 456)
        self.assertEqual(self.client.calls, [
            (("--json", "draft", "create", "--pid", "123", recipients[0], "-"), body),
            (("--json", "update", "--to", ",".join(recipients), "456"), None),
            (("--json", "draft", "send", "456"), None),
        ])

    async def test_failed_update_stops_before_send_and_reports_draft(self):
        self.client.fail_command = ("update",)
        with self.assertRaises(FmsgError) as error:
            await self.client.reply(123, ["@alice@example.com", "@carol@example.com"], "body")
        self.assertEqual(error.exception.draft_id, 456)
        self.assertIn("456", str(error.exception))
        self.assertFalse(any(cmd[1:3] == ("draft", "send") for cmd, _ in self.client.calls))

    async def test_failed_send_preserves_draft_id(self):
        self.client.fail_command = ("draft", "send")
        with self.assertRaises(FmsgError) as error:
            await self.client.reply(123, ["@alice@example.com"], "body")
        self.assertEqual(error.exception.draft_id, 456)

    async def test_no_recipients_rejected_without_creating_draft(self):
        with self.assertRaises(FmsgError):
            await self.client.reply(123, [], "body")
        self.assertEqual(self.client.calls, [])

    async def test_new_message_and_body_use_correct_cli_boundary(self):
        await self.client.send_new("@alice@example.com", "Update 💡", "line 1\nline 2 🦊")
        self.assertEqual(self.client.calls[-1],
                         (("--json", "send", "--topic", "Update 💡", "@alice@example.com", "-"), "line 1\nline 2 🦊"))
        self.assertEqual(await self.client.body(123), "first 🌟\nsecond")
        self.assertEqual(self.client.calls[-1][0], ("get-data", "123"))


class ProcessBoundaryTests(unittest.IsolatedAsyncioTestCase):
    async def test_cancellation_during_process_creation_reaps_child(self):
        started = asyncio.Event()
        release = asyncio.Event()
        class Process:
            returncode = None
            killed = False
            def kill(self):
                self.killed = True
                self.returncode = -1
            async def communicate(self, data=None):
                return b"", b""
        process = Process()
        async def launch(*args, **kwargs):
            started.set()
            await release.wait()
            return process
        client = FmsgClient(ROOT / "fake-fmsg", ROOT)
        with patch("fmsg_core.asyncio.create_subprocess_exec", launch):
            task = asyncio.create_task(client.invoke("list"))
            await started.wait()
            task.cancel()
            release.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertTrue(process.killed)

    async def test_invoke_encodes_stdin_and_surfaces_errors_without_shell(self):
        class Process:
            returncode = 0
            async def communicate(self, data=None):
                self.data = data
                return b"ok", b""
        process = Process()
        created = []
        async def launch(*args, **kwargs):
            created.append((args, kwargs))
            return process
        client = FmsgClient(ROOT / "fake-fmsg", ROOT)
        with patch("fmsg_core.asyncio.create_subprocess_exec", launch):
            self.assertEqual(await client.invoke("send", "@x@example.com", "-", input_text="Hi 🌟"), "ok")
        self.assertEqual(process.data, "Hi 🌟".encode("utf-8"))
        self.assertEqual(created[0][0][1:], ("send", "@x@example.com", "-"))
        self.assertEqual(created[0][1]["cwd"], str(ROOT))

    async def test_nonzero_exit_reports_stderr(self):
        class Process:
            returncode = 1
            async def communicate(self, data=None):
                return b"", b"server unavailable"
        async def launch(*args, **kwargs):
            return Process()
        client = FmsgClient(ROOT / "fake-fmsg", ROOT)
        with patch("fmsg_core.asyncio.create_subprocess_exec", launch):
            with self.assertRaisesRegex(FmsgError, "server unavailable"):
                await client.invoke("list")

    async def test_watch_streams_ready_and_cleans_up_process_when_closed(self):
        class Stdout:
            def __aiter__(self):
                self.events = iter([b'{"type":"ready"}\n'])
                return self
            async def __anext__(self):
                try:
                    return next(self.events)
                except StopIteration:
                    raise StopAsyncIteration
        class Stderr:
            async def read(self):
                await asyncio.Event().wait()
        class Process:
            returncode = None
            stdout = Stdout()
            stderr = Stderr()
            killed = False
            def kill(self):
                self.killed = True
                self.returncode = -1
            async def wait(self):
                return self.returncode
        process = Process()
        async def launch(*args, **kwargs):
            self.assertEqual(args[1:], ("--json", "watch"))
            return process
        client = FmsgClient(ROOT / "fake-fmsg", ROOT)
        with patch("fmsg_core.asyncio.create_subprocess_exec", launch):
            stream = client.watch()
            self.assertEqual(await stream.__anext__(), {"type": "ready"})
            await stream.aclose()
        self.assertTrue(process.killed)


if __name__ == "__main__":
    unittest.main()
