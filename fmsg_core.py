"""Async, subprocess-only adapter for the signed-in fmsg CLI."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import re
from typing import AsyncIterator


class FmsgError(Exception):
    """A CLI operation failed; draft_id is set if a draft may need attention."""

    def __init__(self, message: str, draft_id: int | None = None):
        super().__init__(message)
        self.draft_id = draft_id


class FmsgClient:
    def __init__(self, binary: str | Path, cwd: str | Path):
        self.binary = str(Path(binary).resolve())
        self.cwd = str(Path(cwd).resolve())
        self.env = os.environ.copy()
        # Let fmsg parse its own dotenv file, including any API key it contains.
        dotenv = Path(self.cwd) / ".env"
        has_url = False
        try:
            has_url = bool(re.search(r"(?m)^\s*(?:export\s+)?FMSG_API_URL\s*=", dotenv.read_text(encoding="utf-8-sig")))
        except (OSError, UnicodeError):
            pass
        if not self.env.get("FMSG_API_URL") and not has_url:
            self.env["FMSG_API_URL"] = "https://api.fmsg.ai"
        self._identity: str | None = None

    async def _start_process(self, *args: str, **kwargs):
        # Windows process creation is asynchronous. If a worker is cancelled
        # during creation, wait for the handle and reap the child explicitly.
        creation = asyncio.create_task(asyncio.create_subprocess_exec(*args, **kwargs))
        try:
            return await asyncio.shield(creation)
        except asyncio.CancelledError:
            try:
                proc = await creation
                if proc.returncode is None:
                    try:
                        proc.kill()
                    except ProcessLookupError:
                        pass
                await proc.communicate()
            except OSError:
                pass
            raise

    async def invoke(self, *args: str, input_text: str | None = None, timeout: float = 30) -> str:
        try:
            proc = await self._start_process(
                self.binary, *map(str, args), cwd=self.cwd, env=self.env,
                stdin=asyncio.subprocess.PIPE if input_text is not None else asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            )
        except OSError as exc:
            raise FmsgError(f"Could not start fmsg: {exc}") from exc
        try:
            stdout, stderr = await asyncio.wait_for(
                proc.communicate(None if input_text is None else input_text.encode("utf-8")), timeout
            )
        except (asyncio.TimeoutError, asyncio.CancelledError) as exc:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            await proc.communicate()
            if isinstance(exc, asyncio.CancelledError):
                raise
            raise FmsgError(f"fmsg {' '.join(map(str, args))} timed out after {timeout:g}s") from exc
        if proc.returncode:
            detail = stderr.decode("utf-8", "replace").strip() or stdout.decode("utf-8", "replace").strip()
            raise FmsgError(detail or f"fmsg exited with code {proc.returncode}")
        return stdout.decode("utf-8", "replace")

    async def _json(self, *args: str, input_text: str | None = None):
        result = await self.invoke("--json", *args, input_text=input_text)
        try:
            return json.loads(result)
        except (TypeError, ValueError) as exc:
            raise FmsgError(f"fmsg returned invalid JSON for {args[0] if args else 'command'}") from exc

    async def whoami(self) -> str:
        if self._identity is None:
            result = await self._json("whoami")
            if not isinstance(result, dict) or not result.get("address"):
                raise FmsgError("fmsg whoami returned no address")
            self._identity = str(result["address"])
        return self._identity

    async def _page(self, kind: str, limit: int, offset: int) -> list[dict]:
        command = {"inbox": "list", "received": "list", "list": "list", "sent": "sent"}.get(kind)
        if not command:
            raise ValueError(f"Unknown message list: {kind}")
        result = await self._json(command, "--all", "--limit", str(limit), "--offset", str(offset))
        if not isinstance(result, list):
            raise FmsgError(f"fmsg {command} did not return a message list")
        return [item for item in result if isinstance(item, dict)]

    async def recent(self, kind: str, limit: int = 30, offset: int = 0) -> list[dict]:
        items = await self._page(kind, limit, offset)
        return [m for m in items if not m.get("edit") and m.get("time") is not None]

    async def body(self, message_id: int) -> str:
        # get-data is raw bytes and not JSON, even with --json.
        return await self.invoke("get-data", str(message_id))

    async def participants(self, target: dict) -> tuple[list[str], bool]:
        """Find visible participants in a loaded connected message component.

        Missing parents mean the result might omit participants. Callers must
        show/edit the recipients before sending; graph membership is not
        automatically the right audience for any particular reply.
        """
        identity = (await self.whoami()).casefold()
        messages: dict[int, dict] = {}

        def add(page: list[dict]) -> None:
            for message in page:
                if message.get("edit") or message.get("time") is None:
                    continue
                try:
                    messages[int(message["id"])] = message
                except (KeyError, TypeError, ValueError):
                    continue

        async def scan(kind: str) -> None:
            offset = 0
            while True:
                page = await self._page(kind, 100, offset)
                add(page)
                if len(page) < 100:
                    break
                offset += 100

        await asyncio.gather(scan("inbox"), scan("sent"))
        # Offset pages can shift while scanning; catch up at the front.
        inbox, sent = await asyncio.gather(self._page("inbox", 100, 0), self._page("sent", 100, 0))
        add(inbox)
        add(sent)
        add([target])
        try:
            target_id = int(target["id"])
        except (KeyError, TypeError, ValueError) as exc:
            raise FmsgError("Selected message has no valid ID") from exc

        adjacency: dict[int, set[int]] = {}
        for mid, message in messages.items():
            adjacency.setdefault(mid, set())
            try:
                pid = int(message["pid"]) if message.get("pid") is not None else 0
            except (TypeError, ValueError):
                pid = 0
            if pid > 0:
                adjacency[mid].add(pid)
                adjacency.setdefault(pid, set()).add(mid)
        visited: set[int] = set()
        pending = [target_id]
        while pending:
            current = pending.pop()
            if current in visited:
                continue
            visited.add(current)
            pending.extend(adjacency.get(current, set()) - visited)
        partial = any(mid not in messages for mid in visited)
        addresses: dict[str, str] = {}
        for mid in visited:
            message = messages.get(mid)
            if not message:
                continue
            possible = [message.get("from")]
            possible.extend(message.get("to") or [])
            for batch in message.get("add_to") or []:
                if isinstance(batch, dict):
                    possible.extend(batch.get("to") or [])
            for address in possible:
                if isinstance(address, str) and address.strip() and address.strip().casefold() != identity:
                    address = address.strip()
                    addresses.setdefault(address.casefold(), address)
        return sorted(addresses.values(), key=str.casefold), partial

    async def reply(self, parent_id: int, recipients: list[str], body: str) -> dict:
        recipients = [r.strip() for r in recipients if r.strip()]
        if not recipients:
            raise FmsgError("Select at least one recipient")
        if any("," in r for r in recipients):
            raise FmsgError("Recipient addresses cannot contain commas")
        try:
            created = await self._json("draft", "create", "--pid", str(parent_id), recipients[0], "-", input_text=body)
        except FmsgError as exc:
            raise FmsgError(f"Could not confirm draft creation; check drafts before retrying: {exc}") from exc
        try:
            draft_id = int(created["id"])
        except (KeyError, TypeError, ValueError) as exc:
            raise FmsgError("Draft was created but fmsg returned no valid draft ID; check drafts before retrying") from exc
        try:
            if len(recipients) > 1:
                await self._json("update", "--to", ",".join(recipients), str(draft_id))
            result = await self._json("draft", "send", str(draft_id))
        except FmsgError as exc:
            raise FmsgError(f"Reply failed for draft {draft_id}; check the draft and delivery before retrying: {exc}", draft_id) from exc
        if not isinstance(result, dict):
            raise FmsgError(f"Draft {draft_id} send returned an unexpected response; check delivery before retrying", draft_id)
        return result

    async def send_new(self, recipient: str, topic: str, body: str) -> dict:
        args = ["send"]
        if topic:
            args.extend(["--topic", topic])
        args.extend([recipient, "-"])
        try:
            result = await self._json(*args, input_text=body)
        except FmsgError as exc:
            raise FmsgError(f"Could not confirm sending; check sent messages and drafts before retrying: {exc}") from exc
        if not isinstance(result, dict):
            raise FmsgError("Send returned an unexpected response; check delivery before retrying")
        return result

    async def watch(self) -> AsyncIterator[dict]:
        """Stream fmsg watch events and report process failures; stop on cancellation."""
        while True:
            proc = None
            stderr_task = None
            try:
                proc = await self._start_process(
                    self.binary, "--json", "watch", cwd=self.cwd, env=self.env,
                    stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                assert proc.stderr is not None and proc.stdout is not None
                stderr_task = asyncio.create_task(proc.stderr.read())
                async for line in proc.stdout:
                    try:
                        event = json.loads(line.decode("utf-8"))
                    except (UnicodeError, ValueError):
                        continue
                    if isinstance(event, dict):
                        yield event
                code = await proc.wait()
                stderr = (await stderr_task).decode("utf-8", "replace").strip()
                yield {"type": "status", "status": "disconnected", "error": stderr or f"watch exited ({code})"}
            except OSError as exc:
                yield {"type": "status", "status": "disconnected", "error": str(exc)}
            finally:
                if proc is not None and proc.returncode is None:
                    try:
                        proc.kill()
                    except ProcessLookupError:
                        pass
                    await proc.wait()
                if stderr_task is not None and not stderr_task.done():
                    stderr_task.cancel()
                    await asyncio.gather(stderr_task, return_exceptions=True)
            await asyncio.sleep(3)
