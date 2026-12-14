import logging
import tempfile
import unittest
from pathlib import Path

from app.services import panel_log


class PanelLogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name) / "logs"
        self.handler = panel_log.PanelLog(self.folder)
        self.logger = logging.getLogger("qnap.docker.test")
        self.logger.addHandler(self.handler)
        self.logger.setLevel(logging.INFO)
        self.logger.propagate = False

    def tearDown(self):
        self.logger.removeHandler(self.handler)
        self.tmp.cleanup()

    def test_records_are_filtered_redacted_and_kept_across_restarts(self):
        self.logger.info("container.start finished")
        self.logger.warning("pull failed password=hunter2 via http://me:pw@proxy:8080")
        logging.getLogger("uvicorn.access").addHandler(self.handler)
        logging.getLogger("uvicorn.access").warning("GET / 200")
        logging.getLogger("uvicorn.access").removeHandler(self.handler)

        items = self.handler.query()
        self.assertEqual(len(items), 2, "access log lines are not kept")
        self.assertEqual(items[0]["source"], "docker")
        self.assertNotIn("hunter2", items[1]["message"])
        self.assertNotIn(":pw@", items[1]["message"])
        self.assertEqual([item["level"] for item in self.handler.query(level="warning")], ["WARNING"])
        self.assertEqual(len(self.handler.query(text="CONTAINER")), 1)
        self.assertEqual(self.handler.query(since_id=items[0]["id"])[0]["id"], items[1]["id"])
        self.assertEqual((self.folder / "panel.log").stat().st_mode & 0o777, 0o600)

        reloaded = panel_log.PanelLog(self.folder)
        self.assertEqual([item["message"] for item in reloaded.query()], [item["message"] for item in items])
        self.assertIn("[docker] container.start finished", reloaded.export_text())

        reloaded.clear()
        self.assertEqual(reloaded.query(), [])
        self.assertFalse((self.folder / "panel.log").exists())

    def test_file_rotates(self):
        big = "x" * 1500
        for _ in range(900):
            self.logger.info(big)
        self.assertTrue((self.folder / "panel.log.1").exists())
        self.assertLess((self.folder / "panel.log").stat().st_size, panel_log.MAX_FILE_BYTES + 4000)


if __name__ == "__main__":
    unittest.main()
