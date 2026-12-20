"""Observer-only Hermes adapter for Hermes Skill Manager.

Installed as a standalone profile plugin directory. Registers only observer
hooks, never policy/control hooks or middleware. Notifications are bounded,
transient and process-local: there is no durable transport in this slice.
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Optional

from .notifications import (
    DEFAULT_CAPACITY,
    Notification,
    NotificationBoundary,
    lifecycle_notification,
    tool_notification,
)

logger = logging.getLogger(__name__)

HOOK_NAMES = ("on_skill_lifecycle", "post_tool_call")
_boundary = NotificationBoundary(capacity=DEFAULT_CAPACITY)
_registered_hooks: list[str] = []
_registration_failures: list[str] = []


def get_boundary() -> NotificationBoundary:
    return _boundary


def configure_boundary(*, capacity: Optional[int] = None, consumer: Any = None) -> None:
    """Inject a test consumer or adjust the bounded capacity.

    Production registration uses the module default: capacity 64, no consumer.
    """
    _boundary.configure(capacity=capacity, consumer=consumer)


def reset_boundary(capacity: int = DEFAULT_CAPACITY,
                   consumer: Optional[Callable[[Notification], Any]] = None) -> None:
    global _boundary
    _boundary = NotificationBoundary(capacity=capacity, consumer=consumer)


def recent_notifications(limit: Optional[int] = None) -> list[Notification]:
    return _boundary.recent(limit)


def notification_stats() -> dict[str, int]:
    return _boundary.stats()


def registration_state() -> dict[str, list[str]]:
    return {
        "registered": list(_registered_hooks),
        "failed": list(_registration_failures),
    }


def _emit(notification: Optional[Notification]) -> None:
    if notification is None:
        return
    try:
        _boundary.emit(notification)
    except Exception:
        # One malformed hint must never escape into Hermes or affect native work.
        logger.warning("hermes-skill-manager adapter dropped an unreadable notification")


def on_skill_lifecycle(**kwargs: Any) -> None:
    try:
        _emit(lifecycle_notification(kwargs))
    except Exception:
        logger.warning("hermes-skill-manager adapter contained a lifecycle exception")
    return None


def on_post_tool_call(**kwargs: Any) -> None:
    try:
        _emit(tool_notification(kwargs))
    except Exception:
        logger.warning("hermes-skill-manager adapter contained a post-tool exception")
    return None


_CALLBACKS = {
    "on_skill_lifecycle": on_skill_lifecycle,
    "post_tool_call": on_post_tool_call,
}


def register(ctx: Any) -> None:
    """Register minimal observer hooks; tolerate missing or failing hooks."""
    _registered_hooks.clear()
    _registration_failures.clear()
    register_hook = getattr(ctx, "register_hook", None)
    if not callable(register_hook):
        logger.warning("hermes-skill-manager adapter: plugin context lacks register_hook")
        return None
    for hook_name in HOOK_NAMES:
        try:
            register_hook(hook_name, _CALLBACKS[hook_name])
            _registered_hooks.append(hook_name)
        except Exception as exc:
            _registration_failures.append(hook_name)
            logger.warning(
                "hermes-skill-manager adapter: could not register %s (%s)",
                hook_name,
                type(exc).__name__,
            )
    return None
