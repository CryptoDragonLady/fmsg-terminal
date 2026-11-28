"""A small cross-platform terminal interface for the fmsg CLI."""
from __future__ import annotations

import argparse
import asyncio
from datetime import datetime
import os
from pathlib import Path
import shutil
import time
from typing import Any, Optional

from textual import on, work
from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical
from textual.css.query import NoMatches
from textual.screen import ModalScreen
from textual.widgets import Button, Footer, Input, ListItem, ListView, Select, Static, TextArea

from fmsg_attachments import download_attachment
from fmsg_core import FmsgClient, FmsgError
from fmsg_threads import group_threads, message_matches, search_threads


def clean(value: Any) -> str:
    """Do not let remote content send terminal control sequences."""
    value = str(value or "")
    return "".join(c for c in value if c in "\n\t" or (ord(c) >= 32 and not 127 <= ord(c) <= 159))


def message_time(value: Any) -> str:
    try:
        return datetime.fromtimestamp(float(value)).strftime("%b %d  %H:%M")
    except (ValueError, TypeError, OverflowError, OSError):
        return ""


class MessageItem(ListItem):
    def __init__(self, message: dict[str, Any], body: str | None = None) -> None:
        super().__init__()
        self.message = message
        self.message_id = str(message["id"])
        self.body_text = body

    def compose(self) -> ComposeResult:
        item = self.message
        sender = clean(item.get("from"))
        timestamp = message_time(item.get("time"))
        yield Static(f"{sender}  ·  {timestamp}  ·  #{self.message_id}", classes="message-header", markup=False)
        recipients = ", ".join(clean(x) for x in (item.get("to") or []))
        topic = clean(item.get("topic"))
        details = f"To: {recipients}" + (f"    Subject: {topic}" if topic else "")
        if item.get("no_reply") or item.get("terminal"):
            details += "    · Replies disabled"
        yield Static(details, classes="message-meta", markup=False)
        yield Static(self.body_text if self.body_text is not None else "Loading message…", classes="message-body", markup=False)
        attachments = [clean(x.get("filename")) for x in (item.get("attachments") or []) if isinstance(x, dict)]
        if attachments:
            yield Static("Attachments: " + ", ".join(attachments), classes="message-meta", markup=False)

    def set_body(self, body: str) -> None:
        self.body_text = body
        if self.is_mounted:
            self.query_one(".message-body", Static).update(body)


class ThreadItem(ListItem):
    def __init__(self, thread: dict[str, Any] | None) -> None:
        super().__init__()
        self.thread = thread

    def compose(self) -> ComposeResult:
        if self.thread is None:
            yield Static("All messages", markup=False, classes="thread-title")
            return
        messages = self.thread["messages"]
        topic = next((clean(m.get("topic")) for m in messages if m.get("topic")), "")
        title = topic or f"Thread #{self.thread['root']}"
        partial = "  ·  partial" if self.thread["partial"] else ""
        yield Static(title, markup=False, classes="thread-title")
        yield Static(f"{len(messages)} messages{partial}", markup=False, classes="thread-meta")


