# Future Requirement: Docker-Panel / Sun-Panel Import, Merge, Backup and Restore

Status: requirement recorded for T07.2 (Security, Audit, Backup and Restore). Not implemented in T06.1.

## Product intent

QNAP Monitoring must be able to import navigation and deployment configuration from Docker-Panel and Sun-Panel, and create its own portable backup. The import process must normalize records into one internal model and merge multiple source files together, rather than importing each file as an independent set of duplicate cards.

The feature belongs to QNAP Monitoring itself. It must not require users to edit other containers' Compose YAML or add custom labels.

## Supported external formats to target

### Sun-Panel

- V1 icon-card JSON export.
- V2 ZIP share/export package including uploaded icon images.
- V1.8.0+ PRO backup/migration archive, where the available archive version is supported.
- V2 backup/restore packages, including V1-compatible migration backup packages.
- Detect the version and format from archive contents; do not trust the filename alone.

Official Sun-Panel documentation states that V1 JSON export contains basic icon-card configuration but not uploaded image files; V2 ZIP export adds uploaded icon image files. Sun-Panel V1.8.0 introduced full backup/migration for important data including uploaded icons and wallpapers, account configuration, database and custom styles (with a documented MySQL limitation). V2 documents V1 icon-config import and backup adaptation.

### Docker-Panel

- Target the user's Docker-Panel v2.3.0 export/backup format and maintain versioned import adapters.
- The exact v2.3.0 export schema must be confirmed from a real export sample or its versioned official documentation before implementing the parser. Do not guess the JSON or ZIP structure.

## Canonical data to import

- Navigation groups and order.
- Cards, display names, descriptions and tags.
- Internal and external URLs, URL scheme and port.
- Icon references and uploaded icon assets.
- Card open behavior and supported layout settings.
- Container/service association as a hint only; never treat an old Docker Container ID as a permanent identity.
- Deployment definitions such as Compose YAML and service metadata, if present in a supported source backup.

Unsupported fields must be reported in the import preview rather than silently discarded.

## Multi-file merge behavior

All selected files are parsed into staging data first, then normalized and merged in one operation. The result must not depend on which file the user selected first.

Default merge rules:

1. Preserve existing QNAP Monitoring record IDs and manual settings.
2. Match same applications using source IDs when stable, Compose project/service identity, normalized URLs/domains, and supporting service metadata. Never match by Docker Container ID alone.
3. Merge groups with the same normalized name; preserve existing group IDs and order.
4. If a source has a field and the target field is empty, fill it.
5. If normalized internal or external URLs are equal, keep one canonical value and deduplicate the record.
6. If the target has a manually configured URL and a source differs, preserve the manual value and show the conflict in preview.
7. If the target has no icon and one source provides an icon, import and use that icon. This specifically covers Sun-Panel having an icon while Docker-Panel does not.
8. If the target already has a manual icon, do not overwrite it. If two sources provide different non-empty icons and there is no target icon, show both in the preview and use a deterministic default only after confirmation.
9. Keep existing user layout and group choices when present; fill only missing layout data from imports.
10. Repeatedly importing the same file must be idempotent and must not create duplicate groups/cards/assets.

## Import workflow

1. Select one or multiple Docker-Panel / Sun-Panel export or backup files.
2. Detect formats and versions; reject unsupported or malformed packages.
3. Validate archive paths, file types, sizes, image formats and JSON structure. Reject path traversal, symlinks, special files and archive bombs.
4. Parse into a canonical staging model without changing live data.
5. Show a preview: new cards, merged cards, duplicate records, imported icons, conflicts, unsupported fields and skipped items.
6. Apply the merge only after administrator confirmation.
7. Back up the current QNAP Monitoring data before commit; use a transaction and roll back on failure.
8. Record an import audit entry and source-file fingerprint.

Default import mode is Merge. A separate Replace/Restore mode may be provided for full restore, but requires explicit confirmation and a pre-restore backup.

## Native QNAP Monitoring backup/restore

Native backup should include:

- SQLite application configuration and metadata.
- Navigation groups/cards, manual URL policies and identity mappings.
- Built-in/custom icon references, uploaded icons and cached assets.
- Lucky connection metadata and mappings; credentials encrypted in the archive or omitted unless the user explicitly chooses secure-secret backup.
- Scheduler definitions, automation policies, notification rules and integration metadata.
- Compose root/project metadata and Compose YAML files.
- UI preferences and desktop/mobile layouts.

Secrets and `.env` values must be excluded by default or encrypted with a user-provided passphrase. Never place plaintext tokens, passwords or private keys into logs or audit records.

Deployment backup may include Compose YAML and `.env` files as a separately selectable, encrypted section. It must not silently include actual bind-mounted directory contents, Docker named-volume contents, image layers or complete container filesystems. Those are large application-data backups and require a separate explicit data-backup workflow.

## Required acceptance tests

- Import each supported Docker-Panel and Sun-Panel format/version.
- Import Docker-Panel and Sun-Panel files together in both file-selection orders and verify identical merged output.
- Sun-Panel icon fills a missing Docker-Panel icon.
- Same normalized URLs deduplicate.
- Existing manual URLs and icons are not overwritten.
- Different non-empty URLs/icons appear as preview conflicts.
- Re-import is idempotent.
- Missing assets and unsupported fields are reported.
- Malformed JSON, unknown versions, path traversal, symlinks, oversized files and archive bombs are rejected.
- Failure during apply restores the pre-import state.
- Backup/restore preserves app database, icons, layouts, Compose definitions and encrypted secret policy.
- Restore never deletes or overwrites Docker volumes or application data by default.
