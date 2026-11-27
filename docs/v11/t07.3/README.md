# QNAP Monitoring V11 — T07.3 Docker-Panel Interoperability

**Version:** `T07.3-1.0.0`  
**Prerequisites:** T07.1, T07.2 and T07 consolidated repair installed.  
**Target branch:** `v11-alpha1-integration`

## What this package adds

- A schema-aware parser for Docker-Panel JSON backups with `app: Docker-Panel` and `schemaVersion: 4`.
- Import of groups, shortcuts, desktop positions, mobile visibility, custom icons that fit the existing T05 icon pipeline, and source-card metadata.
- A durable migration profile containing sanitized Docker-Panel appearance/settings metadata and raster background assets. T08.1 can later offer these as selectable themes/backgrounds; this package does not overwrite the current QNAP Monitoring theme.
- Integration, notification, Lucky, node and agent inventory metadata. Secret values are deliberately not imported; credentials must be re-entered in their target modules.
- A `docker_panel` Integration Center provider that performs read-only HTTP reachability checks only; the connection URL must be supplied because the backup does not establish a universal default port. No undocumented Docker-Panel management API is assumed.
- Container-card source IDs are retained as metadata, not reused as target Docker IDs. Target containers must be rebound after import.

## Observed sample basis

The supplied backup identifies `Docker-Panel v2.3.1`, `schemaVersion: 4`, and contains 5 groups, 52 shortcuts, 5 integration records, 72 settings, 2 notification records, 1 source node, 1 Lucky integration and 11 uploaded assets. The package contains no copy of that backup and no source credentials.

`v2.3.0` is accepted only when its export uses the same `schemaVersion: 4` structure. A v2.3.0 export with another schema version is rejected with an explicit unsupported-format result; a separate v2.3.0 sample is still needed to certify that release's exact output.

## Import safety boundaries

- No passwords, API keys, Lucky tokens, Agent credentials, cookies or session values are copied into the parsed document, preview or target database.
- Integration and notification definitions are retained as non-secret migration metadata with a reconnect requirement.
- Source local-node IDs and container IDs are not reused. The existing QNAP Monitoring local node remains authoritative.
- Unsupported icon types and over-limit icons are reported rather than silently treated as imported.
- Background assets are stored in the encrypted migration profile, not applied automatically.
- The profile API is administrator-only.

## Install and run

Upload this ZIP to `/workspaces/qnap-monitoring`, then run the single command shown in the handoff. The runner installs incrementally, executes the formal root test suite using `--import-mode=importlib`, builds Vue, and builds a local Docker image without pushing.
