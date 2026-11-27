# QNAP Monitoring V11 — T07 Consolidated Repair

**Version:** `T07-REPAIR-1.0.0`  
**Target branch:** `v11-alpha1-integration`  
**Prerequisites:** T07.1 `T07.1-AF-1.0.0` and T07.2 `T07.2-1.0.0` already installed.

This is an incremental repair package. It does not reinstall T07.1 or T07.2, does not touch Docker-Panel import support, and does not implement any frontend pages. It adds backend SSH/remote-node/Agent capability and closes specific T07 security/audit gaps.

## Included

- SSH node registration with encrypted password/private-key/passphrase storage.
- SSH host-key probe and explicit fingerprint pinning before authentication.
- Remote Docker summary, container list/inspect/logs, and allowlisted start/stop/restart/pause/unpause operations.
- Remote Compose project discovery and allowlisted `up -d`, `down` (never `--volumes`), `restart`, and `pull` operations.
- SSH terminal WebSocket (Administrator only), session timeout, concurrent-session cap, and command fingerprint audit (raw command text is never stored).
- SFTP file browser restricted to per-node approved roots; symlinks are not followed; preview and upload limits are enforced; uploads do not overwrite existing files.
- Outbound-only Remote Agent with single-use enrollment token, HMAC request signatures, timestamp and nonce replay protection, short-lived job queue, capability checks, and explicit offline read-only behavior.
- Agent secret rotation with pending-secret promotion on the first valid signed request; node revocation invalidates credentials and queued jobs.
- Task-handler audit hooks for `DockerTaskManager.register`, recording started/succeeded/failed/cancelled terminal outcomes without storing task payloads or exception text.
- Audit-chain integrity verification and NDJSON export. Audit records are retained; automatic pruning is intentionally not enabled because deleting chained records without external anchoring would weaken integrity guarantees.
- Fail-closed encryption-key handling: missing `integrations.key` or `notifications.key` with existing encrypted rows now stops startup rather than silently generating a new key and making old ciphertext unreadable.
- A Codespaces runner that writes logs under `.qnap-monitoring-logs/T07-repair/`, runs as a child process, and never changes the parent terminal's working directory.

## Install

From the repository root:

```bash
python install_t07_repair.py --repo /workspaces/qnap-monitoring
```

Then, when ready for Codespaces to execute validation and builds:

```bash
bash scripts/run_t07_repair.sh
```

The runner is deliberately a separate command. It does not run during installation.

## Remote Agent deployment

See `docs/REMOTE_NODES.md` and `remote-agent/README.md`. The panel creates a single-use enrollment token. Install the Agent on the remote host, enroll it over HTTPS, and run it as a restricted service account with access to the Docker socket. Access to the Docker socket is effectively root-equivalent on that host; do not expose the socket over TCP.

## Important boundaries

- Remote mutations are disabled by default. Enable `QNAP_REMOTE_MUTATIONS_ENABLED=true` only after review, and enable mutations separately on each node. Every mutating request also requires an explicit confirmation flag.
- SSH host keys must be checked out-of-band before the administrator pins the fingerprint. A probe alone does not establish trust.
- Agent jobs are not queued for offline nodes. A node that misses heartbeats becomes read-only/offline.
- The Agent accepts only fixed Docker/Compose job types. It does not provide arbitrary remote shell execution.
- SSH terminal input/output is not stored. Submitted command lines are represented in the audit log only by a SHA-256 fingerprint, length, and first-token label.
- The Agent's automatic self-upgrade/rollback is not included. Deploy Agent updates manually until signed update manifests are specified.
- Master encryption-key rekeying across all historical databases is not performed by this package. SSH credentials and Agent secrets can be rotated; do not delete or replace existing `integrations.key`, `notifications.key`, or `security-center.key` files.
- T07.2 already contains the safe snapshot JSON serializer and size rejection. This package does not reintroduce or duplicate that fix.
- Docker-Panel v2.3.1/v2.3.0 import/provider support is a separate next task and is intentionally not included here.

## Status

Generated offline; not installed in Codespaces; no tests or runtime validation have been run by the authoring environment. Codespaces is the execution and validation authority.
