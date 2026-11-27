# T07 Repair Review

## Existing files modified

- `app/main.py`: registers remote node and audit routers; wraps the existing T07.2 lifespan with the remote-node lifecycle.
- `app/services/security_center/store.py`: expands the audit detail allowlist for task IDs, operation names, duration, node/job/session identifiers, and safe command fingerprints.
- `requirements.txt`: adds Paramiko for SSH transport.

## New backend files

- `app/api/remote_nodes.py`
- `app/services/remote_nodes/{store,ssh,protocol,manager,task_audit,key_safety,audit_support,audit_api,runtime}.py`

## New Agent and execution files

- `remote-agent/agent.py`
- `remote-agent/systemd/qnap-monitoring-agent.service`
- `tests/test_t07_repair.py`
- `scripts/run_t07_repair.sh`

## Security controls

- SSH host key pinning is mandatory after an administrator verifies the fingerprint out-of-band.
- Private keys, passphrases, SSH passwords, and Agent secrets are encrypted at rest using the existing T07.1 SecretBox key.
- Host resolution is checked and the resolved numeric address is used for the SSH socket, reducing DNS rebinding risk.
- SSH commands are constructed from fixed allowlisted argument vectors and shell-quoted arguments; no arbitrary SSH exec API is exposed.
- Docker mutations require global and per-node enablement plus explicit confirmation.
- Agent jobs are fixed-type, capability-gated, short-lived, signed, and never replayed for offline nodes.
- SFTP roots are per-node allowlists; path traversal and symlink traversal are rejected.
- Terminal audit stores command hashes and metadata only, never raw command text.
- Missing encryption keys with existing encrypted rows fail closed.

## Known limits

- Agent self-upgrade/rollback is manual pending a signed update-manifest design.
- Master encryption-key rekeying is not automated; preserve all existing key files.
- Audit records are not automatically pruned. Export and integrity verification are available; external anchoring is not configured.
- No frontend UI is included; all management APIs are backend additions for T08.1 to consume.
- No Docker-Panel parser or provider is included.

## Execution status

This package is generated offline. Codespaces must execute the packaged runner and provide the resulting log before any module is marked PASS.
