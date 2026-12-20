"""Unit tests for the optional Hermes observer adapter boundary."""

from __future__ import annotations

import json
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from hermes_skill_manager import adapter_plugin  # noqa: E402
from hermes_skill_manager.adapter import (  # noqa: E402
    ADAPTER_FILES, ADAPTER_NAME, adapter_source_dir, parse_manifest_fields, validate_adapter_tree,
)
from hermes_skill_manager.adapter_plugin.notifications import (  # noqa: E402
    MAX_CAPACITY, MAX_FIELD_CHARS, Notification, NotificationBoundary, clean_field,
    lifecycle_notification, tool_notification,
)


class ManifestTests(unittest.TestCase):
    def test_manifest_is_supported_plugin_v2_observer_only(self) -> None:
        source = adapter_source_dir()
        self.assertEqual(sorted(p.name for p in source.iterdir() if p.is_file()),
                         sorted(ADAPTER_FILES))
        fields = parse_manifest_fields((source / "plugin.yaml").read_text(encoding="utf-8"))
        self.assertEqual(fields["name"], ADAPTER_NAME)
        self.assertEqual(fields["manifest_version"], "2")
        self.assertEqual(fields["api_version"], "1")
        self.assertEqual(fields["version"], "0.1.0")
        text = (source / "plugin.yaml").read_text(encoding="utf-8")
        self.assertIn("on_skill_lifecycle", text)
        self.assertIn("post_tool_call", text)
        self.assertNotIn("pre_tool_call", text)
        self.assertNotIn("register_middleware", (source / "__init__.py").read_text(encoding="utf-8"))
        valid, _, detail = validate_adapter_tree(source)
        self.assertTrue(valid, detail)

    def test_manifest_rejects_wrong_values(self) -> None:
        source = adapter_source_dir()
        valid, fields, detail = validate_adapter_tree(source)
        self.assertTrue(valid)
        self.assertEqual(fields["name"], ADAPTER_NAME)
        bad = parse_manifest_fields("name: other\nversion: 0.1.0\n")
        self.assertEqual(bad["name"], "other")


class RegistrationTests(unittest.TestCase):
    def test_registers_only_minimal_observer_hooks(self) -> None:
        calls = []

        class Ctx:
            def register_hook(self, name, callback):
                calls.append((name, callback))
            def register_middleware(self, *args, **kwargs):
                raise AssertionError("middleware must not be registered")

        adapter_plugin.register(Ctx())
        self.assertEqual([name for name, _ in calls], ["on_skill_lifecycle", "post_tool_call"])
        self.assertEqual(adapter_plugin.registration_state(),
                         {"registered": ["on_skill_lifecycle", "post_tool_call"], "failed": []})
        for _, callback in calls:
            self.assertIsNone(callback())

    def test_missing_or_failing_hooks_are_tolerated(self) -> None:
        adapter_plugin.register(object())
        self.assertEqual(adapter_plugin.registration_state()["registered"], [])

        calls = []

        class PartialCtx:
            def register_hook(self, name, callback):
                if name == "on_skill_lifecycle":
                    raise KeyError("hook unavailable")
                calls.append(name)

        adapter_plugin.register(PartialCtx())
        self.assertEqual(calls, ["post_tool_call"])
        self.assertEqual(adapter_plugin.registration_state(),
                         {"registered": ["post_tool_call"], "failed": ["on_skill_lifecycle"]})


