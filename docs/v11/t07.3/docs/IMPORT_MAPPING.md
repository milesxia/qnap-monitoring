# Docker-Panel import mapping

| Docker-Panel field | QNAP Monitoring handling |
|---|---|
| `groups[]` | Existing T05 navigation groups; same-name groups enter the normal conflict/merge preview |
| `shortcuts[]` | T05 navigation cards; title, URLs, sort order and hidden state are imported |
| `group.layoutJson` desktop profile | Mapped to `desktop_layout_json` x/y/w/h/columns metadata |
| `desktopVisible`, `mobileVisible` | Preserved in the respective layout JSON; global hidden is set only when hidden on both devices or manually hidden |
| `cardType`, `containerId`, `containerIdentity`, `integrationType` | Preserved in source metadata; no source container ID is reused |
| `/uploads/icons/*` | Imported through the existing T05 image sanitizer when within the 512 KiB icon limit |
| `/integration-icons/*`, `/builtin-icons/*` | Source icon reference is retained; no unverified T05 built-in ID is guessed |
| `settings` | Sanitized and stored in a migration profile; not applied to the live theme |
| `uploads/backgrounds/*` | PNG/JPEG/WebP files stored in the migration profile for later T08.1 selection |
| `integrations[]` | Non-secret type/name/URL metadata; credentials are not imported and must be re-entered |
| `notifications[]` | Channel type/enabled/rule-count metadata; secrets and recipients are not imported |
| `luckyIntegrations[]` | Name/base URL metadata; token must be re-entered |
| `nodes[]`, `agentCredentials[]` | Source inventory only; target node registration is managed by T07.1 SSH/Agent |

## Capability boundaries

The Docker-Panel provider is health-only because the supplied backup is not an API contract and no verified management API schema was available. It checks HTTP reachability at the configured `health_path` (default `/`) and requires an explicit base URL; no default port is assumed. It does not control Docker-Panel cards, containers, integrations, or settings.
