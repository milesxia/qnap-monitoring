"""Regression: RemoteNodeManager.start() must launch the heartbeat monitor.

The class defined ``_run`` twice. The later SSH helper
``_run(connection, argv)`` replaced the monitor loop, so start() raised
TypeError, the lifespan swallowed it and every remote-node API answered 503.
"""
from __future__ import annotations

import ast
import asyncio
import pathlib
import tempfile
import unittest

from app.services.remote_nodes.manager import RemoteNodeManager

APP_ROOT = pathlib.Path(__file__).resolve().parents[1] / "app"


class RemoteNodeManagerStartupTests(unittest.IsolatedAsyncioTestCase):
    async def test_start_launches_heartbeat_monitor(self):
        with tempfile.TemporaryDirectory() as data_dir:
            manager = RemoteNodeManager(data_dir)
            await manager.start()
            await asyncio.sleep(0)
            self.assertIsNotNone(manager._worker)
            self.assertFalse(manager._worker.done())
            await manager.stop()
            self.assertIsNone(manager._worker)


class NoDuplicateMethodTests(unittest.TestCase):
    def test_no_class_in_app_redefines_a_method(self):
        problems = []
        for path in sorted(APP_ROOT.rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for cls in (node for node in ast.walk(tree) if isinstance(node, ast.ClassDef)):
                seen = {}
                for item in cls.body:
                    if not isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        continue
                    decorators = [ast.unparse(d) for d in item.decorator_list]
                    if any(d.endswith((".setter", ".deleter")) or d in {"overload", "typing.overload"} for d in decorators):
                        continue
                    if item.name in seen:
                        problems.append(f"{path.relative_to(APP_ROOT.parent)}:{item.lineno} {cls.name}.{item.name}")
                    seen[item.name] = item.lineno
        self.assertEqual(problems, [])


if __name__ == "__main__":
    unittest.main()
