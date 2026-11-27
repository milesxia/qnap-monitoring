# T07.3 Changelog

## 1.0.0
- Added Docker-Panel schemaVersion 4 JSON backup parser.
- Preserved group/card ordering, desktop layout coordinates and per-device visibility metadata.
- Added durable sanitized migration profile records and raster background asset storage; staged import payloads remain protected by the T07.2 Vault.
- Added read-only Docker-Panel health provider and image auto-discovery signature.
- Added profile inventory/detail/asset download API endpoints.
- Explicitly excluded source credentials and source Docker IDs from direct migration.
