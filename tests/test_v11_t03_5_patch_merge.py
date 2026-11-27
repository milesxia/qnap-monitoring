from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class T035MergeSafetyTests(unittest.TestCase):
    def test_v10_application_lifespan_and_routers_are_preserved(self):
        source = (ROOT / "app/main.py").read_text(encoding="utf-8")
        for marker in (
            "from app.api import auth, dashboard, docker, history, system, users",
            "from app.collectors.manager import CollectorManager",
            "app.state.collectors = CollectorManager(",
            "await app.state.collectors.start()",
            "await app.state.collectors.stop()",
            "app.include_router(auth.router)",
            "app.include_router(dashboard.router)",
            "app.include_router(docker.router)",
            "app.include_router(history.router)",
            "app.include_router(system.router)",
            "app.include_router(users.router)",
            "@app.middleware(\"http\")",
            "@app.get(\"/api/health\")",
        ):
            self.assertIn(marker, source)
        self.assertIn("DockerImageOperations", source)
        self.assertIn("docker_image_operations.register(app.state.docker_tasks)", source)

    def test_existing_container_and_insights_routes_are_preserved(self):
        source = (ROOT / "app/api/docker.py").read_text(encoding="utf-8")
        for marker in (
            '@router.post("/containers/{container_id}/start"',
            '@router.post("/containers/{container_id}/stop"',
            '@router.post("/containers/{container_id}/restart"',
            '@router.get("/containers/{container_id}/stats")',
            '@router.get("/containers/{container_id}/logs")',
            '@router.get("/images/detail")',
            '@router.post("/images/pull"',
            '@router.post("/images/remove"',
        ):
            self.assertIn(marker, source)


if __name__ == "__main__":
    unittest.main()
