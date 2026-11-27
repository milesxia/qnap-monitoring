from __future__ import annotations

import sqlite3
import time

import pytest

from app.services.remote_nodes.audit_support import verify_audit_chain
from app.services.remote_nodes.protocol import sign, validate_job, verify
from app.services.remote_nodes.ssh import safe_remote_path
from app.services.remote_nodes.store import RemoteNodeError, RemoteNodeStore
from app.services.security_center.store import SecurityStore


def test_agent_enrollment_is_single_use_and_secret_is_redacted(tmp_path):
    store = RemoteNodeStore(tmp_path)
    enrollment = store.create_enrollment("NAS-Remote", "admin", 900)
    result = store.consume_enrollment(
        enrollment["token"], hostname="nas-remote", platform="linux", architecture="x86_64",
        version="1.0.0", capabilities=["docker.list", "docker.action"], telemetry={"cpu": 0.1},
    )
    node = store.get_node(result["node_id"])
    assert node["transport"] == "agent"
    assert node["agent_secret_configured"] is True
    assert "agent_secret" not in node
    with pytest.raises(RemoteNodeError) as exc:
        store.consume_enrollment(
            enrollment["token"], hostname="again", platform="linux", architecture="x86_64",
            version="1.0.0", capabilities=[], telemetry={},
        )
    assert exc.value.code in {"enrollment_invalid", "enrollment_already_used"}


def test_agent_job_requires_online_node_and_advertised_capability(tmp_path):
    store = RemoteNodeStore(tmp_path)
    enrollment = store.create_enrollment("NAS-Remote", "admin", 900)
    result = store.consume_enrollment(
        enrollment["token"], hostname="nas", platform="linux", architecture="x86_64",
        version="1.0.0", capabilities=["docker.list"], telemetry={},
    )
    job = store.create_agent_job(result["node_id"], "docker.list", {})
    claimed = store.claim_agent_job(result["node_id"])
    assert claimed["job_id"] == job["job_id"]
    finished = store.finish_agent_job(result["node_id"], job["job_id"], success=True, result={"items": []})
    assert finished["status"] == "succeeded"
    with pytest.raises(RemoteNodeError) as exc:
        store.create_agent_job(result["node_id"], "docker.action", {"action": "restart", "container": "emby"})
    assert exc.value.code == "agent_capability_unavailable"


def test_agent_hmac_signature_and_replay_nonce(tmp_path):
    store = RemoteNodeStore(tmp_path)
    enrollment = store.create_enrollment("NAS-Remote", "admin", 900)
    result = store.consume_enrollment(
        enrollment["token"], hostname="nas", platform="linux", architecture="x86_64",
        version="1.0.0", capabilities=[], telemetry={},
    )
    secret = result["agent_secret"]
    timestamp = str(int(time.time()))
    nonce = "n" * 24
    body = b'{"status":"online"}'
    signature = sign(secret, timestamp, nonce, "POST", "/api/remote-agent/x/heartbeat", body)
    assert verify(secret, signature, timestamp, nonce, "POST", "/api/remote-agent/x/heartbeat", body)
    assert not verify(secret, signature, timestamp, nonce, "POST", "/api/remote-agent/x/heartbeat", body + b" ")
    assert store.accept_nonce(result["node_id"], nonce, int(timestamp))
    assert not store.accept_nonce(result["node_id"], nonce, int(timestamp))


def test_remote_paths_and_jobs_reject_traversal_and_arbitrary_commands():
    assert safe_remote_path("/share/Container/compose/app.yml", ["/share/Container"])[0] == "/share/Container/compose/app.yml"
    with pytest.raises(RemoteNodeError):
        safe_remote_path("/share/Container/../etc/passwd", ["/share/Container"])
    with pytest.raises(RemoteNodeError):
        safe_remote_path("/etc/passwd", ["/share/Container"])
    with pytest.raises(RemoteNodeError):
        validate_job("shell.exec", {"command": "id"})


def test_audit_chain_verifies_and_detects_tampering(tmp_path):
    store = SecurityStore(tmp_path)
    store.audit(actor="admin", role="admin", node="local", action="test.one", target="a", result="success")
    store.audit(actor="admin", role="admin", node="remote", action="test.two", target="b", result="success")
    assert verify_audit_chain(store)["valid"] is True
    with store.connection() as db:
        db.execute("UPDATE sc_audit SET target='tampered' WHERE sequence=1")
    result = verify_audit_chain(store)
    assert result["valid"] is False
    assert result["reason"] == "entry_hash_mismatch"


def test_integration_key_missing_with_existing_ciphertext_fails_closed(tmp_path):
    db_path = tmp_path / "integrations.db"
    db = sqlite3.connect(db_path)
    db.execute("CREATE TABLE integration_instances (instance_id TEXT, credentials_encrypted TEXT)")
    db.execute("INSERT INTO integration_instances VALUES('one','ciphertext')")
    db.commit()
    db.close()

    from app.services.integration_engine.security import SecretBox
    from app.services.remote_nodes.key_safety import _safe_secretbox_load_key

    box = SecretBox.__new__(SecretBox)
    box.data_dir = tmp_path
    box.key_path = tmp_path / "integrations.key"
    with pytest.raises(RuntimeError, match="integration_key_missing"):
        _safe_secretbox_load_key(box)
