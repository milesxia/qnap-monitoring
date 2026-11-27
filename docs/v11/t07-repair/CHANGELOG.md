# Changelog

## T07-REPAIR-1.0.0

- Added remote SSH nodes with explicit host-key pinning and encrypted credentials.
- Added remote Docker and Compose allowlisted operations.
- Added Administrator-only SSH terminal and restricted SFTP file browser.
- Added outbound Remote Agent enrollment, signed requests, replay protection, capability-gated jobs, secret rotation and revocation.
- Added DockerTaskManager handler outcome auditing.
- Added audit-chain verification and NDJSON export.
- Added fail-closed integration and notification key initialization hooks.
- Added safe Codespaces execution runner and persistent log directory.
- Confirmed the T07.2 snapshot serializer already rejects oversized JSON rather than truncating it; no duplicate patch was applied.
- Docker-Panel import/provider work remains out of scope for this repair package.
