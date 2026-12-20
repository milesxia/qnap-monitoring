"""alpha.6: records that only ever grew are pruned; migration copies stay bounded
(EVALUATION.md ST2, B5)."""
from __future__ import annotations

import os
import sqlite3
import time
from pathlib import Path

from app.services.housekeeping import DAY, Housekeeping, prune_app_db
from app.services.remote_nodes.audit_support import verify_audit_chain
from app.services.security_center.store import SecurityStore
from app.storage import migration_backup
from app.storage.app_db import AppDB
from app.storage.automation_schedule_db import AutomationScheduleStore
from app.storage.navigation_identity_db import NavigationIdentityStore
from app.storage.notification_store import NotificationStore

NOW = 1_800_000_000
OLD = NOW - 200 * DAY
RECENT = NOW - 10 * DAY


def _app_db(tmp_path: Path) -> Path:
    path = tmp_path / "app.db"
    AppDB(path, "lite", "qnap", "pass-12345678")
    NotificationStore(path)
    AutomationScheduleStore(path).initialize()
    NavigationIdentityStore(path).initialize()
    from app.services.automation_update_store import AutomationUpdateStore
    AutomationUpdateStore(path).initialize()
    return path


def test_old_finished_records_go_and_everything_else_stays(tmp_path):
    path = _app_db(tmp_path)
    with sqlite3.connect(path) as db:
        for created in (OLD, RECENT):
            db.execute("INSERT INTO audit_logs(user_id,username,action,detail,created_at) VALUES(1,'qnap','x','',?)", (created,))
        for index, (status, created) in enumerate((("delivered", OLD), ("failed", OLD), ("pending", OLD), ("retry", OLD), ("delivered", RECENT))):
            db.execute("""INSERT INTO notification_deliveries(delivery_id,event_id,channel_id,event_type,payload_json,status,created_at)
                          VALUES(?,?,?,?,?,?,?)""", (f"d{index}", "e", "c", "t", "{}", status, created))
        for index, finished in enumerate((OLD, None, RECENT)):
            db.execute("""INSERT INTO automation_schedule_runs(run_id,schedule_id,scheduled_for,status,created_at,finished_at)
                          VALUES(?,?,?,?,?,?)""", (f"r{index}", "s", OLD + index, "done" if finished else "running", OLD, finished))
            db.execute("""INSERT INTO automation_update_runs(run_id,plan_id,container_id_before,old_image_id,new_image_id,status,created_at,finished_at)
                          VALUES(?,?,?,?,?,?,?,?)""", (f"u{index}", "p", "c", "a", "b", "done" if finished else "running", OLD, finished))
        for card, count in (("card-a", 230), ("card-b", 5)):
            for index in range(count):
                db.execute("""INSERT INTO navigation_container_identity_history(card_id,old_container_id,new_container_id,reason,created_at)
                              VALUES(?,?,?,?,?)""", (card, f"o{index}", f"n{index}", "recreated", OLD + index))
    removed = prune_app_db(path, NOW)
    assert removed == {"audit_logs": 1, "notification_deliveries": 2, "automation_schedule_runs": 1,
                       "automation_update_runs": 1, "navigation_container_identity_history": 30}
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT created_at FROM audit_logs").fetchall() == [(RECENT,)]
        assert sorted(row[0] for row in db.execute("SELECT status FROM notification_deliveries")) == ["delivered", "pending", "retry"]
        assert sorted(row[0] for row in db.execute("SELECT run_id FROM automation_schedule_runs")) == ["r1", "r2"]
        assert sorted(row[0] for row in db.execute("SELECT run_id FROM automation_update_runs")) == ["u1", "u2"]
        kept = db.execute("SELECT card_id, COUNT(*), MIN(old_container_id) FROM navigation_container_identity_history GROUP BY card_id").fetchall()
        assert sorted(kept) == [("card-a", 200, "o100"), ("card-b", 5, "o0")]
    assert prune_app_db(path, NOW) == {}


def test_missing_database_and_tables_are_skipped(tmp_path):
    assert prune_app_db(tmp_path / "absent.db", NOW) == {}
    path = tmp_path / "bare.db"
    sqlite3.connect(path).close()
    assert prune_app_db(path, NOW) == {}


def test_security_audit_prune_keeps_the_chain_checkable(tmp_path):
    store = SecurityStore(tmp_path)
    for index in range(5):
        store.audit(actor="admin", role="admin", action=f"old.{index}", target="t", result="success")
    with store.connection() as db:
        db.execute("UPDATE sc_audit SET created_at=?", (OLD,))
    store.audit(actor="admin", role="admin", action="recent", target="t", result="success")
    assert store.prune_audit(NOW - 365 * DAY) == 0
    assert store.prune_audit(NOW - 30 * DAY) == 5
    result = verify_audit_chain(store)
    assert result["valid"] is True, result
    assert result["checked"] == 2  # the recent event and the record of the cut
    assert result["anchor"] != "0" * 64
    with store.connection() as db:
        actions = [row[0] for row in db.execute("SELECT action FROM sc_audit ORDER BY sequence")]
    assert actions == ["recent", "audit.pruned"]
    # New events still link on; a second prune that empties the table still verifies.
    store.audit(actor="admin", role="admin", action="later", target="t", result="success")
    with store.connection() as db:
        db.execute("UPDATE sc_audit SET created_at=?", (OLD,))
    assert store.prune_audit(NOW) == 3
    assert verify_audit_chain(store)["valid"] is True
    store.audit(actor="admin", role="admin", action="after", target="t", result="success")
    assert verify_audit_chain(store)["valid"] is True


