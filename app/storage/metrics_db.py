from __future__ import annotations

import json
import math
import sqlite3
import threading
import time
from pathlib import Path
from typing import Iterable

from app.metrics import MetricSample


class MetricsDB:
    def __init__(self, path: Path, raw_retention_hours: int = 24, retention_days: int = 30):
        self.path = path
        self.raw_retention_hours = raw_retention_hours
        self.retention_days = retention_days
        self._lock = threading.RLock()
        self._initialized = False
        self._series_cache: dict[tuple[str, str], int] = {}
        self._last_cleanup = 0

    def exists(self) -> bool:
        return self.path.exists()

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path, timeout=20, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA temp_store=MEMORY")
        conn.execute("PRAGMA busy_timeout=10000")
        return conn

    def ensure_initialized(self) -> None:
        if self._initialized:
            return
        with self._lock:
            if self._initialized:
                return
            with self._connect() as conn:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS metric_series (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        metric_name TEXT NOT NULL,
                        labels_json TEXT NOT NULL,
                        labels_hash TEXT NOT NULL,
                        created_at INTEGER NOT NULL,
                        UNIQUE(metric_name, labels_hash)
                    );
                    CREATE INDEX IF NOT EXISTS idx_metric_series_name ON metric_series(metric_name);
                    CREATE TABLE IF NOT EXISTS samples_raw (
                        series_id INTEGER NOT NULL,
                        ts INTEGER NOT NULL,
                        value REAL NOT NULL,
                        PRIMARY KEY(series_id, ts)
                    ) WITHOUT ROWID;
                    CREATE INDEX IF NOT EXISTS idx_samples_raw_ts ON samples_raw(ts);
                    CREATE TABLE IF NOT EXISTS samples_1m (
                        series_id INTEGER NOT NULL,
                        bucket_ts INTEGER NOT NULL,
                        min_value REAL NOT NULL,
                        max_value REAL NOT NULL,
                        sum_value REAL NOT NULL,
                        count_value INTEGER NOT NULL,
                        last_value REAL NOT NULL,
                        PRIMARY KEY(series_id, bucket_ts)
                    ) WITHOUT ROWID;
                    CREATE INDEX IF NOT EXISTS idx_samples_1m_ts ON samples_1m(bucket_ts);
                    """
                )
                conn.commit()
            self._initialized = True

    def _series_id(self, conn: sqlite3.Connection, sample: MetricSample, now: int) -> int:
        cache_key = (sample.name, sample.labels_hash)
        cached = self._series_cache.get(cache_key)
        if cached:
            return cached
        row = conn.execute(
            "SELECT id FROM metric_series WHERE metric_name=? AND labels_hash=?",
            cache_key,
        ).fetchone()
        if row:
            series_id = int(row[0])
        else:
            cursor = conn.execute(
                "INSERT INTO metric_series(metric_name,labels_json,labels_hash,created_at) VALUES(?,?,?,?)",
                (sample.name, sample.labels_json, sample.labels_hash, now),
            )
            series_id = int(cursor.lastrowid)
        self._series_cache[cache_key] = series_id
        return series_id

    def write_batch(self, samples: Iterable[MetricSample], timestamp: int | None = None) -> int:
        self.ensure_initialized()
        ts = int(timestamp or time.time())
        bucket = ts - (ts % 60)
        rows = [sample for sample in samples if math.isfinite(sample.value)]
        if not rows:
            return 0
        with self._lock, self._connect() as conn:
            for sample in rows:
                series_id = self._series_id(conn, sample, ts)
                conn.execute(
                    "INSERT OR REPLACE INTO samples_raw(series_id,ts,value) VALUES(?,?,?)",
                    (series_id, ts, sample.value),
                )
                conn.execute(
                    """
                    INSERT INTO samples_1m(series_id,bucket_ts,min_value,max_value,sum_value,count_value,last_value)
                    VALUES(?,?,?,?,?,?,?)
                    ON CONFLICT(series_id,bucket_ts) DO UPDATE SET
                      min_value=MIN(min_value,excluded.min_value),
                      max_value=MAX(max_value,excluded.max_value),
                      sum_value=sum_value+excluded.sum_value,
                      count_value=count_value+1,
                      last_value=excluded.last_value
                    """,
                    (series_id, bucket, sample.value, sample.value, sample.value, 1, sample.value),
                )
            conn.commit()
        self.maybe_cleanup(ts)
        return len(rows)

    def maybe_cleanup(self, now: int | None = None) -> None:
        now = int(now or time.time())
        if now - self._last_cleanup < 3600:
            return
        self.ensure_initialized()
        raw_before = now - self.raw_retention_hours * 3600
        history_before = now - self.retention_days * 86400
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM samples_raw WHERE ts < ?", (raw_before,))
            conn.execute("DELETE FROM samples_1m WHERE bucket_ts < ?", (history_before,))
            conn.execute(
                "DELETE FROM metric_series WHERE id NOT IN (SELECT series_id FROM samples_raw UNION SELECT series_id FROM samples_1m)"
            )
            conn.commit()
        self._last_cleanup = now

    @staticmethod
    def _labels_match(labels: dict[str, str], required_labels: dict[str, str] | None) -> bool:
        return not required_labels or all(labels.get(key) == value for key, value in required_labels.items())

    def _series_rows(
        self,
        conn: sqlite3.Connection,
        metric_name: str,
        required_labels: dict[str, str] | None,
    ) -> list[tuple[int, dict[str, str]]]:
        rows = conn.execute(
            "SELECT id,labels_json FROM metric_series WHERE metric_name=? ORDER BY id",
            (metric_name,),
        ).fetchall()
        result: list[tuple[int, dict[str, str]]] = []
        for row in rows:
            labels = json.loads(row["labels_json"] or "{}")
            if self._labels_match(labels, required_labels):
                result.append((int(row["id"]), labels))
        return result

    def _query_ids(
        self,
        conn: sqlite3.Connection,
        ids: list[int],
        start_ts: int,
        end_ts: int,
        max_points: int,
    ) -> list[dict[str, float | int]]:
        if not ids:
            return []
        duration = max(1, end_ts - start_ts)
        use_rollup = duration > 12 * 3600
        base_step = 60 if use_rollup else 5
        step = max(base_step, math.ceil(duration / max(50, max_points)))
        if use_rollup:
            step = max(60, math.ceil(step / 60) * 60)
        placeholders = ",".join("?" for _ in ids)
        if use_rollup:
            sql = f"""
                SELECT (bucket_ts / ?) * ? AS point_ts,
                       MIN(min_value) AS min_value,
                       MAX(max_value) AS max_value,
                       SUM(sum_value) / SUM(count_value) AS avg_value,
                       MAX(last_value) AS last_value
                FROM samples_1m
                WHERE series_id IN ({placeholders}) AND bucket_ts BETWEEN ? AND ?
                GROUP BY point_ts ORDER BY point_ts
            """
            params = [step, step, *ids, start_ts, end_ts]
        else:
            sql = f"""
                SELECT (ts / ?) * ? AS point_ts,
                       MIN(value) AS min_value,
                       MAX(value) AS max_value,
                       AVG(value) AS avg_value,
                       AVG(value) AS last_value
                FROM samples_raw
                WHERE series_id IN ({placeholders}) AND ts BETWEEN ? AND ?
                GROUP BY point_ts ORDER BY point_ts
            """
            params = [step, step, *ids, start_ts, end_ts]
        rows = conn.execute(sql, params).fetchall()
        return [dict(row) for row in rows]

    def query(
        self,
        metric_name: str,
        start_ts: int,
        end_ts: int,
        required_labels: dict[str, str] | None = None,
        max_points: int = 800,
    ) -> list[dict[str, float | int]]:
        if not self.exists():
            return []
        self.ensure_initialized()
        with self._lock, self._connect() as conn:
            series = self._series_rows(conn, metric_name, required_labels)
            return self._query_ids(conn, [series_id for series_id, _ in series], start_ts, end_ts, max_points)

    def query_series(
        self,
        metric_name: str,
        start_ts: int,
        end_ts: int,
        required_labels: dict[str, str] | None = None,
        max_points: int = 600,
        max_series: int = 32,
    ) -> list[dict]:
        """Return separate labelled series for disks, fans and expansion hardware."""
        if not self.exists():
            return []
        self.ensure_initialized()
        with self._lock, self._connect() as conn:
            series = self._series_rows(conn, metric_name, required_labels)[:max_series]
            return [
                {
                    "labels": labels,
                    "points": self._query_ids(conn, [series_id], start_ts, end_ts, max_points),
                }
                for series_id, labels in series
            ]

    def stats(self) -> dict[str, int | bool]:
        if not self.exists():
            return {"exists": False, "series": 0, "raw_samples": 0, "minute_samples": 0, "size_bytes": 0}
        self.ensure_initialized()
        with self._lock, self._connect() as conn:
            series = conn.execute("SELECT COUNT(*) FROM metric_series").fetchone()[0]
            raw = conn.execute("SELECT COUNT(*) FROM samples_raw").fetchone()[0]
            minute = conn.execute("SELECT COUNT(*) FROM samples_1m").fetchone()[0]
        return {
            "exists": True,
            "series": int(series),
            "raw_samples": int(raw),
            "minute_samples": int(minute),
            "size_bytes": self.path.stat().st_size if self.path.exists() else 0,
        }
