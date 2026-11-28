"""Headless tests of the Textual client against a network-free fake."""
import asyncio
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from textual.widgets import Button, Input, ListView, Static, TextArea
from fmsg_client import FmsgApp, MessageItem
from fmsg_core import FmsgError


class FakeClient:
    def __init__(self):
        self.inbox = [
            {"id": 101, "from": "@alice@example.com", "to": ["@me@example.com"],
             "time": 1001, "type": "text/plain", "topic": "First"},
            {"id": 100, "from": "@bob@example.com", "to": ["@me@example.com"],
             "time": 1000, "type": "text/plain", "topic": "Second"},
        ]
        self.sent = []
        self.bodies = {"101": "First full body\nSecond line 🌟", "100": "Bob's full body"}
        self.events = asyncio.Queue()
        self.sends = []
        self.fail = False
        self.send_gate = None
        self.send_started = asyncio.Event()

    async def whoami(self):
        return "@me@example.com"

    async def recent(self, kind, limit=30, offset=0):
        items = self.sent if kind == "sent" else self.inbox
        return [m.copy() for m in items[offset:offset + limit]]

    async def body(self, mid):
        return self.bodies[str(mid)]

    async def participants(self, target):
        return ([target["from"], "@carol@example.com"], False)

    async def reply(self, parent, recipients, body):
        self.sends.append((parent, recipients.copy(), body))
        self.send_started.set()
        if self.send_gate is not None:
            await self.send_gate.wait()
        if self.fail:
            raise FmsgError("simulated failure", 456)
        result = {"id": 456, "time": 1002}
        self.sent = [{"id": 456, "from": "@me@example.com", "to": recipients.copy(),
                      "pid": int(parent), "time": 1002, "type": "text/plain"}]
        self.bodies["456"] = body
        return result

    async def send_new(self, recipient, topic, body):
        return await self.reply(None, [recipient], body)

    async def watch(self):
        while True:
            yield await self.events.get()


class TextualClientTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = FakeClient()
        self.app = FmsgApp(self.client)
        self.context = self.app.run_test(size=(140, 50))
        self.pilot = await self.context.__aenter__()
        await self.pilot.pause(0.5)

    async def asyncTearDown(self):
        await self.context.__aexit__(None, None, None)

    async def test_recipient_change_from_unmounted_input_is_ignored(self):
        detached = Input()
        self.app.on_recipients_changed(Input.Changed(detached, "@someone@example.com"))

    async def test_full_bodies_display_and_selecting_target_updates_composer(self):
        cards = self.app.query(MessageItem)
        self.assertEqual(len(cards), 2)
        self.assertEqual(self.app.cards["101"].body_text, "First full body\nSecond line 🌟")
        self.assertEqual(self.app.cards["100"].body_text, "Bob's full body")
        self.assertTrue(self.app.query_one("#editor", TextArea).display)
        view = self.app.query_one("#messages", ListView)
        view.index = 1
        await self.pilot.pause(0.4)
        self.assertEqual(self.app.reply_id, "100")
        self.assertEqual(self.app.query_one("#recipients", Input).value,
                         "@bob@example.com, @carol@example.com")

    async def test_keyboard_reply_edits_recipient_and_sends_then_keeps_sent_message(self):
        await self.pilot.press("ctrl+r")
        self.assertTrue(self.app.query_one("#editor", TextArea).has_focus)
        self.app.query_one("#recipients", Input).value = "@selected@example.com"
        editor = self.app.query_one("#editor", TextArea)
        editor.text = "hello 🌟\nsecond line"
        await self.pilot.press("ctrl+enter")
        await self.pilot.pause(0.5)
        self.assertEqual(self.client.sends, [("101", ["@selected@example.com"], "hello 🌟\nsecond line")])
        self.assertEqual(editor.text, "")
        self.assertIn("456", self.app.records)
        self.assertEqual(self.app.cards["456"].body_text, "hello 🌟\nsecond line")
        self.assertEqual(self.app.reply_id, "456")
        self.app.action_refresh()
        await self.pilot.pause(0.4)
        self.assertIn("456", self.app.records)
        self.assertEqual(self.app.cards["456"].body_text, "hello 🌟\nsecond line")

    async def test_live_event_preserves_draft_and_edited_recipients(self):
        editor = self.app.query_one("#editor", TextArea)
        editor.text = "draft in progress"
        recipient = self.app.query_one("#recipients", Input)
        recipient.value = "@only-this-person@example.com"
        self.client.inbox.insert(0, {"id": 102, "from": "@new@example.com", "to": ["@me@example.com"],
                                     "time": 1002, "type": "text/plain"})
        self.client.bodies["102"] = "A newly received message"
        await self.client.events.put({"type": "new_msg"})
        await self.pilot.pause(0.7)
        self.assertEqual(editor.text, "draft in progress")
        self.assertEqual(self.app.reply_id, "101")
        self.assertEqual(recipient.value, "@only-this-person@example.com")
        self.assertIn("102", self.app.records)

    async def test_send_failure_keeps_draft_and_recipients(self):
        self.client.fail = True
        editor = self.app.query_one("#editor", TextArea)
        editor.text = "important unsent 🌟"
        recipient = self.app.query_one("#recipients", Input)
        recipient.value = "@only-this-person@example.com"
        editor.focus()
        await self.pilot.press("ctrl+enter")
        await self.pilot.pause(0.4)
        self.assertEqual(editor.text, "important unsent 🌟")
        self.assertEqual(recipient.value, "@only-this-person@example.com")
        self.assertEqual(self.app.reply_id, "101")
        self.assertTrue(self.app.query_one("#send", Button).display)
        self.assertNotIn("456", self.app.records)

    async def test_selecting_other_message_does_not_retarget_an_existing_draft(self):
        editor = self.app.query_one("#editor", TextArea)
        editor.text = "message for Alice"
        self.app.query_one("#messages", ListView).index = 1
        await self.pilot.pause(0.3)
        self.assertEqual(self.app.reply_id, "101")
        editor.focus()
        await self.pilot.press("ctrl+enter")
        await self.pilot.pause(0.4)
        self.assertEqual(self.client.sends[0][0], "101")

    async def test_no_reply_message_cannot_be_sent_to(self):
        self.client.inbox[1]["no_reply"] = True
        self.app.action_refresh()
        await self.pilot.pause(0.3)
        self.app.query_one("#messages", ListView).index = 1
        await self.pilot.pause(0.4)
        self.assertTrue(self.app.query_one("#send", Button).disabled)
        editor = self.app.query_one("#editor", TextArea)
        editor.text = "do not send"
        editor.focus()
        await self.pilot.press("ctrl+enter")
        await self.pilot.pause(0.3)
        self.assertEqual(self.client.sends, [])

    async def test_pending_send_cannot_be_duplicated_or_edited(self):
        self.client.send_gate = asyncio.Event()
        editor = self.app.query_one("#editor", TextArea)
        editor.text = "original draft 🌟"
        editor.focus()
        await self.pilot.press("ctrl+enter")
        await asyncio.wait_for(self.client.send_started.wait(), 2)
        self.assertTrue(editor.read_only)
        await self.pilot.press("ctrl+enter", "x")
        await self.pilot.pause(0.2)
        self.assertEqual(editor.text, "original draft 🌟")
        self.assertEqual(len(self.client.sends), 1)
        self.client.send_gate.set()
        await self.pilot.pause(0.5)
        self.assertEqual(len(self.client.sends), 1)
        self.assertEqual(self.client.sends[0][2], "original draft 🌟")
        self.assertEqual(editor.text, "")
        self.assertFalse(editor.read_only)
        self.assertEqual(self.app.cards["456"].body_text, "original draft 🌟")

    async def test_pending_send_failure_retains_original_draft_and_unlocks_editor(self):
        self.client.send_gate = asyncio.Event()
        self.client.fail = True
        editor = self.app.query_one("#editor", TextArea)
        editor.text = "recoverable draft 🌟"
        editor.focus()
        await self.pilot.press("ctrl+enter")
        await asyncio.wait_for(self.client.send_started.wait(), 2)
        await self.pilot.press("ctrl+enter", "x")
        self.assertEqual(len(self.client.sends), 1)
        self.client.send_gate.set()
        await self.pilot.pause(0.3)
        self.assertFalse(editor.read_only)
        self.assertEqual(editor.text, "recoverable draft 🌟")
        self.assertNotIn("456", self.app.records)


if __name__ == "__main__":
    unittest.main()