def test_cutting_the_chain_without_recording_it_is_detected(tmp_path):
    store = SecurityStore(tmp_path)
    for index in range(4):
        store.audit(actor="admin", role="admin", action=f"e.{index}", target="t", result="success")
    with store.connection() as db:
        anchor = db.execute("SELECT entry_hash FROM sc_audit WHERE sequence=2").fetchone()[0]
        db.execute("DELETE FROM sc_audit WHERE sequence<=2")
        db.execute("INSERT INTO sc_metadata(name,value) VALUES('audit_chain_anchor',?)", (anchor,))
    result = verify_audit_chain(store)
    assert result["valid"] is False
    assert result["reason"] == "unrecorded_prune"


def test_tampering_is_still_detected_after_a_prune(tmp_path):
    store = SecurityStore(tmp_path)
    for index in range(3):
        store.audit(actor="admin", role="admin", action=f"e.{index}", target="t", result="success")
    with store.connection() as db:
        db.execute("UPDATE sc_audit SET created_at=? WHERE sequence=1", (OLD,))
    store.prune_audit(NOW - 30 * DAY)
    with store.connection() as db:
        db.execute("UPDATE sc_audit SET target='tampered' WHERE action='e.2'")
    assert verify_audit_chain(store)["reason"] == "entry_hash_mismatch"


def test_housekeeping_round_covers_every_store(tmp_path):
    path = _app_db(tmp_path)
    store = SecurityStore(tmp_path)
    store.audit(actor="admin", role="admin", action="old", target="t", result="success")
    with store.connection() as db:
        db.execute("UPDATE sc_audit SET created_at=?", (OLD - 400 * DAY,))
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO audit_logs(user_id,username,action,detail,created_at) VALUES(1,'qnap','x','',?)", (OLD,))
    service = Housekeeping(path, lambda: store)
    removed = service.run_once(NOW)
    assert removed == {"audit_logs": 1, "sc_audit": 1}
    assert service.last_run == {"at": NOW, "removed": removed}


def test_fresh_database_gets_no_migration_copies(tmp_path):
    path = _app_db(tmp_path)
    assert list(tmp_path.glob("*.bak")) == []
    assert migration_backup.created_this_run(path)


def test_existing_database_still_gets_a_copy_before_migrating(tmp_path):
    path = tmp_path / "app.db"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    AutomationScheduleStore(path).initialize()
    assert len(list(tmp_path.glob("app.db.pre-t06-1-scheduler-*.bak"))) == 1


def test_each_migration_keeps_its_newest_two_copies(tmp_path):
    names = [f"app.db.pre-t06-1-scheduler-{1_700_000_000 + index}.bak" for index in range(4)]
    names += ["app.db.pre-t05-4-icons-1700000000.bak", "app.db.pre-t05-4-icons-1700000000-1.bak", "notes.bak", "app.db"]
    for offset, name in enumerate(names):
        target = tmp_path / name
        target.write_text("x")
        os.utime(target, (time.time() - 1000 + offset, time.time() - 1000 + offset))
    removed = migration_backup.prune_backups(tmp_path)
    assert removed == ["app.db.pre-t06-1-scheduler-1700000000.bak", "app.db.pre-t06-1-scheduler-1700000001.bak"]
    left = sorted(path.name for path in tmp_path.iterdir())
    assert "notes.bak" in left and "app.db" in left
    assert "app.db.pre-t05-4-icons-1700000000.bak" in left and "app.db.pre-t05-4-icons-1700000000-1.bak" in left


def test_housekeeping_is_installed_with_the_app():
    source = (Path(__file__).resolve().parents[1] / "app/main.py").read_text(encoding="utf-8")
    assert "housekeeping_service.install(app, settings)" in source


def test_large_clean_ups_run_in_batches(tmp_path):
    # alpha.7 (EVALUATION.md R3): the same result when deleting a few rows per transaction.
    path = _app_db(tmp_path)
    with sqlite3.connect(path) as db:
        db.executemany("INSERT INTO audit_logs(user_id,username,action,detail,created_at) VALUES(1,'qnap','x','',?)",
                       [(OLD,)] * 23 + [(RECENT,)] * 2)
        db.executemany("""INSERT INTO navigation_container_identity_history(card_id,old_container_id,new_container_id,reason,created_at)
                          VALUES(?,?,?,?,?)""", [("card", f"o{i}", f"n{i}", "recreated", OLD + i) for i in range(17)])
    removed = prune_app_db(path, NOW, per_card=5, batch=4)
    assert removed == {"audit_logs": 23, "navigation_container_identity_history": 12}
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT COUNT(*) FROM audit_logs").fetchone()[0] == 2
        assert [r[0] for r in db.execute("SELECT old_container_id FROM navigation_container_identity_history ORDER BY history_id")] == \
            ["o12", "o13", "o14", "o15", "o16"]
