# T07 Remote Nodes API Reference

All routes are under `/api`. Browser requests use the existing session and role dependencies. Agent routes use HMAC headers and do not use browser sessions.

## Node administration

| Method | Route | Role | Purpose |
|---|---|---|---|
| GET | `/nodes` | Viewer | List SSH and Agent nodes |
| POST | `/nodes` | Administrator | Create an SSH node |
| GET | `/nodes/{node_id}` | Viewer | Read node metadata; credentials are never returned |
| PATCH | `/nodes/{node_id}` | Administrator | Update SSH credentials, Docker CLI path, roots or Agent mutation flag |
| DELETE | `/nodes/{node_id}` | Administrator | Revoke node and clear stored credentials |
| POST | `/nodes/{node_id}/ssh/host-key/probe` | Administrator | Probe candidate SSH host key |
| POST | `/nodes/{node_id}/ssh/host-key/trust` | Administrator | Pin the verified SHA256 fingerprint |
| POST | `/nodes/{node_id}/ssh/test` | Operator | Test SSH and Docker CLI availability |

## Remote Docker and Compose

| Method | Route | Role | Purpose |
|---|---|---|---|
| GET | `/nodes/{node_id}/docker/summary` | Viewer | Docker info and container summary; Agent transport returns a job |
| GET | `/nodes/{node_id}/docker/containers` | Viewer | Container inventory |
| GET | `/nodes/{node_id}/docker/containers/{container_id}` | Viewer | Container inspect, with secret-like fields redacted |
| GET | `/nodes/{node_id}/docker/containers/{container_id}/logs` | Operator | Bounded logs with common secret patterns redacted |
| POST | `/nodes/{node_id}/docker/containers/{container_id}/actions/{action}` | Operator | start/stop/restart/pause/unpause; requires `confirm: true` |
| GET | `/nodes/{node_id}/compose/projects` | Viewer | Compose project inventory |
| POST | `/nodes/{node_id}/compose/actions` | Administrator | up/down/restart/pull for an approved Compose file; requires `confirm: true` |

Remote mutations are disabled unless `QNAP_REMOTE_MUTATIONS_ENABLED=true` and the individual node has `mutations_enabled=true`. Compose `down` never includes `--volumes`.

## SSH file browser and terminal

| Method | Route | Role | Purpose |
|---|---|---|---|
| GET | `/nodes/{node_id}/files?path=...` | Operator | List within approved file roots |
| GET | `/nodes/{node_id}/files/read?path=...` | Operator | Read a regular file up to 2 MiB |
| POST | `/nodes/{node_id}/files/upload` | Administrator | Upload a new file up to 20 MiB; overwrites are refused |
| WebSocket | `/nodes/{node_id}/terminal` | Administrator | Interactive SSH terminal; same-origin check, five-session cap, 15-minute idle timeout, one-hour maximum |

## Agent

| Method | Route | Auth | Purpose |
|---|---|---|---|
| POST | `/agents/enrollments` | Administrator session | Create a single-use enrollment token |
| POST | `/remote-agent/enroll` | One-time token | Enroll an Agent and issue its shared secret |
| POST | `/remote-agent/{node_id}/heartbeat` | HMAC | Heartbeat and telemetry |
| GET | `/remote-agent/{node_id}/jobs/next` | HMAC | Claim the next unexpired job |
| POST | `/remote-agent/{node_id}/jobs/{job_id}/result` | HMAC | Submit job result |
| GET | `/nodes/{node_id}/agent/jobs/{job_id}` | Operator | Read job status/result |
| POST | `/nodes/{node_id}/agent/rotate-secret` | Administrator | Issue a pending Agent secret |

Signed Agent requests include `X-QNAP-Agent-ID`, `X-QNAP-Agent-Timestamp`, `X-QNAP-Agent-Nonce`, and `X-QNAP-Agent-Signature`. The signature covers timestamp, nonce, HTTP method, URL path and SHA256 of the exact request body.

## Audit

| Method | Route | Role | Purpose |
|---|---|---|---|
| GET | `/security/audit/integrity` | Administrator | Verify the local HMAC audit chain |
| GET | `/security/audit/export?limit=100000` | Administrator | Stream NDJSON audit export |

Audit records are retained; this package does not automatically prune the chain.
