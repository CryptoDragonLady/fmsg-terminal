"""Headless thread, search and attachment workflows with no live messages."""
import asyncio
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from textual.widgets import Button, Input, ListView, Select, TextArea
from fmsg_client import AttachmentScreen, FmsgApp, ThreadItem


class FakeClient:
    def __init__(self):
        self.inbox = [
            {"id": 103, "pid": 100, "from": "@alice@example.com", "to": ["@me@example.com"], "time": 103, "type": "text/plain", "attachments": [{"filename": "first.txt"}, {"filename": "second.pdf"}]},
            {"id": 102, "pid": 200, "from": "@bob@example.com", "to": ["@me@example.com"], "time": 102, "type": "text/plain"},
            {"id": 100, "from": "@alice@example.com", "to": ["@me@example.com"], "time": 100, "type": "text/plain", "topic": "Research"},
            {"id": 200, "from": "@bob@example.com", "to": ["@me@example.com"], "time": 90, "type": "text/plain", "topic": "Family"},
        ]
        self.sent = [{"id": 101, "pid": 100, "from": "@me@example.com", "to": ["@alice@example.com"], "time": 101, "type": "text/plain"}]
        self.bodies = {"103": "Latest research reply", "102": "Family update", "101": "A hidden NEBULA clue", "100": "Research started", "200": "Family root"}
        self.events = asyncio.Queue()
        self.calls = []
        self.participant_gate = None
        self.participant_started = asyncio.Event()
        self.participant_done = asyncio.Event()
        self.fail_participants = False

    async def whoami(self):
        return "@me@example.com"

    async def recent(self, kind, limit=30, offset=0):
        data = self.inbox if kind == "list" else self.sent
        return [dict(item) for item in data[offset:offset + limit]]

    async def body(self, mid):
        return self.bodies[str(mid)]

    async def participants(self, message):
        if self.participant_gate is not None:
            self.participant_started.set()
            await self.participant_gate.wait()
            self.participant_done.set()
        if self.fail_participants:
            raise RuntimeError("simulated recipient lookup failure")
        return (["@alice@example.com"] if int(message["id"]) in {100, 101, 103} else ["@bob@example.com"], False)

    async def reply(self, parent, recipients, body):
        self.calls.append((parent, recipients, body))
        return {"id": 456, "time": 104}

    async def watch(self):
        while True:
            yield await self.events.get()


class ThreadUiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = FakeClient()
        self.app = FmsgApp(self.client)
        self.context = self.app.run_test(size=(140, 50))
        self.pilot = await self.context.__aenter__()
        await self.wait_until(lambda: len(self.app.bodies) == 5 and self.app.recipient_ready, "initial feed and recipients")

    async def asyncTearDown(self):
        await self.context.__aexit__(None, None, None)

    async def wait_until(self, predicate, description, timeout=30):
        deadline = time.monotonic() + timeout
        while not predicate():
            if time.monotonic() >= deadline:
                self.fail("Timed out waiting for " + description)
            await self.pilot.pause(0.1)

    async def select_thread(self, root):
        view = self.app.query_one("#threads", ListView)
        index = next(i for i, entry in enumerate(view.children) if isinstance(entry, ThreadItem) and entry.thread and entry.thread["root"] == root)
        view.index = index
        view.focus()
        await self.pilot.press("enter")
        await self.wait_until(lambda: self.app.selected_thread is not None and self.app.current_message() is not None
                              and int(self.app.current_message()["id"]) in {
                                  int(m["id"]) for m in next(t.thread["messages"] for t in view.children if isinstance(t, ThreadItem) and t.thread and t.thread["root"] == root)}
                              and not self.app._thread_changed,
                              "selected thread")
        if not self.app.query_one("#editor", TextArea).text:
            await self.wait_until(lambda: self.app.reply_id == str(self.app.current_message()["id"]) and self.app.recipient_ready,
                                  "thread reply target")

    async def test_sidebar_groups_messages_and_opening_thread_is_chronological(self):
        threads = self.app.query_one("#threads", ListView)
        self.assertEqual(len(threads.children), 3)  # all plus two threads
        self.assertEqual({x.thread["root"] for x in threads.children if isinstance(x, ThreadItem) and x.thread}, {100, 200})
        await self.select_thread(100)
        self.assertEqual(list(self.app.cards), ["100", "101", "103"])
        self.assertEqual(self.app.current_message()["id"], 103)
        self.assertEqual(self.app.reply_id, "103")
        self.assertEqual(self.app.cards["101"].body_text, "A hidden NEBULA clue")

    async def test_search_finds_loaded_body_and_clear_restores_messages(self):
        field = self.app.query_one("#search", Input)
        field.value = "nebula"
        await self.wait_until(lambda: list(self.app.cards) == ["101"], "body search")
        self.assertEqual(list(self.app.cards), ["101"])
        threads = self.app.query_one("#threads", ListView)
        self.assertEqual([x.thread["root"] for x in threads.children if isinstance(x, ThreadItem) and x.thread], [100])
        field.value = ""
        await self.wait_until(lambda: len(self.app.cards) == 5, "cleared search")
        self.assertEqual(set(self.app.cards), {"100", "101", "102", "103", "200"})

    async def test_navigation_does_not_retarget_an_existing_draft(self):
        await self.select_thread(100)
        editor = self.app.query_one("#editor", TextArea)
        editor.text = "Draft for research"
        await self.select_thread(200)
        self.assertEqual(self.app.current_message()["id"], 102)
        self.assertEqual(self.app.reply_id, "103")
        self.assertEqual(editor.text, "Draft for research")
        editor.focus()
        await self.pilot.press("ctrl+enter")
        await self.wait_until(lambda: bool(self.client.calls), "draft send")
        self.assertEqual(self.client.calls[0][0], "103")

    async def test_search_after_opening_thread_clears_filter_when_no_match(self):
        await self.select_thread(100)
        field = self.app.query_one("#search", Input)
        field.value = "nothing-matches-this-query"
        await self.wait_until(lambda: not self.app.cards and self.app.selected_thread is None, "empty search")
        self.assertIsNone(self.app.selected_thread)
        self.assertEqual(list(self.app.cards), [])
        self.assertEqual(len(self.app.query_one("#threads", ListView).children), 1)
        field.value = ""
        await self.wait_until(lambda: len(self.app.cards) == 5, "search reset")
        self.assertEqual(set(self.app.cards), {"100", "101", "102", "103", "200"})
        self.assertEqual(len(self.app.query_one("#threads", ListView).children), 3)

    async def test_empty_search_without_draft_disables_previous_reply_target(self):
        await self.select_thread(100)
        self.assertEqual(self.app.reply_id, "103")
        field = self.app.query_one("#search", Input)
        field.value = "nothing-matches-this-query"
        await self.wait_until(lambda: not self.app.cards and self.app.reply_id is None, "empty search with cleared target")
        self.assertFalse(self.app.recipient_ready)
        self.assertTrue(self.app.query_one("#recipients", Input).disabled)
        self.assertTrue(self.app.query_one("#send", Button).disabled)
        editor = self.app.query_one("#editor", TextArea)
        editor.text = "Do not send to the hidden message"
        editor.focus()
        await self.pilot.press("ctrl+enter")
        await self.pilot.pause(0.1)
        self.assertEqual(self.client.calls, [])
        editor.text = ""
        field.value = ""
        await self.wait_until(lambda: len(self.app.cards) == 5 and self.app.reply_id is not None and self.app.recipient_ready,
                              "reply target after clearing search")

    async def test_empty_search_preserves_pinned_draft_and_recipients(self):
        await self.select_thread(100)
        editor = self.app.query_one("#editor", TextArea)
        editor.text = "A draft for the selected thread"
        recipients = self.app.query_one("#recipients", Input)
        recipients.value = "@selected@example.com"
        await self.wait_until(lambda: self.app.recipients_modified(), "custom recipients")
        self.app.query_one("#search", Input).value = "nothing-matches-this-query"
        await self.wait_until(lambda: not self.app.cards, "empty search with draft")
        self.assertEqual(self.app.reply_id, "103")
        self.assertEqual(editor.text, "A draft for the selected thread")
        self.assertEqual(recipients.value, "@selected@example.com")
        self.assertTrue(self.app.recipient_ready)
        self.assertFalse(self.app.query_one("#send", Button).disabled)
        editor.focus()
        await self.pilot.press("ctrl+enter")
        await self.wait_until(lambda: bool(self.client.calls), "pinned draft send")
        self.assertEqual(self.client.calls[0], ("103", ["@selected@example.com"], "A draft for the selected thread"))

    async def test_off_thread_incoming_body_is_indexed_for_search(self):
        await self.select_thread(100)
        self.client.inbox.insert(0, {"id": 300, "from": "@new@example.com", "to": ["@me@example.com"], "time": 300, "type": "text/plain"})
        self.client.bodies["300"] = "Unmistakable aardvark discovery"
        await self.client.events.put({"type": "new_msg"})
        await self.wait_until(lambda: self.app.bodies.get("300") == "Unmistakable aardvark discovery", "new off-thread body")
        self.assertEqual(self.app.bodies.get("300"), "Unmistakable aardvark discovery")
        field = self.app.query_one("#search", Input)
        field.value = "aardvark"
        await self.wait_until(lambda: list(self.app.cards) == ["300"], "new off-thread search")
        self.assertEqual(list(self.app.cards), ["300"])

    async def test_editing_recipients_during_live_recalculation_preserves_choice(self):
        await self.select_thread(100)
        self.client.participant_gate = asyncio.Event()
        self.client.participant_started.clear()
        await self.client.events.put({"type": "new_msg"})
        await asyncio.wait_for(self.client.participant_started.wait(), 30)
        recipients = self.app.query_one("#recipients", Input)
        self.assertFalse(recipients.disabled)
        recipients.value = "@chosen@example.com"
        await self.wait_until(lambda: self.app.recipient_ready and self.app.recipients_modified(), "edited recipients")
        self.client.participant_gate.set()
        await self.pilot.pause(0.1)
        self.assertEqual(recipients.value, "@chosen@example.com")
        self.assertTrue(self.app.recipient_ready)
        editor = self.app.query_one("#editor", TextArea)
        editor.text = "Test"
        editor.focus()
        await self.pilot.press("ctrl+enter")
        await self.wait_until(lambda: bool(self.client.calls), "send with edited recipients")
        self.assertEqual(self.client.calls[0][1], ["@chosen@example.com"])

    async def test_failed_live_recalculation_keeps_edited_recipients_sendable(self):
        await self.select_thread(100)
        self.client.participant_gate = asyncio.Event()
        self.client.fail_participants = True
        await self.client.events.put({"type": "recipients_added"})
        await asyncio.wait_for(self.client.participant_started.wait(), 30)
        recipients = self.app.query_one("#recipients", Input)
        recipients.value = "@chosen@example.com"
        await self.wait_until(lambda: self.app.recipient_ready and self.app.recipients_modified(), "edited recipients")
        self.client.participant_gate.set()
        await asyncio.wait_for(self.client.participant_done.wait(), 30)
        await self.pilot.pause(0.1)
        self.assertEqual(recipients.value, "@chosen@example.com")
        self.assertTrue(self.app.recipient_ready)
        editor = self.app.query_one("#editor", TextArea)
        editor.text = "Test after failed update"
        editor.focus()
        await self.pilot.press("ctrl+enter")
        await self.wait_until(lambda: bool(self.client.calls), "send after failed recipient refresh")
        self.assertEqual(self.client.calls[0][1], ["@chosen@example.com"])

    async def test_sent_reply_remains_visible_when_search_and_file_filters_were_active(self):
        await self.select_thread(100)
        field = self.app.query_one("#search", Input)
        field.value = "latest research"
        self.app.action_file_filter()
        await self.wait_until(lambda: self.app.only_files and self.app.reply_id == "103" and self.app.recipient_ready,
                              "search and file filter")
        self.assertTrue(self.app.only_files)
        self.assertEqual(self.app.reply_id, "103")
        editor = self.app.query_one("#editor", TextArea)
        editor.text = "A reply that matches neither filter"
        editor.focus()
        await self.pilot.press("ctrl+enter")
        await self.wait_until(lambda: "456" in self.app.cards, "sent reply in feed")
        self.assertEqual(field.value, "")
        self.assertFalse(self.app.only_files)
        self.assertIn("456", self.app.cards)
        self.assertEqual(self.app.current_message()["id"], 456)
        self.assertEqual(self.app.cards["456"].body_text, "A reply that matches neither filter")

    async def test_attachment_selection_honors_custom_path_and_downloads(self):
        # Select message 103, whose attachments are fixtures.
        view = self.app.query_one("#messages", ListView)
        view.index = list(self.app.cards).index("103")
        await self.wait_until(lambda: self.app.current_message() and self.app.current_message()["id"] == 103, "attachment message")
        self.assertEqual(self.app.current_message()["id"], 103)
        saved_calls = []
        async def fake_download(client, mid, filename, destination):
            saved_calls.append((client, mid, filename, destination))
            Path(destination).write_bytes(b"fake file")
            return Path(destination)
        with tempfile.TemporaryDirectory() as folder, patch("fmsg_client.download_attachment", fake_download):
            self.app.action_files()
            await self.wait_until(lambda: isinstance(self.app.screen, AttachmentScreen)
                                  and len(self.app.screen.query("#attachment-choice")) > 0
                                  and len(self.app.screen.query("#attachment-path")) > 0
                                  and self.app.screen.query_one("#attachment-path", Input).value.endswith("first.txt"),
                                  "mounted attachment dialog")
            self.assertIsInstance(self.app.screen, AttachmentScreen)
            choice = self.app.screen.query_one("#attachment-choice", Select)
            path = self.app.screen.query_one("#attachment-path", Input)
            self.assertTrue(path.value.endswith("first.txt"))
            target = str(Path(folder) / "chosen.pdf")
            path.value = target
            choice.value = 1
            await self.pilot.pause(0.1)
            self.assertEqual(path.value, target)
            await self.pilot.click("#confirm-download")
            await self.wait_until(lambda: bool(saved_calls), "attachment save")
            self.assertEqual(saved_calls, [(self.client, 103, "second.pdf", target)])
            self.assertEqual(Path(target).read_bytes(), b"fake file")


if __name__ == "__main__":
    unittest.main()
