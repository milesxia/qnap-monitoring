# T07.3 Security notes

- Source backup credentials are intentionally not represented in the parsed import document. Only credential-field names/presence flags are retained.
- The staged parsed document is sealed by the existing T07.2 Vault. Durable migration profile settings and assets are stored in the app database without source passwords/tokens.
- Migration profile APIs require Administrator permission.
- Raster backgrounds are downloaded as attachments with `X-Content-Type-Options: nosniff` and `Cache-Control: private, no-store`.
- Custom icons continue through the existing T05 sanitizer during commit.
- Container IDs and node IDs are source-system identifiers and must never be trusted as local Docker identities.
