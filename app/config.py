from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    data_dir: Path = Path(os.environ.get("QNAP_DATA_DIR", "/data"))
    hostname: str = os.environ.get("QNAP_HOSTNAME", "QNAP-NAS")
    default_mode: str = os.environ.get("QNAP_DEFAULT_MODE", "lite").lower()
    admin_user: str = os.environ.get("QNAP_ADMIN_USER", "qnap")
    admin_password: str = os.environ.get("QNAP_ADMIN_PASSWORD", "qnap1234")
    session_hours: int = max(1, int(os.environ.get("QNAP_SESSION_HOURS", "12")))
    cookie_secure: bool = os.environ.get("QNAP_COOKIE_SECURE", "false").lower() in {"1", "true", "yes", "on"}
    openapi_enabled: bool = os.environ.get("QNAP_OPENAPI_ENABLED", "false").lower() in {"1", "true", "yes", "on"}
    retention_days: int = max(1, int(os.environ.get("QNAP_HISTORY_RETENTION_DAYS", "30")))
    raw_retention_hours: int = max(1, int(os.environ.get("QNAP_RAW_RETENTION_HOURS", "24")))
    web_port: int = int(os.environ.get("QNAP_WEB_PORT", "3000"))
    version: str = os.environ.get("QNAP_MONITORING_VERSION", "10.0.0-alpha.2")

    @property
    def app_db(self) -> Path:
        return self.data_dir / "app.db"

    @property
    def metrics_db(self) -> Path:
        return self.data_dir / "metrics.db"

    @property
    def frontend_dir(self) -> Path:
        return Path(os.environ.get("QNAP_FRONTEND_DIR", "/app/frontend"))


settings = Settings()
