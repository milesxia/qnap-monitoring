from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from app.storage.docker_db import DockerDB
from app.main import app


class DockerDBScaffoldTests(unittest.TestCase):
    def test_additive_migration_preserves_existing_tables(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "app.db"
            with sqlite3.connect(path) as conn:
                conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT)")
                conn.execute("INSERT INTO users(username) VALUES('existing-admin')")
                conn.commit()

            db = DockerDB(path)
            db.initialize()
            db.initialize()

            with sqlite3.connect(path) as conn:
                self.assertEqual(conn.execute("SELECT username FROM users").fetchone()[0], "existing-admin")
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM v11_schema_migrations").fetchone()[0], 1)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM v11_docker_nodes").fetchone()[0], 0)

    def test_schema_status_is_ready_and_additive(self):
        with tempfile.TemporaryDirectory() as temp:
            db = DockerDB(Path(temp) / "app.db")
            status = db.schema_status()
            self.assertTrue(status["ready"])
            self.assertEqual(status["schema_version"], 1)
            self.assertIn("v11_docker_nodes", status["tables"])
            self.assertIn("v11_docker_apps", status["tables"])
            self.assertIn("v11_docker_tasks", status["tables"])
            self.assertIn("v11_agent_credentials", status["tables"])

    def test_node_listing_does_not_expose_credentials(self):
        with tempfile.TemporaryDirectory() as temp:
            db = DockerDB(Path(temp) / "app.db")
            self.assertEqual(db.list_nodes(), [])
            with sqlite3.connect(db.path) as conn:
                columns = {row[1] for row in conn.execute("PRAGMA table_info(v11_agent_credentials)")}
            self.assertIn("token_hash", columns)
            self.assertNotIn("token", columns)


class DockerRouterScaffoldTests(unittest.TestCase):
    def test_authenticated_docker_scaffold_routes_are_registered(self):
        paths = {getattr(route, "path", "") for route in app.routes}
        self.assertIn("/api/docker/status", paths)
        self.assertIn("/api/docker/nodes", paths)


if __name__ == "__main__":
    unittest.main()
