"""Group locally available fmsg messages and search their loaded contents.

The server exposes parent IDs, not a definitive list of conversations.  These
helpers therefore group only what is available to the current account and mark
components with missing or cyclic ancestry as partial.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
import math
from typing import Any


def _message_id(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        try:
            number = int(value)
        except ValueError:
            return None
        return number if number > 0 else None
    return None


def _time(message: Mapping[str, Any]) -> float:
    try:
        value = float(message.get("time") or 0)
        return value if math.isfinite(value) else 0.0
    except (TypeError, ValueError, OverflowError):
        return 0.0


def _record_rank(message: Mapping[str, Any]) -> tuple[int, str]:
    """Prefer the most informative duplicate, with a stable tie breaker."""
    count = sum(value is not None and value != "" and value != [] for value in message.values())
    return count, repr(sorted((str(k), repr(v)) for k, v in message.items()))


def group_threads(messages: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Return conversation components ordered by newest activity.

    Each result is ``{root, messages, last_activity, partial}``. ``root`` is
    an integer message ID; when a parent is missing it is the missing ID.
    ``messages`` contains each valid ID once, sorted by time then ID. Siblings
    sharing a missing parent remain together. Cycles and malformed parent
    links are marked partial because they cannot establish a reliable root.
    Invalid message IDs are ignored.
    """
    by_id: dict[int, Mapping[str, Any]] = {}
    for message in messages:
        if not isinstance(message, Mapping):
            continue
        mid = _message_id(message.get("id"))
        if mid is None:
            continue
        if mid not in by_id or _record_rank(message) > _record_rank(by_id[mid]):
            by_id[mid] = message

    parents: dict[int, int] = {}

    def find(node: int) -> int:
        parents.setdefault(node, node)
        while parents[node] != node:
            parents[node] = parents[parents[node]]
            node = parents[node]
        return node

    def union(a: int, b: int) -> None:
        a, b = find(a), find(b)
        if a != b:
            # Root choice must not depend on the order in which pages arrive.
            parents[max(a, b)] = min(a, b)

    for mid, message in by_id.items():
        find(mid)
        parent = _message_id(message.get("pid"))
        if parent is not None:
            union(mid, parent)

    groups: dict[int, list[int]] = {}
    for mid in by_id:
        groups.setdefault(find(mid), []).append(mid)

    threads: list[dict[str, Any]] = []
    for members in groups.values():
        missing = set()
        natural_roots = set()
        parent_of: dict[int, int] = {}
        invalid_parent = False
        for mid in members:
            raw_parent = by_id[mid].get("pid")
            parent = _message_id(raw_parent)
            if parent is None:
                natural_roots.add(mid)
                if by_id[mid].get("has_pid") or raw_parent not in (None, 0, "0", ""):
                    invalid_parent = True
            else:
                parent_of[mid] = parent
                if parent not in by_id:
                    missing.add(parent)

        # Follow each chain once; invalid cycles should not claim a complete
        # thread or cause an infinite loop.
        done: set[int] = set()
        cyclic = False
        for mid in members:
            visiting: set[int] = set()
            node = mid
            while node in parent_of and node not in done:
                if node in visiting:
                    cyclic = True
                    break
                visiting.add(node)
                node = parent_of[node]
            done.update(visiting)

        root = min(missing or natural_roots or set(members))
        ordered = sorted((by_id[mid] for mid in members), key=lambda m: (_time(m), _message_id(m.get("id"))))
        threads.append({
            "root": root,
            "messages": ordered,
            "last_activity": max((_time(message) for message in ordered), default=0.0),
            "partial": bool(missing) or cyclic or invalid_parent,
        })
    return sorted(threads, key=lambda t: (-t["last_activity"], -max(_message_id(m.get("id")) for m in t["messages"]), t["root"]))


def message_matches(message: Mapping[str, Any], query: str, bodies: Mapping[Any, str] | None = None) -> bool:
    """Search metadata and cached body only; never download message content."""
    needle = (query or "").strip().casefold()
    if not needle:
        return True
    fields = [message.get("from"), message.get("topic")]
    recipients = message.get("to") or []
    if isinstance(recipients, (tuple, list)):
        fields.extend(recipients)
    for batch in message.get("add_to") or []:
        if isinstance(batch, Mapping) and isinstance(batch.get("to"), (tuple, list)):
            fields.extend(batch["to"])
    if bodies is not None:
        mid = _message_id(message.get("id"))
        if mid is not None:
            body = bodies.get(str(mid), bodies.get(mid))
            fields.append(body)
    return any(isinstance(field, str) and needle in field.casefold() for field in fields)


def search_threads(threads: Iterable[Mapping[str, Any]], query: str, bodies: Mapping[Any, str] | None = None) -> list[Mapping[str, Any]]:
    """Return only threads with a matching loaded message, preserving order."""
    return [thread for thread in threads if any(message_matches(m, query, bodies) for m in thread.get("messages", []))]
