"""Bounded, transient notification boundary for the optional Hermes adapter.

Notifications are process-local hints for future inventory reconciliation.
Nothing here writes to disk, opens a database, uses the network, or calls a
model. A full queue evicts the oldest cached notification (and counts the
drop) rather than growing without bound; a failing injected consumer is
counted and contained.
"""

from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Optional

MAX_FIELD_CHARS = 128
DEFAULT_CAPACITY = 64
MAX_CAPACITY = 1024

SKILL_TOOLS = frozenset({"skill_manage", "skill_view"})
_UNSET = object()


def clean_field(value: Any) -> Optional[str]:
    if value is None or not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    text = "".join(ch if ch.isprintable() else " " for ch in text)
    return text[:MAX_FIELD_CHARS]


@dataclass(frozen=True)
class Notification:
    kind: str
    action: Optional[str] = None
    skill_name: Optional[str] = None
    provenance: Optional[str] = None
    tool_name: Optional[str] = None
    status: Optional[str] = None

    def to_dict(self) -> dict[str, Optional[str]]:
        return {
            "kind": self.kind,
            "action": self.action,
            "skill_name": self.skill_name,
            "provenance": self.provenance,
            "tool_name": self.tool_name,
            "status": self.status,
        }


def lifecycle_notification(kwargs: dict[str, Any]) -> Notification:
    """Keep only bounded routing metadata from an ``on_skill_lifecycle`` payload."""
    return Notification(
        kind="skill_lifecycle",
        action=clean_field(kwargs.get("action")),
        skill_name=clean_field(kwargs.get("skill_name")),
        provenance=clean_field(kwargs.get("provenance")),
    )


def tool_notification(kwargs: dict[str, Any]) -> Optional[Notification]:
    """Keep only an allowlisted tool name and bounded status for skill tools."""
    tool_name = kwargs.get("tool_name")
    if not isinstance(tool_name, str) or tool_name not in SKILL_TOOLS:
        return None
    return Notification(
        kind="tool_activity",
        tool_name=tool_name,
        status=clean_field(kwargs.get("status")),
    )


class NotificationBoundary:
    """Thread-safe bounded ring buffer with an optional injected consumer."""

    def __init__(self, capacity: int = DEFAULT_CAPACITY,
                 consumer: Optional[Callable[[Notification], Any]] = None) -> None:
        self._lock = threading.Lock()
        self._capacity = self._validated_capacity(capacity)
        self._items: deque[Notification] = deque(maxlen=self._capacity)
        if consumer is not None and not callable(consumer):
            raise TypeError("consumer must be callable or None")
        self._consumer = consumer
        self._emitted = 0
        self._dropped = 0
        self._consumer_errors = 0

    @staticmethod
    def _validated_capacity(capacity: Any) -> int:
        if isinstance(capacity, bool) or not isinstance(capacity, int):
            raise TypeError("capacity must be an integer")
        if capacity < 1 or capacity > MAX_CAPACITY:
            raise ValueError(f"capacity must be between 1 and {MAX_CAPACITY}")
        return capacity

    def configure(self, *, capacity: Optional[int] = None, consumer: Any = _UNSET) -> None:
        new_consumer = self._consumer if consumer is _UNSET else consumer
        if new_consumer is not None and not callable(new_consumer):
            raise TypeError("consumer must be callable or None")
        new_capacity = self._capacity if capacity is None else self._validated_capacity(capacity)
        with self._lock:
            kept = list(self._items)
            if len(kept) > new_capacity:
                removed = len(kept) - new_capacity
                self._dropped += removed
                kept = kept[-new_capacity:]
            self._capacity = new_capacity
            self._items = deque(kept, maxlen=new_capacity)
            self._consumer = new_consumer

    def emit(self, notification: Notification) -> None:
        if not isinstance(notification, Notification):
            raise TypeError("notification must be a Notification")
        consumer: Optional[Callable[[Notification], Any]]
        with self._lock:
            self._emitted += 1
            if len(self._items) >= self._capacity:
                self._dropped += 1
            self._items.append(notification)
            consumer = self._consumer
        if consumer is not None:
            try:
                consumer(notification)
            except Exception:
                with self._lock:
                    self._consumer_errors += 1

    def recent(self, limit: Optional[int] = None) -> list[Notification]:
        with self._lock:
            items = list(self._items)
        if limit is not None:
            if limit < 0:
                raise ValueError("limit must be non-negative")
            items = items[-limit:] if limit else []
        return items

    def recent_dicts(self, limit: Optional[int] = None) -> list[dict[str, Optional[str]]]:
        return [item.to_dict() for item in self.recent(limit)]

    def drain(self) -> list[Notification]:
        with self._lock:
            items = list(self._items)
            self._items.clear()
        return items

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {
                "capacity": self._capacity,
                "emitted": self._emitted,
                "stored": len(self._items),
                "dropped": self._dropped,
                "consumer_errors": self._consumer_errors,
            }


def iter_notification_dicts(items: Iterable[Notification]) -> list[dict[str, Optional[str]]]:
    return [item.to_dict() for item in items]
