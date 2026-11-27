from __future__ import annotations

import asyncio
import unittest
from pathlib import Path

from app.services.module_registry import ModuleRegistry


class ModuleRegistryTests(unittest.TestCase):
    def test_register_and_start_in_dependency_order(self):
        calls = []
        registry = ModuleRegistry()
        registry.register("database", start=lambda: calls.append("database"))
        async def start_worker():
            calls.append("worker")
        registry.register("worker", start=start_worker, dependencies=("database",))
        result = asyncio.run(registry.start_all())
        self.assertEqual(calls, ["database", "worker"])
        self.assertEqual(result["state"], "ready")

    def test_stop_in_reverse_dependency_order(self):
        calls = []
        registry = ModuleRegistry()
        registry.register("database", start=lambda: None, stop=lambda: calls.append("database"))
        registry.register("worker", start=lambda: None, stop=lambda: calls.append("worker"), dependencies=("database",))
        asyncio.run(registry.start_all())
        asyncio.run(registry.stop_all())
        self.assertEqual(calls, ["worker", "database"])

    def test_duplicate_name_is_rejected(self):
        registry = ModuleRegistry()
        registry.register("database")
        with self.assertRaises(ValueError):
            registry.register("database")

    def test_unknown_dependency_is_rejected_before_start(self):
        registry = ModuleRegistry()
        registry.register("worker", dependencies=("database",))
        with self.assertRaisesRegex(ValueError, "unknown module dependency"):
            asyncio.run(registry.start_all())

    def test_dependency_cycle_is_rejected(self):
        registry = ModuleRegistry()
        registry.register("alpha", dependencies=("beta",))
        registry.register("beta", dependencies=("alpha",))
        with self.assertRaisesRegex(ValueError, "cycle"):
            asyncio.run(registry.start_all())

    def test_failed_start_rolls_back_started_modules(self):
        calls = []
        registry = ModuleRegistry()
        registry.register("database", start=lambda: calls.append("start-db"), stop=lambda: calls.append("stop-db"))
        def fail():
            calls.append("fail-worker")
            raise RuntimeError("expected test failure")
        registry.register("worker", start=fail, dependencies=("database",))
        with self.assertRaisesRegex(RuntimeError, "worker"):
            asyncio.run(registry.start_all())
        self.assertEqual(calls, ["start-db", "fail-worker", "stop-db"])
        self.assertEqual(registry.snapshot()["state"], "failed")

    def test_healthcheck_error_does_not_leak_exception_text(self):
        registry = ModuleRegistry()
        registry.register("database", start=lambda: None, healthcheck=lambda: (_ for _ in ()).throw(RuntimeError("secret token abc")))
        asyncio.run(registry.start_all())
        snapshot = registry.snapshot()
        self.assertEqual(snapshot["modules"][0]["health"]["available"], False)
        self.assertEqual(snapshot["modules"][0]["health"]["error"], "RuntimeError")
        self.assertNotIn("secret", str(snapshot))

    def test_async_and_sync_callbacks_are_supported(self):
        calls = []
        registry = ModuleRegistry()
        async def start():
            calls.append("async")
        registry.register("service", start=start, stop=lambda: calls.append("sync-stop"))
        asyncio.run(registry.start_all())
        asyncio.run(registry.stop_all())
        self.assertEqual(calls, ["async", "sync-stop"])

    def test_repeated_start_is_idempotent_for_ready_modules(self):
        calls = []
        registry = ModuleRegistry()
        registry.register("database", start=lambda: calls.append("start"))
        asyncio.run(registry.start_all())
        asyncio.run(registry.start_all())
        self.assertEqual(calls, ["start"])

    def test_invalid_module_name_is_rejected(self):
        registry = ModuleRegistry()
        with self.assertRaises(ValueError):
            registry.register("../bad")

    def test_snapshot_contains_no_callback_or_secret_values(self):
        registry = ModuleRegistry()
        registry.register("database", metadata={"kind": "sqlite"})
        snapshot = registry.snapshot()
        self.assertEqual(snapshot["modules"][0]["metadata"], {"kind": "sqlite"})
        self.assertNotIn("start", snapshot["modules"][0])

    def test_metadata_secrets_are_redacted(self):
        registry = ModuleRegistry()
        registry.register("database", metadata={"kind": "sqlite", "api_token": "must-not-leak"})
        snapshot = registry.snapshot()
        self.assertEqual(snapshot["modules"][0]["metadata"]["api_token"], "[REDACTED]")
        self.assertNotIn("must-not-leak", str(snapshot))

    def test_failed_module_cleanup_callback_is_attempted(self):
        calls = []
        registry = ModuleRegistry()
        def fail_start():
            calls.append("start")
            raise RuntimeError("secret-bearing exception")
        def cleanup():
            calls.append("cleanup")
        registry.register("service", start=fail_start, stop=cleanup)
        with self.assertRaisesRegex(RuntimeError, "service"):
            asyncio.run(registry.start_all())
        self.assertEqual(calls, ["start", "cleanup"])
        self.assertNotIn("secret-bearing", str(registry.snapshot()))



if __name__ == "__main__":
    unittest.main()