class AttachmentScreen(ModalScreen[Optional[tuple[str, str]]]):
    CSS = """
    AttachmentScreen { align: center middle; background: $background 70%; }
    #attachment-dialog { width: 76; max-width: 90%; height: auto; padding: 1 2; border: solid #4caa75; background: #14251d; }
    #attachment-dialog Static { height: auto; }
    #attachment-dialog Select, #attachment-dialog Input { height: 3; }
    #attachment-buttons { height: 3; align-horizontal: right; }
    #attachment-buttons Button { height: 3; margin-left: 1; }
    """

    def __init__(self, filenames: list[str]) -> None:
        super().__init__()
        self.filenames = filenames
        self.suggested_path = ""

    def compose(self) -> ComposeResult:
        yield Vertical(
            Static("Download an attachment", markup=False),
            Select([(clean(name), index) for index, name in enumerate(self.filenames)], value=0, allow_blank=False, id="attachment-choice"),
            Static("Save as (existing files will not be overwritten):", markup=False),
            Input(placeholder="Enter a destination file path", id="attachment-path"),
            Horizontal(Button("Cancel", id="cancel-download"), Button("Save", id="confirm-download", variant="success"), id="attachment-buttons"),
            id="attachment-dialog",
        )

    def on_mount(self) -> None:
        self.suggest_destination(0)
        self.query_one("#attachment-path", Input).focus()

    def suggest_destination(self, index: int) -> None:
        first = self.filenames[index].replace("\\", "/").split("/")[-1]
        default_dir = Path.home() / "Downloads"
        if not default_dir.is_dir():
            default_dir = Path.home()
        field = self.query_one("#attachment-path", Input)
        if field.value == self.suggested_path:
            self.suggested_path = str(default_dir / first)
            field.value = self.suggested_path

    @on(Select.Changed, "#attachment-choice")
    def on_choice_changed(self, event: Select.Changed) -> None:
        if isinstance(event.value, int):
            self.suggest_destination(event.value)

    @on(Button.Pressed, "#cancel-download")
    def cancel(self) -> None:
        self.dismiss(None)

    @on(Button.Pressed, "#confirm-download")
    def confirm(self) -> None:
        selection = self.query_one("#attachment-choice", Select).value
        path = self.query_one("#attachment-path", Input).value.strip()
        if isinstance(selection, int) and path:
            self.dismiss((self.filenames[selection], path))