class NotificationBoundaryTests(unittest.TestCase):
    def test_field_cleaning_is_bounded_and_drops_non_strings(self) -> None:
        self.assertIsNone(clean_field(None))
        self.assertIsNone(clean_field(123))
        self.assertIsNone(clean_field({"secret": "value"}))
        self.assertIsNone(clean_field("   "))
        long_value = "x" * (MAX_FIELD_CHARS + 50)
        self.assertEqual(len(clean_field(long_value)), MAX_FIELD_CHARS)
        self.assertEqual(clean_field("a\nb\x00c"), "a b c")

    def test_allowlisted_notifications_drop_raw_content(self) -> None:
        lifecycle = lifecycle_notification({
            "action": "patched",
            "skill_name": "example-skill",
            "provenance": "learn",
            "session_id": "sensitive-session",
            "task_id": "sensitive-task",
            "args": {"content": "RAW BODY"},
            "result": "RAW RESULT",
        })
        self.assertEqual(lifecycle.to_dict(), {
            "kind": "skill_lifecycle",
            "action": "patched",
            "skill_name": "example-skill",
            "provenance": "learn",
            "tool_name": None,
            "status": None,
        })
        dumped = json.dumps(lifecycle.to_dict())
        for forbidden in ("sensitive-session", "sensitive-task", "RAW BODY", "RAW RESULT"):
            self.assertNotIn(forbidden, dumped)

        self.assertIsNone(tool_notification({"tool_name": "terminal", "args": {"command": "rm -rf"}}))
        self.assertIsNone(tool_notification({"tool_name": 123}))
        tool = tool_notification({"tool_name": "skill_manage", "status": "ok",
                                  "args": {"operations": [{"content": "RAW"}]},
                                  "result": "RAW"})
        self.assertEqual(tool.to_dict(), {
            "kind": "tool_activity", "action": None, "skill_name": None,
            "provenance": None, "tool_name": "skill_manage", "status": "ok",
        })
        self.assertNotIn("RAW", json.dumps(tool.to_dict()))

    def test_bounded_queue_counts_drops_and_stays_bounded(self) -> None:
        boundary = NotificationBoundary(capacity=2)
        for index in range(5):
            boundary.emit(Notification(kind="skill_lifecycle", action=f"a{index}"))
        stats = boundary.stats()
        self.assertEqual(stats, {"capacity": 2, "emitted": 5, "stored": 2,
                                 "dropped": 3, "consumer_errors": 0})
        self.assertEqual([item.action for item in boundary.recent()], ["a3", "a4"])
        self.assertEqual([item.action for item in boundary.recent(1)], ["a4"])
        drained = boundary.drain()
        self.assertEqual(len(drained), 2)
        self.assertEqual(boundary.stats()["stored"], 0)

    def test_consumer_exception_is_contained(self) -> None:
        seen = []

        def consumer(item):
            seen.append(item.action)
            raise RuntimeError("consumer failure")

        boundary = NotificationBoundary(capacity=4, consumer=consumer)
        boundary.emit(Notification(kind="tool_activity", tool_name="skill_view", status="ok"))
        stats = boundary.stats()
        self.assertEqual(seen, [None])
        self.assertEqual(stats["emitted"], 1)
        self.assertEqual(stats["stored"], 1)
        self.assertEqual(stats["consumer_errors"], 1)

    def test_capacity_validation_and_reconfiguration(self) -> None:
        for bad in (0, -1, MAX_CAPACITY + 1, True, "3", 1.5):
            with self.assertRaises((TypeError, ValueError)):
                NotificationBoundary(capacity=bad)
        with self.assertRaises(TypeError):
            NotificationBoundary(consumer="not-callable")
        boundary = NotificationBoundary(capacity=4)
        for index in range(4):
            boundary.emit(Notification(kind="skill_lifecycle", action=str(index)))
        boundary.configure(capacity=2)
        self.assertEqual(boundary.stats()["stored"], 2)
        self.assertEqual(boundary.stats()["dropped"], 2)
        boundary.configure(consumer=lambda item: None)
        boundary.emit(Notification(kind="skill_lifecycle", action="last"))
        self.assertEqual(boundary.stats()["stored"], 2)

    def test_concurrent_emits_remain_bounded(self) -> None:
        boundary = NotificationBoundary(capacity=8)

        def worker():
            for index in range(40):
                boundary.emit(Notification(kind="skill_lifecycle", action=f"{index}"))

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        stats = boundary.stats()
        self.assertEqual(stats["emitted"], 160)
        self.assertEqual(stats["stored"], 8)
        self.assertEqual(stats["dropped"], 152)

    def test_callback_exception_is_contained(self) -> None:
        adapter_plugin.reset_boundary()
        original = adapter_plugin.lifecycle_notification

        def broken(kwargs):
            raise RuntimeError("internal adapter failure")

        adapter_plugin.lifecycle_notification = broken
        try:
            self.assertIsNone(adapter_plugin.on_skill_lifecycle(action="patched"))
            self.assertEqual(adapter_plugin.notification_stats()["emitted"], 0)
        finally:
            adapter_plugin.lifecycle_notification = original

    def test_module_callbacks_contain_missing_fields_and_consumer_errors(self) -> None:
        adapter_plugin.reset_boundary(capacity=2, consumer=lambda item: (_ for _ in ()).throw(ValueError("x")))
        self.assertIsNone(adapter_plugin.on_skill_lifecycle())
        self.assertIsNone(adapter_plugin.on_post_tool_call())
        self.assertIsNone(adapter_plugin.on_skill_lifecycle(action="created", skill_name="s"))
        self.assertIsNone(adapter_plugin.on_post_tool_call(tool_name="skill_view", status="ok"))
        self.assertEqual(len(adapter_plugin.recent_notifications()), 2)
        self.assertGreater(adapter_plugin.notification_stats()["dropped"], 0)
        self.assertGreater(adapter_plugin.notification_stats()["consumer_errors"], 0)
        adapter_plugin.reset_boundary()

    def test_adapter_sources_have_no_forbidden_imports_or_calls(self) -> None:
        source = adapter_source_dir()
        text = "\n".join((source / name).read_text(encoding="utf-8")
                         for name in ("__init__.py", "notifications.py"))
        for forbidden in ("import hermes", "from hermes", "sqlite3", "requests",
                          "urllib", "socket", "open(", "Path(", "os.environ",
                          "pre_tool_call", "pre_llm_call", "register_middleware"):
            self.assertNotIn(forbidden, text, forbidden)


if __name__ == "__main__":
    unittest.main()
