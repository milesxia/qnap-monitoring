# Remote Nodes, SSH and Remote Agent

## 1. Transport choices

Each remote node uses one of two control transports:

- **SSH:** direct outbound SSH from QNAP Monitoring to the host. Suitable for NAS hosts with SSH enabled and a stable administrator-controlled account.
- **Agent:** a small outbound-only process on the remote host. Suitable for hosts behind NAT or where inbound SSH is unavailable.

The transports are independent. This package does not require Docker TCP socket exposure.

## 2. SSH trust and credentials

1. Create an SSH node with hostname/IP, port, username, Docker CLI executable (default `docker`) and either a private key or password. The Docker CLI path can be an executable name or an absolute path, which is useful on NAS distributions where the CLI is not in the default PATH.
2. Request a host-key probe.
3. Compare the returned SHA256 fingerprint with the fingerprint displayed by the target host through a trusted local console or an independently trusted channel.
4. Submit the exact fingerprint to pin it.
5. Test the connection.

A probe is not a trust decision. Connections are refused if no key is pinned or if the key changes. Credentials are encrypted using the existing `integrations.key`; do not delete or replace that key.

Private-key authentication is preferred. Password authentication is supported but should be avoided where key authentication is available.

## 3. Remote Docker operations

Read operations include Docker info, container list, inspect and bounded logs. Mutations are limited to start, stop, restart, pause and unpause. Compose operations are limited to project discovery and `up -d`, `down`, `restart`, and `pull` for an approved Compose file.

`down` never includes `--volumes`. There is no arbitrary command endpoint.

Mutations require all of:

- `QNAP_REMOTE_MUTATIONS_ENABLED=true` in the panel environment;
- `mutations_enabled=true` on the node;
- explicit `confirm=true` in the request;
- a role allowed by the API route.

## 4. SSH terminal and file browser

The terminal is Administrator-only, limited to five concurrent sessions, closes after 15 minutes without user input, and has a one-hour maximum session lifetime. Session start/end are audited. Submitted lines are recorded only as a SHA256 hash, length and command-name label; raw terminal text is not retained.

The SFTP browser is limited to each node's configured `file_roots` (default `/share/Container`). It does not follow symbolic links. File preview is limited to 2 MiB. Upload is limited to 20 MiB and refuses to overwrite an existing file.

## 5. Agent enrollment

1. In the future T08.1 management page, an Administrator creates a single-use enrollment token with a short expiry.
2. Install `remote-agent/agent.py` on the remote host.
3. Enroll it using the HTTPS panel URL and the one-time token.
4. The Agent receives an ID and a random shared secret. Its local config is written mode 0600 in a mode 0700 directory.
5. Run the Agent as a dedicated service account with access to the Docker socket.

The Agent makes outbound HTTPS requests only. It does not open a listening management port. It signs requests with HMAC-SHA256, includes a timestamp and random nonce, and the server rejects expired or replayed requests.

## 6. Agent job model

Only fixed job types are accepted: `docker.info`, `docker.list`, `docker.inspect`, `docker.logs`, `docker.action`, `compose.list`, and `compose.action`. The Agent uses subprocess argument arrays with `shell=False`. It does not execute arbitrary shell commands.

The server checks that the Agent advertised the requested capability. Jobs expire quickly. If the node is offline, mutations are rejected rather than queued for later execution.

## 7. Secret rotation and revocation

SSH credentials can be updated through the node update API. Agent secret rotation creates a pending secret and returns it once; update the Agent's local config, then its first valid request with the new secret promotes it. Revocation immediately disables the node, clears stored credentials, and cancels queued/running jobs.

## 8. Audit

Task handler wrappers emit `task.started`, `task.succeeded`, `task.failed` and `task.cancelled` events. Remote SSH, Agent, Docker, Compose, file and terminal operations also emit audit events. `GET /api/security/audit/integrity` verifies the local HMAC chain; `GET /api/security/audit/export` streams NDJSON.

Audit retention is indefinite by default. Automatic deletion is disabled because removing chained events without an external anchor would weaken the integrity model. Export records to a separately protected archive if long-term retention is required.

## 9. Agent service example

See `remote-agent/README.md` for enrollment and systemd installation instructions.
