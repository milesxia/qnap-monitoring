from __future__ import annotations

import hmac
import json
import os
import re
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from .common import SecurityError, Vault, digest, json_bytes, require_regular

BATCH_TTL = 86400
PREVIEW_TTL = 900
MAX_FILES = 8


class SecurityStore:
    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir).resolve()
        self.vault = Vault(self.data_dir)
        self.path = self.data_dir / "security-center.db"
        if self.path.exists() or self.path.is_symlink():
            require_regular(self.path)
        else:
            try:
                fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                os.close(fd)
            except FileExistsError:
                require_regular(self.path)
        os.chmod(self.path, 0o600)
        with self.connection() as c:
            if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sc_schema'").fetchone():
                current = c.execute("SELECT version FROM sc_schema WHERE singleton=1").fetchone()
                if current is None or current[0] != 1:
                    raise SecurityError("security_schema_newer", "Install a package compatible with this security database", 503)
            c.execute("PRAGMA journal_mode=WAL")
            c.executescript("""
                CREATE TABLE IF NOT EXISTS sc_schema (singleton INTEGER PRIMARY KEY CHECK(singleton=1),version INTEGER NOT NULL);
                INSERT OR IGNORE INTO sc_schema VALUES(1,1);
                CREATE TABLE IF NOT EXISTS sc_metadata (name TEXT PRIMARY KEY,value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS sc_batches (
                    batch_id TEXT PRIMARY KEY,actor TEXT NOT NULL,created_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL,revision INTEGER NOT NULL DEFAULT 0,state TEXT NOT NULL DEFAULT 'staged');
                CREATE TABLE IF NOT EXISTS sc_files (
                    file_id TEXT PRIMARY KEY,batch_id TEXT NOT NULL REFERENCES sc_batches(batch_id) ON DELETE CASCADE,
                    sha256 TEXT NOT NULL,name TEXT NOT NULL,size_bytes INTEGER NOT NULL,format TEXT NOT NULL,
                    supported INTEGER NOT NULL,document_encrypted TEXT NOT NULL,issues_json TEXT NOT NULL,
                    UNIQUE(batch_id,sha256));
                CREATE TABLE IF NOT EXISTS sc_previews (
                    preview_id TEXT PRIMARY KEY,batch_id TEXT NOT NULL REFERENCES sc_batches(batch_id) ON DELETE CASCADE,
                    actor TEXT NOT NULL,revision INTEGER NOT NULL,base_fingerprint TEXT NOT NULL,
                    digest TEXT NOT NULL,expires_at INTEGER NOT NULL,plan_encrypted TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS sc_audit (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,event_id TEXT NOT NULL UNIQUE,created_at INTEGER NOT NULL,
                    actor TEXT NOT NULL,role TEXT NOT NULL,node TEXT NOT NULL,action TEXT NOT NULL,target TEXT NOT NULL,
                    request_id TEXT NOT NULL,result TEXT NOT NULL,detail_json TEXT NOT NULL,
                    previous_hash TEXT NOT NULL,entry_hash TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS sc_audit_time ON sc_audit(created_at,sequence);
                CREATE INDEX IF NOT EXISTS sc_files_batch ON sc_files(batch_id);
            """)
            version = c.execute("SELECT version FROM sc_schema WHERE singleton=1").fetchone()[0]
            if version != 1:
                raise SecurityError("security_schema_newer", "Install a package compatible with this security database", 503)
            c.execute("INSERT OR IGNORE INTO sc_metadata VALUES('installation_id',?)", (str(uuid.uuid4()),))
        os.chmod(self.path, 0o600)

    @contextmanager
    def connection(self):
        c = sqlite3.connect(self.path, timeout=15, isolation_level=None)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        c.execute("PRAGMA busy_timeout=15000")
        try:
            yield c
        finally:
            c.close()

    def installation_id(self):
        with self.connection() as c:
            return c.execute("SELECT value FROM sc_metadata WHERE name='installation_id'").fetchone()[0]

    def new_batch(self, actor: str):
        now = int(time.time())
        item = {"batch_id": str(uuid.uuid4()), "actor": actor, "created_at": now, "expires_at": now + BATCH_TTL, "revision": 0, "state": "staged"}
        with self.connection() as c:
            c.execute("BEGIN IMMEDIATE")
            # Expired temporary imports have no continuing purpose. Audit rows and commit receipts are retained.
            c.execute("DELETE FROM sc_batches WHERE expires_at<?", (now,))
            if c.execute("SELECT COUNT(*) FROM sc_batches").fetchone()[0] >= 32:
                raise SecurityError("too_many_batches", "Finish or remove a staged import before creating another", 409)
            c.execute("INSERT INTO sc_batches(batch_id,actor,created_at,expires_at) VALUES(:batch_id,:actor,:created_at,:expires_at)", item)
            c.commit()
        return item

    def batch(self, batch_id: str, actor: str, c=None):
        if c is None:
            with self.connection() as conn:
                return self.batch(batch_id, actor, conn)
        row = c.execute("SELECT * FROM sc_batches WHERE batch_id=? AND actor=?", (batch_id, actor)).fetchone()
        if row is None:
            raise SecurityError("batch_not_found", "The import batch is unavailable for this account", 404)
        if row["expires_at"] < int(time.time()):
            raise SecurityError("batch_expired", "Create a new batch and upload the source files again", 410)
        return dict(row)

    def files(self, batch_id, actor, *, documents=False):
        with self.connection() as c:
            batch = self.batch(batch_id, actor, c)
            out = []
            for row in c.execute("SELECT * FROM sc_files WHERE batch_id=? ORDER BY sha256", (batch_id,)):
                item = dict(row)
                sealed = item.pop("document_encrypted")
                item["issues"] = json.loads(item.pop("issues_json"))
                item["supported"] = bool(item["supported"])
                if documents:
                    item["parsed"] = self.vault.open(sealed)
                out.append(item)
        return {**batch, "files": out}

    def add_file(self, batch_id, actor, filename, raw, parsed):
        sha = digest(raw)
        sealed = self.vault.seal(parsed)
        issues = parsed.get("warnings", [])
        if not parsed.get("supported"):
            issues = [*issues, {"code": "unsupported_format", "message": parsed.get("unsupported_reason", "A documented parser is required for this format")}]
        with self.connection() as c:
            c.execute("BEGIN IMMEDIATE")
            try:
                batch = self.batch(batch_id, actor, c)
                if batch["state"] != "staged":
                    raise SecurityError("batch_closed", "Create a new batch for another import", 409)
                row = c.execute("SELECT file_id FROM sc_files WHERE batch_id=? AND sha256=?", (batch_id, sha)).fetchone()
                if row:
                    c.commit()
                    return {"file_id": row[0], "sha256": sha, "duplicate": True, "revision": batch["revision"]}
                count, size = c.execute("SELECT COUNT(*),COALESCE(SUM(size_bytes),0) FROM sc_files WHERE batch_id=?", (batch_id,)).fetchone()
                if count >= MAX_FILES or size + len(raw) > 64 * 1024 * 1024:
                    raise SecurityError("batch_too_large", "An import batch supports up to 8 files and 64 MiB of uploads", 413)
                file_id = str(uuid.uuid4())
                c.execute("INSERT INTO sc_files VALUES(?,?,?,?,?,?,?,?,?)", (file_id,batch_id,sha,filename,len(raw),parsed.get("format", "unknown"),int(bool(parsed.get("supported"))),sealed,json_bytes(issues).decode()))
                c.execute("UPDATE sc_batches SET revision=revision+1 WHERE batch_id=?", (batch_id,))
                c.execute("DELETE FROM sc_previews WHERE batch_id=?", (batch_id,))
                c.commit()
            except Exception:
                c.rollback()
                raise
        return {"file_id": file_id, "sha256": sha, "duplicate": False, "format": parsed.get("format"), "supported": bool(parsed.get("supported")), "issues": issues, "revision": batch["revision"] + 1}

    def delete_file(self, batch_id, file_id, actor):
        with self.connection() as c:
            c.execute("BEGIN IMMEDIATE")
            try:
                b = self.batch(batch_id, actor, c)
                if b["state"] != "staged":
                    raise SecurityError("batch_closed", "The batch has already been committed", 409)
                if not c.execute("DELETE FROM sc_files WHERE batch_id=? AND file_id=?", (batch_id,file_id)).rowcount:
                    raise SecurityError("file_not_found", "The staged file was not found", 404)
                c.execute("UPDATE sc_batches SET revision=revision+1 WHERE batch_id=?", (batch_id,))
                c.execute("DELETE FROM sc_previews WHERE batch_id=?", (batch_id,))
                c.commit()
            except Exception:
                c.rollback()
                raise
        return {"deleted": True}

    def save_preview(self, batch, actor, base_fingerprint, plan):
        preview_id = str(uuid.uuid4())
        plan_hash = digest(plan)
        expires = int(time.time()) + PREVIEW_TTL
        with self.connection() as c:
            c.execute("BEGIN IMMEDIATE")
            try:
                current = self.batch(batch["batch_id"], actor, c)
                if current["revision"] != batch["revision"] or current["state"] != "staged":
                    raise SecurityError("staging_changed", "The staged files changed; generate a fresh preview", 409)
                c.execute("DELETE FROM sc_previews WHERE batch_id=?", (batch["batch_id"],))
                c.execute("INSERT INTO sc_previews VALUES(?,?,?,?,?,?,?,?)", (preview_id,batch["batch_id"],actor,batch["revision"],base_fingerprint,plan_hash,expires,self.vault.seal(plan)))
                c.commit()
            except Exception:
                c.rollback()
                raise
        return {"preview_id": preview_id,"preview_digest": plan_hash,"expires_at": expires,"confirmation": "IMPORT " + preview_id}

    def preview(self, preview_id, actor):
        with self.connection() as c:
            row = c.execute("SELECT * FROM sc_previews WHERE preview_id=? AND actor=?", (preview_id,actor)).fetchone()
            if row is None:
                raise SecurityError("preview_not_found", "The preview was replaced or is unavailable for this account", 404)
            item = dict(row)
            b = self.batch(item["batch_id"],actor,c)
        if item["expires_at"] < int(time.time()) or item["revision"] != b["revision"]:
            raise SecurityError("preview_expired", "Generate a fresh preview before committing", 409)
        item["plan"] = self.vault.open(item.pop("plan_encrypted"))
        if digest(item["plan"]) != item["digest"]:
            raise SecurityError("preview_corrupt", "The stored preview is unavailable", 503)
        return item

    def close_batch(self, batch_id):
        with self.connection() as c:
            c.execute("UPDATE sc_batches SET state='committed' WHERE batch_id=?", (batch_id,))

    def audit(self, *, actor="anonymous", role="unknown", node="local", action, target="", request_id="", result, detail=None):
        # Callers supply typed event metadata. Never store headers, cookies, query strings, request bodies or exceptions.
        allowed = {"http_status", "scope", "batch_id", "preview_id", "commit_id", "files", "new", "merged", "skipped", "conflicts", "backup_id", "error_code", "method", "task_id", "operation", "duration_ms", "command_hash", "command_name", "command_length", "node_id", "agent_id", "job_id", "job_type", "status", "file_size", "expires_at", "docker_available", "fingerprint", "session_id", "transport", "capability_count", "exit_code", "last_sequence", "item_count", "tail", "agent_version"}
        details = {k: v for k,v in (detail or {}).items() if k in allowed and isinstance(v,(str,int,bool,type(None)))}
        details = {k: (v[:160] if isinstance(v,str) else v) for k,v in details.items()}
        def clean(v,n=160):
            return re.sub(r"[\x00-\x1f\x7f]", "", str(v))[:n]
        event = {"event_id": str(uuid.uuid4()),"created_at": int(time.time()),"actor": clean(actor),"role": clean(role,24),"node": clean(node,64),"action": clean(action),"target": clean(target),"request_id": clean(request_id,64),"result": clean(result,32),"detail_json": json_bytes(details).decode()}
        with self.connection() as c:
            c.execute("BEGIN IMMEDIATE")
            try:
                self._append_audit(c, event)
                c.commit()
            except Exception:
                c.rollback()
                raise
        return event["event_id"]

    def _append_audit(self, c, event):
        previous = c.execute("SELECT entry_hash FROM sc_audit ORDER BY sequence DESC LIMIT 1").fetchone()
        event["previous_hash"] = previous[0] if previous else self.audit_anchor(c)
        event["entry_hash"] = hmac.new(self.vault.audit_key,json_bytes(event),"sha256").hexdigest()
        c.execute("INSERT INTO sc_audit(event_id,created_at,actor,role,node,action,target,request_id,result,detail_json,previous_hash,entry_hash) VALUES(:event_id,:created_at,:actor,:role,:node,:action,:target,:request_id,:result,:detail_json,:previous_hash,:entry_hash)",event)

    @staticmethod
    def audit_anchor(c) -> str:
        """The hash the oldest kept event links to: zeros until old events are pruned."""
        row = c.execute("SELECT value FROM sc_metadata WHERE name='audit_chain_anchor'").fetchone()
        return row[0] if row else "0" * 64

    def prune_audit(self, before: int) -> int:
        """Delete events created before ``before``, always a prefix of the chain, and keep
        the hash of the newest deleted event as the anchor so the rest still verifies."""
        with self.connection() as c:
            c.execute("BEGIN IMMEDIATE")
            try:
                last = c.execute("SELECT sequence,entry_hash FROM sc_audit WHERE created_at<? ORDER BY sequence DESC LIMIT 1", (int(before),)).fetchone()
                if last is None:
                    c.rollback()
                    return 0
                deleted = c.execute("DELETE FROM sc_audit WHERE sequence<=?", (last[0],)).rowcount
                c.execute("INSERT INTO sc_metadata(name,value) VALUES('audit_chain_anchor',?) "
                          "ON CONFLICT(name) DO UPDATE SET value=excluded.value", (last[1],))
                # The chain itself records where it was cut (in the same transaction), so a
                # prefix removed any other way shows up when the chain is checked.
                self._append_audit(c, {"event_id": str(uuid.uuid4()), "created_at": int(time.time()), "actor": "system:housekeeping",
                                       "role": "system", "node": "local", "action": "audit.pruned", "target": "sc_audit", "request_id": "",
                                       "result": "success", "detail_json": json_bytes({"item_count": int(deleted), "last_sequence": int(last[0])}).decode()})
                c.commit()
            except Exception:
                c.rollback()
                raise
        return deleted

    def audit_rows(self, before: int | None = None, limit: int = 100):
        limit = max(1,min(limit,500))
        with self.connection() as c:
            rows = c.execute("SELECT * FROM sc_audit WHERE sequence<? ORDER BY sequence DESC LIMIT ?", (before or 9223372036854775807,max(1,min(limit,500)))).fetchall()
        out=[]
        for row in rows:
            item=dict(row)
            item["detail"]=json.loads(item.pop("detail_json"))
            out.append(item)
        return {"events":out,"next_before":out[-1]["sequence"] if len(out)==limit else None,"integrity_model":"local HMAC chain; external anchoring is not configured"}
