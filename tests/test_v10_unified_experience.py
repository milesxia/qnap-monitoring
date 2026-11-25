from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from app.storage.app_db import AppDB

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "frontend/src/App.vue").read_text(encoding="utf-8")
MOBILE = (ROOT / "frontend/src/components/MobilePerformanceVisual.vue").read_text(encoding="utf-8")
MOBILE_CSS = (ROOT / "frontend/src/mobile.css").read_text(encoding="utf-8")
AUTH = (ROOT / "app/api/auth.py").read_text(encoding="utf-8")
DB = (ROOT / "app/storage/app_db.py").read_text(encoding="utf-8")


class V10UnifiedExperienceTests(unittest.TestCase):
    def test_version_starts_v10(self):
        for rel in ["Dockerfile", "docker-compose.yml", ".github/workflows/build-and-push.yml", "frontend/package.json", "frontend/package-lock.json", "app/config.py"]:
            self.assertIn("10.0.0-alpha.2", (ROOT / rel).read_text(encoding="utf-8"))
        self.assertIn("QNAP Monitoring V10", APP)

    def test_account_appearance_sync_is_server_backed_with_local_cache(self):
        self.assertIn('CREATE TABLE IF NOT EXISTS user_preferences', DB)
        self.assertIn('def get_user_preferences', DB)
        self.assertIn('def set_user_preferences', DB)
        self.assertIn('@router.get("/appearance")', AUTH)
        self.assertIn('@router.put("/appearance")', AUTH)
        self.assertIn("api('/api/auth/appearance'", APP)
        self.assertIn('localStorage.setItem(appearanceStorageKey()', APP)
        self.assertIn('refreshAppearanceFromServer', APP)

    def test_preferences_are_isolated_per_user(self):
        with TemporaryDirectory() as tmp:
            db = AppDB(Path(tmp) / "app.db", "lite", "admin", "qnap1234")
            admin = db.authenticate("admin", "qnap1234")
            other = db.create_user("viewer2", "1234567890", "viewer")
            db.set_user_preferences(admin["id"], {"skin": "tech", "density": "standard"})
            db.set_user_preferences(other["id"], {"skin": "light", "density": "spacious"})
            self.assertEqual(db.get_user_preferences(admin["id"])["preferences"]["skin"], "tech")
            self.assertEqual(db.get_user_preferences(other["id"])["preferences"]["skin"], "light")

    def test_mobile_value_is_content_and_container_adaptive_without_ellipsis(self):
        self.assertIn('displayParts', MOBILE)
        self.assertIn('valueSizeClass', MOBILE)
        self.assertIn('metric-value--xlong', MOBILE)
        self.assertIn('@container (max-width: 190px)', MOBILE)
        self.assertNotIn('text-overflow: ellipsis;', MOBILE)
        self.assertIn('text-overflow: clip;', MOBILE)

    def test_mobile_uses_same_dashboard_visual_modes(self):
        for key in ["cpu", "memory", "temperature", "fan", "storage", "network"]:
            self.assertIn(f':mode="effectiveOverviewMode(\'{key}\')"', APP)
        for mode in ["number", "ring", "gauge", "bar", "led", "lcd"]:
            self.assertIn(f"visualMode === '{mode}'", MOBILE)
        self.assertIn("180 + percentage.value * 1.8", MOBILE)
        self.assertNotIn("-90 + percentage.value * 1.8", MOBILE)

    def test_mobile_is_a_shared_theme_layer_not_a_second_theme(self):
        self.assertIn("import './mobile.css'", APP)
        for token in ["var(--skin-accent)", "var(--skin-text)", "var(--skin-border)", "var(--skin-surface-strong)"]:
            self.assertIn(token, MOBILE_CSS + MOBILE)
        self.assertIn('updateBrowserThemeColor', APP)
        self.assertIn('colorScheme', APP)

    def test_phone_tablet_and_safe_area_matrix(self):
        self.assertIn('@media (min-width: 769px) and (max-width: 1024px)', MOBILE_CSS)
        self.assertIn('@media (max-width: 768px)', MOBILE_CSS)
        self.assertIn('@media (max-width: 390px)', MOBILE_CSS)
        self.assertIn('@media (max-width: 340px)', MOBILE_CSS)
        self.assertIn('env(safe-area-inset-bottom', MOBILE_CSS)
        self.assertIn('mobile-nav-icon', APP)
        self.assertIn('<svg', APP)


if __name__ == "__main__":
    unittest.main()