class FmsgApp(App[None]):
    TITLE = "fmsg"
    CSS = """
    Screen { background: #0b1411; color: #dcebe3; }
    #top { height: 1; background: #14251d; padding: 0 1; align-vertical: middle; }
    #brand { width: 1fr; color: #66f6a8; text-style: bold; }
    #connection { width: auto; color: #a3b8ac; margin: 0 2; }
    Button { min-width: 8; min-height: 1; height: 1; border: none; padding: 0 1; }
    #main { height: 1fr; }
    #sidebar { width: 27; min-width: 20; height: 1fr; background: #101e17; }
    #search { height: 1; border: none; padding: 0 1; }
    #file-filter { width: 1fr; height: 1; }
    #search-note { height: 1; color: #879e90; }
    #threads { height: 1fr; background: #101e17; }
    #threads > ThreadItem { padding: 0 1; border-bottom: solid #23372c; }
    .thread-title { height: auto; color: #bee7cb; }
    .thread-meta { height: auto; color: #849f8e; }
    #messages { width: 1fr; height: 1fr; background: #0b1411; border: solid #244535; }
    ListView > ListItem { height: auto; padding: 1 2; border-bottom: solid #23372c; }
    ListView > ListItem.--highlight { background: #18372a; }
    .message-header { color: #79e6a7; text-style: bold; height: auto; }
    .message-meta { color: #8fa99a; height: auto; }
    .message-body { color: #e5eee8; height: auto; padding-top: 1; }
    #composer { height: auto; max-height: 15; background: #112019; border-top: solid #326c49; padding: 0 1; }
    #compose-title { color: #87d7a2; height: 1; }
    #recipient-label { display: none; }
    #recipients { height: 1; border: none; padding: 0 1; }
    #new-fields { height: auto; display: none; }
    #new-fields Input { height: 1; border: none; padding: 0 1; }
    #editor { height: 4; min-height: 3; border: solid #365748; }
    #actions { height: 1; }
    #hint { width: 1fr; color: #97afa0; content-align: left middle; }
    #send { background: #55df93; color: #061a0e; text-style: bold; }
    #status { height: 1; color: #a2bcaa; padding: 0 1; }
    Footer { background: #14251d; }
    """
    BINDINGS = [
        ("ctrl+q", "quit", "Quit"),
        ("ctrl+r", "reply", "Reply"),
        ("ctrl+n", "new_message", "New"),
        ("ctrl+enter", "send", "Send"),
        ("f5", "refresh", "Refresh"),
        ("ctrl+f", "search", "Search"),
        ("ctrl+t", "threads", "Threads"),
        ("f4", "files", "Files"),
    ]

    def __init__(self, client: FmsgClient) -> None:
        super().__init__()
        self.client = client
        self.records: dict[str, dict[str, Any]] = {}
        self.cards: dict[str, MessageItem] = {}
        self.bodies: dict[str, str] = {}
        self.local_sent: dict[str, dict[str, Any]] = {}
        self.offsets = {"list": 30, "sent": 30}
        self.reply_id: str | None = None
        self.identity = ""
        self.mode = "reply"
        self.recipient_ready = False
        self.sending = False
        self._refreshing = False
        self._has_older = False
        self._body_slots = asyncio.Semaphore(6)
        self._recipient_edited = False
        self._loaded_recipients = ""
        self._refresh_active = False
        self._refresh_again = False
        self._render_lock = asyncio.Lock()
        self._body_generation = 0
        self._body_inflight: set[tuple[str, int]] = set()
        self.selected_thread: int | None = None
        self._thread_changed = False
        self._threads_signature: tuple = ()
        self._search_version = 0
        self.only_files = False

    def compose(self) -> ComposeResult:
        with Horizontal(id="top"):
            yield Static("fmsg  /  messages", id="brand", markup=False)
            yield Static("Connecting…", id="connection", markup=False)
            yield Button("Older", id="older", tooltip="Load older messages")
            yield Button("Refresh", id="refresh", tooltip="Refresh the feed")
            yield Button("New", id="new", variant="primary")
        with Horizontal(id="main"):
            with Vertical(id="sidebar"):
                yield Input(placeholder="Search loaded messages", id="search")
                yield Button("Files: all", id="file-filter")
                yield Static("Threads · loaded history", id="search-note", markup=False)
                yield ListView(id="threads", initial_index=None)
            yield ListView(id="messages", initial_index=None)
        with Vertical(id="composer"):
            yield Static("Select a message to reply", id="compose-title", markup=False)
            yield Static("Reply to everyone in the thread:", id="recipient-label", markup=False)
            yield Input(placeholder="Finding thread participants…", id="recipients", disabled=True)
            with Vertical(id="new-fields"):
                yield Input(placeholder="Recipient address", id="new-to")
                yield Input(placeholder="Subject (optional)", id="new-topic")
            yield TextArea(id="editor", placeholder="Write a message…  (Ctrl+Enter to send)", soft_wrap=True)
            with Horizontal(id="actions"):
                yield Static("Enter adds a line  ·  Ctrl+Enter sends", id="hint", markup=False)
                yield Button("Reply", id="reply")
                yield Button("Files", id="files")
                yield Button("Send", id="send", variant="success", disabled=True)
        yield Static("Starting…", id="status", markup=False)
        yield Footer()

    async def on_mount(self) -> None:
        self.query_one("#messages", ListView).focus()
        self.request_refresh()
        self.watch_worker()

    async def on_unmount(self) -> None:
        # Let cancelled workers reap their fmsg subprocesses before exit.
        workers = list(self.workers)
        self.workers.cancel_all()
        await asyncio.gather(*(worker.wait() for worker in workers), return_exceptions=True)

    def status(self, text: str) -> None:
        self.query_one("#status", Static).update(clean(text))

    def current_message(self) -> dict[str, Any] | None:
        view = self.query_one("#messages", ListView)
        if view.index is None or not (0 <= view.index < len(view.children)):
            return None
        item = view.children[view.index]
        return item.message if isinstance(item, MessageItem) else None

    def request_refresh(self) -> None:
        if self._refresh_active:
            self._refresh_again = True
            return
        self._refresh_active = True
        self.refresh_worker()

    @work(group="refresh", exclusive=False, exit_on_error=False)
    async def refresh_worker(self) -> None:
        try:
            while True:
                self._refresh_again = False
                inbox, sent = await asyncio.gather(self.client.recent("list"), self.client.recent("sent"))
                if not self.identity:
                    self.identity = await self.client.whoami()
                fresh = {str(m["id"]): m for m in [*inbox, *sent]}
                for mid in list(self.local_sent):
                    if mid in fresh:
                        del self.local_sent[mid]
                if self._has_older:
                    for mid, message in self.records.items():
                        fresh.setdefault(mid, message)
                fresh.update(self.local_sent)
                await self.render_messages(fresh)
                self.status(f"{len(self.records)} messages  ·  Select a message, then reply")
                if not self._refresh_again:
                    break
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.status(f"Refresh failed: {exc}")
        finally:
            self._refresh_active = False

    @work(group="watch", exclusive=True, exit_on_error=False)
    async def watch_worker(self) -> None:
        stream = self.client.watch()
        try:
            async for event in stream:
                event_type = event.get("type")
                if event_type == "ready":
                    self.query_one("#connection", Static).update("● LIVE")
                    self.request_refresh()
                elif event_type == "status":
                    self.query_one("#connection", Static).update("○ RECONNECTING")
                    if event.get("error"):
                        self.status(f"Live updates: {event['error']}")
                elif event_type:
                    if event_type == "edit":
                        self._body_generation += 1
                        self.bodies.clear()
                    self.request_refresh()
                    if event_type in {"new_msg", "recipients_added"} and self.mode == "reply" and self.reply_id and not self.recipients_modified() and not self.sending:
                        self.recipient_ready = False
                        self.query_one("#send", Button).disabled = True
                        self.status("Updating thread participants…")
                        self.load_recipients(self.reply_id)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.query_one("#connection", Static).update("○ DISCONNECTED")
            self.status(f"Live updates failed: {exc}")
        finally:
            await stream.aclose()

    async def render_messages(self, records: dict[str, dict[str, Any]], focus_id: str | None = None) -> None:
        async with self._render_lock:
            await self._render_messages(records, focus_id)

    async def _render_messages(self, records: dict[str, dict[str, Any]], focus_id: str | None = None) -> None:
        if self._has_older or focus_id:
            for mid, message in self.records.items():
                records.setdefault(mid, message)
        records.update(self.local_sent)
        view = self.query_one("#messages", ListView)
        selected = self.current_message()
        selected_id = focus_id or (str(selected["id"]) if selected else None)
        follow_position = (view.index == len(view.children) - 1 if self.selected_thread is not None else view.index == 0)
        follow = focus_id is None and (selected is None or (follow_position and not self.query_one("#editor", TextArea).text))
        all_messages = sorted(records.values(), key=lambda m: int(m["id"]), reverse=True)
        self.records = {str(m["id"]): m for m in all_messages}
        groups = group_threads(all_messages)
        query = self.query_one("#search", Input).value
        matching = search_threads(groups, query, self.bodies)
        if self.only_files:
            matching = [thread for thread in matching if any(m.get("attachments") for m in thread["messages"])]
        selected_group = next((thread for thread in groups if any(int(m["id"]) == self.selected_thread for m in thread["messages"])), None)
        if self.selected_thread is not None and (selected_group is None or selected_group not in matching):
            self.selected_thread = None
            selected_group = None
        await self.render_threads(matching)
        if selected_group is not None:
            ordered = list(selected_group["messages"])
        else:
            ordered = [m for m in all_messages if message_matches(m, query, self.bodies) and (not self.only_files or m.get("attachments"))]
        new_ids = [str(m["id"]) for m in ordered]
        old_ids = list(self.cards)
        if not new_ids and self.mode == "reply" and not self.sending and not self.query_one("#editor", TextArea).text:
            self.reply_id = None
            self.recipient_ready = False
            self._recipient_edited = False
            self._loaded_recipients = ""
            self.query_one("#compose-title", Static).update("Select a message to reply")
            field = self.query_one("#recipients", Input)
            field.value = ""
            field.placeholder = "No message selected"
            field.disabled = True
            self.query_one("#send", Button).disabled = True
        if new_ids == old_ids and all(self.cards.get(mid) and self.cards[mid].message == self.records[mid] for mid in new_ids):
            if self._thread_changed and new_ids:
                view.index = len(new_ids) - 1 if self.selected_thread is not None else 0
            self._thread_changed = False
            self.schedule_bodies()
            return
        self._refreshing = True
        try:
            await view.clear()
            self.cards = {mid: MessageItem(self.records[mid], self.bodies.get(mid)) for mid in new_ids}
            if new_ids:
                await view.extend([self.cards[mid] for mid in new_ids])
                if focus_id and focus_id in new_ids:
                    view.index = new_ids.index(focus_id)
                elif self._thread_changed or follow:
                    view.index = len(new_ids) - 1 if self.selected_thread is not None else 0
                else:
                    view.index = new_ids.index(selected_id) if selected_id in new_ids else 0
        finally:
            self._refreshing = False
            self._thread_changed = False
        if self.mode == "reply" and not self.query_one("#editor", TextArea).text:
            message = self.current_message()
            if message:
                self.set_reply_target(message)
        self.schedule_bodies()

    def schedule_bodies(self) -> None:
        for mid in self.records:
            key = (mid, self._body_generation)
            if mid not in self.bodies and key not in self._body_inflight:
                self._body_inflight.add(key)
                self.load_body(mid, self._body_generation)

    async def render_threads(self, threads: list[dict[str, Any]]) -> None:
        signature = tuple((t["root"], tuple(str(m["id"]) for m in t["messages"]), t["partial"], tuple(str(m.get("topic") or "") for m in t["messages"])) for t in threads)
        view = self.query_one("#threads", ListView)
        if signature == self._threads_signature and len(view.children):
            return
        self._threads_signature = signature
        await view.clear()
        await view.extend([ThreadItem(None), *(ThreadItem(t) for t in threads)])
        index = 0
        if self.selected_thread is not None:
            for i, thread in enumerate(threads, 1):
                if any(int(m["id"]) == self.selected_thread for m in thread["messages"]):
                    index = i
                    break
        view.index = index

    @on(ListView.Selected, "#threads")
    async def on_thread_selected(self, event: ListView.Selected) -> None:
        if not isinstance(event.item, ThreadItem):
            return
        thread = event.item.thread
        self.selected_thread = int(thread["messages"][-1]["id"]) if thread else None
        self._thread_changed = True
        await self.rerender_current()
        self.query_one("#messages", ListView).focus()
        if thread and thread["partial"]:
            self.status("This thread has unloaded or inaccessible history. Use Older to load more.")

    @on(Input.Changed, "#search")
    def on_search_changed(self) -> None:
        self.request_search()

    def request_search(self) -> None:
        self._search_version += 1
        self.apply_search(self._search_version)

    @work(group="search", exclusive=False, exit_on_error=False)
    async def apply_search(self, version: int) -> None:
        await asyncio.sleep(0.2)
        if version == self._search_version:
            await self.rerender_current()

    async def rerender_current(self) -> None:
        async with self._render_lock:
            await self._render_messages(dict(self.records))

    def action_search(self) -> None:
        self.query_one("#search", Input).focus()

    def action_threads(self) -> None:
        self.query_one("#threads", ListView).focus()

    def action_file_filter(self) -> None:
        self.only_files = not self.only_files
        self.query_one("#file-filter", Button).label = "Files: only" if self.only_files else "Files: all"
        self.request_search()

    def action_files(self) -> None:
        message = self.current_message()
        attachments = (message or {}).get("attachments") or []
        names = [a.get("filename") for a in attachments if isinstance(a, dict) and isinstance(a.get("filename"), str) and a.get("filename")]
        if not message or not names:
            self.status("The selected message has no attachments.")
            return
        mid = int(message["id"])
        def chosen(result: tuple[str, str] | None) -> None:
            if result:
                self.save_attachment(mid, result[0], result[1])
        self.push_screen(AttachmentScreen(names), chosen)

    @work(group="download", exit_on_error=False)
    async def save_attachment(self, mid: int, filename: str, destination: str) -> None:
        self.status("Downloading attachment…")
        try:
            saved = await download_attachment(self.client, mid, filename, destination)
            self.status(f"Saved attachment: {saved}")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.status(f"Could not download attachment: {exc}")

    @work(group="body", exit_on_error=False)
    async def load_body(self, mid: str, generation: int) -> None:
        try:
            message = self.records.get(mid)
            if not message:
                return
            if not str(message.get("type") or "").lower().startswith("text/"):
                body = "[Non-text message]"
            else:
                async with self._body_slots:
                    body = clean(await self.client.body(mid))
            if generation != self._body_generation:
                return
            self.bodies[mid] = body
            card = self.cards.get(mid)
            if card:
                card.set_body(body)
            if self.query_one("#search", Input).value.strip():
                self.request_search()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            card = self.cards.get(mid)
            if card:
                card.set_body(f"[Could not load message: {clean(exc)}]")
        finally:
            self._body_inflight.discard((mid, generation))

    def set_reply_target(self, message: dict[str, Any]) -> None:
        if self.sending:
            return
        mid = str(message["id"])
        if self.reply_id == mid and self.recipient_ready:
            return
        self.reply_id = mid
        self.recipient_ready = False
        self._recipient_edited = False
        self._loaded_recipients = ""
        self.query_one("#compose-title", Static).update(f"Reply to #{mid}  ·  {clean(message.get('from'))}")
        recipients = self.query_one("#recipients", Input)
        recipients.value = ""
        recipients.placeholder = "Finding everyone in the thread…"
        recipients.disabled = True
        self.query_one("#send", Button).disabled = True
        if message.get("no_reply") or message.get("terminal"):
            recipients.placeholder = "Replies are disabled for this message"
            return
        self.load_recipients(mid)

    def recipients_modified(self) -> bool:
        # Input.Changed is queued; check the value directly as well so a live
        # event cannot race a just-completed edit.
        field = self.query_one("#recipients", Input)
        return self._recipient_edited or field.value != self._loaded_recipients

    @work(group="recipients", exclusive=True, exit_on_error=False)
    async def load_recipients(self, mid: str) -> None:
        try:
            await asyncio.sleep(0.2)
            message = self.records.get(mid)
            if not message or message.get("no_reply") or message.get("terminal"):
                return
            addresses, partial = await self.client.participants(message)
            if self.reply_id != mid or self.mode != "reply" or self.recipients_modified() or self.sending:
                return
            field = self.query_one("#recipients", Input)
            self._loaded_recipients = ", ".join(addresses)
            field.value = self._loaded_recipients
            field.disabled = False
            self.recipient_ready = bool(addresses)
            self.query_one("#send", Button).disabled = not self.recipient_ready
            if partial:
                self.query_one("#compose-title", Static).update(f"Reply to #{mid}  ·  incomplete thread history; check recipients")
                self.status("Some thread history is inaccessible; check the recipient list before sending.")
            elif not addresses:
                self.status("No other thread participants were found.")
            else:
                self.status(f"Reply to {len(addresses)} people in the thread. You can edit recipients above.")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if self.reply_id == mid and not self.recipients_modified():
                self.recipient_ready = False
                self.query_one("#send", Button).disabled = True
                self.status(f"Could not find thread participants: {exc}")
            elif self.reply_id == mid:
                self.status(f"Participant refresh failed; your edited recipients were kept: {exc}")

    @on(ListView.Highlighted, "#messages")
    def on_message_highlight(self, event: ListView.Highlighted) -> None:
        if self._refreshing or self.sending or self.mode != "reply" or not isinstance(event.item, MessageItem):
            return
        if self.query_one("#editor", TextArea).text and self.reply_id != event.item.message_id:
            self.status(f"Your draft still replies to #{self.reply_id}. Send or clear it to change target.")
            return
        self.set_reply_target(event.item.message)

    @on(ListView.Selected, "#messages")
    def on_message_selected(self, event: ListView.Selected) -> None:
        self.action_reply()

    def action_reply(self) -> None:
        if self.sending:
            return
        message = self.current_message()
        if not message:
            return
        if self.mode == "new" and self.query_one("#editor", TextArea).text:
            self.status("Send or clear your new message before switching to a reply.")
            return
        if self.query_one("#editor", TextArea).text and self.reply_id != str(message["id"]):
            self.status(f"Your draft still replies to #{self.reply_id}. Send or clear it to change target.")
            return
        self.mode = "reply"
        self.query_one("#new-fields").styles.display = "none"
        self.query_one("#recipients", Input).styles.display = "block"
        self.query_one("#recipient-label", Static).update("Reply to everyone in the thread (editable):")
        self.set_reply_target(message)
        self.query_one("#editor", TextArea).focus()

    def action_new_message(self) -> None:
        if self.sending:
            return
        if self.query_one("#editor", TextArea).text:
            self.status("Send or clear the current draft before starting a new message.")
            return
        if self.mode != "new":
            self.query_one("#new-to", Input).value = ""
            self.query_one("#new-topic", Input).value = ""
        self.mode = "new"
        self.query_one("#compose-title", Static).update("New message")
        self.query_one("#recipient-label", Static).update("Address your message:")
        self.query_one("#recipients", Input).styles.display = "none"
        self.query_one("#new-fields").styles.display = "block"
        self.query_one("#send", Button).disabled = False
        self.query_one("#new-to", Input).focus()

    def action_refresh(self) -> None:
        self.request_refresh()

    def action_send(self) -> None:
        if self.sending:
            return
        self.sending = True
        self.send_worker()

    def action_quit(self) -> None:
        if self.sending:
            self.status("A message is being sent. Wait for the result before quitting.")
            return
        self.exit()

    @on(Input.Changed, "#recipients")
    def on_recipients_changed(self, event: Input.Changed) -> None:
        field = event.input
        if not field.is_mounted:
            return
        if self.mode == "reply" and field.value != self._loaded_recipients:
            self._recipient_edited = True
            # A live event may have begun reloading the defaults just before
            # the user edited them. Keep that explicit choice sendable.
            target = self.records.get(self.reply_id or "", {})
            if not field.disabled and not self.sending and not (target.get("no_reply") or target.get("terminal")):
                self.recipient_ready = bool(field.value.strip())
                try:
                    self.query_one("#send", Button).disabled = not self.recipient_ready
                except NoMatches:
                    # A queued change can arrive as the app is closing.
                    return

    @work(group="send", exclusive=False, exit_on_error=False)
    async def send_worker(self) -> None:
        sent_mid: str | None = None
        body = self.query_one("#editor", TextArea).text
        if not body.strip():
            self.sending = False
            self.status("Type a message before sending.")
            return
        parent = self.reply_id if self.mode == "reply" else None
        if self.mode == "reply":
            if not parent or not self.recipient_ready:
                self.sending = False
                self.status("Wait until thread recipients have loaded.")
                return
            unique = {}
            for raw in self.query_one("#recipients", Input).value.split(","):
                address = raw.strip()
                if address:
                    unique.setdefault(address.casefold(), address)
            addresses = list(unique.values())
            if not addresses:
                self.sending = False
                self.status("Add at least one recipient.")
                return
            topic = ""
        else:
            recipient = self.query_one("#new-to", Input).value.strip()
            if not recipient:
                self.sending = False
                self.status("Enter a recipient.")
                return
            addresses = [recipient]
            topic = self.query_one("#new-topic", Input).value.strip()
        self.query_one("#send", Button).disabled = True
        self.query_one("#editor", TextArea).read_only = True
        for selector in ("#recipients", "#new-to", "#new-topic", "#new", "#reply"):
            self.query_one(selector).disabled = True
        self.status("Sending…")
        try:
            result = await (self.client.reply(parent, addresses, body) if parent else self.client.send_new(addresses[0], topic, body))
            mid = str(result["id"])
            sent_mid = mid
            local = {"id": int(mid), "from": self.identity, "to": addresses, "pid": int(parent) if parent else None,
                     "time": result.get("time") or time.time(), "topic": topic, "type": "text/plain", "attachments": []}
            self.local_sent[mid] = local
            self.bodies[mid] = clean(body)
            self.query_one("#editor", TextArea).text = ""
            # A newly sent message must remain visible even if the previous
            # search or attachment filter did not match it.
            self.query_one("#search", Input).value = ""
            self.only_files = False
            self.query_one("#file-filter", Button).label = "Files: all"
            if self.selected_thread is not None:
                self.selected_thread = int(mid)
            self.mode = "reply"
            self.query_one("#new-fields").styles.display = "none"
            self.query_one("#recipients", Input).styles.display = "block"
            self.query_one("#recipient-label", Static).update("Reply to everyone in the thread (editable):")
            await self.render_messages({**self.records, mid: local}, focus_id=mid)
            self.status("Message sent.")
            self.request_refresh()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            note = f" Draft #{exc.draft_id} may need attention." if isinstance(exc, FmsgError) and exc.draft_id else " Check drafts before retrying."
            self.status(f"Send failed: {exc}.{note}")
        finally:
            self.sending = False
            self.query_one("#editor", TextArea).read_only = False
            for selector in ("#new-to", "#new-topic", "#new", "#reply"):
                self.query_one(selector).disabled = False
            self.query_one("#recipients", Input).disabled = not self.recipient_ready
            self.query_one("#send", Button).disabled = self.mode == "reply" and not self.recipient_ready
            if sent_mid and sent_mid in self.records:
                self.reply_id = None
                self.set_reply_target(self.records[sent_mid])

    @work(group="older", exclusive=True, exit_on_error=False)
    async def load_older(self) -> None:
        try:
            inbox, sent = await asyncio.gather(*(self.client.recent(k, limit=30, offset=self.offsets[k]) for k in ("list", "sent")))
            self.offsets = {k: self.offsets[k] + 30 for k in self.offsets}
            older = {str(m["id"]): m for m in [*inbox, *sent]}
            self._has_older = True
            await self.render_messages({**older, **self.records})
            self.status(f"Loaded {len(older)} older messages." if older else "No more messages in these pages.")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.status(f"Could not load older messages: {exc}")

    @on(Button.Pressed)
    def button_pressed(self, event: Button.Pressed) -> None:
        actions = {"older": self.load_older, "refresh": self.action_refresh, "new": self.action_new_message,
                   "reply": self.action_reply, "send": self.action_send, "files": self.action_files,
                   "file-filter": self.action_file_filter}
        action = actions.get(event.button.id or "")
        if action:
            action()


def find_fmsg(explicit: str | None) -> str:
    if explicit:
        return explicit
    env = os.environ.get("FMSG_EXECUTABLE")
    if env:
        return env
    local = Path(__file__).resolve().parent / ("fmsg.exe" if os.name == "nt" else "fmsg")
    if local.is_file():
        return str(local)
    found = shutil.which("fmsg")
    if found:
        return found
    raise SystemExit("Cannot find fmsg. Place the platform's fmsg binary beside this script, add it to PATH, or use --fmsg PATH.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Live terminal client for fmsg")
    parser.add_argument("--fmsg", help="Path to the fmsg executable")
    args = parser.parse_args()
    binary = find_fmsg(args.fmsg)
    FmsgApp(FmsgClient(binary, Path(__file__).resolve().parent)).run()


if __name__ == "__main__":
    main()
