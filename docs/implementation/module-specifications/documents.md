# Module specification — `documents` (platform)

Owner: shared platform base (anyone may change it, in small separate commits, telling the others) · Built by Aarya on 25 Nov 2026 (Ayush informed) · Consumers: every module that stores files (capex, materials, services,
quotations, vendors, vendor portal, grn, invoices, …) · Status: specification for review.
Founder approval 22 Nov 2026: private storage, tenant isolation, file validation,
metadata, permission-checked access.

## Responsibilities
Store and serve files. **It does not decide who may see a business record**: the owning
module checks its own permission and scope, then asks `documents` for a short-lived
download link. `documents` enforces tenant isolation, ownership by module and validation.

## Tables (owned)
| Table | Columns |
|---|---|
| `documents` | id, org_id, owner_module, purpose, subject_type, subject_id, original_filename, safe_filename, content_type (sniffed), size_bytes, sha256, storage_key, scan_status (`not_scanned`/`clean`/`infected`), uploaded_by, uploaded_at, deleted_at |

Forced RLS on `org_id`. Vendor-uploaded files carry the vendor's `org_id`; sharing a file
with a buyer is done by the owning module (e.g. quotations) exposing it, never by changing
`org_id`.

## Public interface (Python, for all modules)
```python
store(db, *, org_id, owner_module, purpose, filename, data: bytes | stream,
      subject: tuple[str, str] | None, uploaded_by) -> DocumentRef
get(db, document_id, *, owner_module) -> DocumentMeta          # refuses other modules' files
read_bytes(db, document_id, *, owner_module) -> bytes           # for parsers / ai_gateway
download_link(db, document_id, *, owner_module, principal, ttl_seconds=300) -> str
soft_delete(db, document_id, *, owner_module, actor) -> None
```
Each module registers its purposes and allowed types in its manifest, e.g.
`capex: tender_document → pdf, docx; boq → xlsx, csv`.

## Validation
- Allow-list of content types per purpose; type decided by **content sniffing** (magic
  bytes), not the client's header or extension. Mismatch → refused.
- Size limit per purpose (configuration; values are an operational setting, recorded in
  `OPS` config, not business rules).
- Filenames sanitised (no paths, control characters, double extensions executed).
- SHA-256 stored; duplicate uploads in the same subject detectable.
- Malware scanning is a port. Until a scanner is chosen, status is `not_scanned` and is
  shown as such; production configuration must select a scanner (same guard pattern as
  messaging) — **decision needed: BRG-P2**.

## Storage
Port `ObjectStorage` with adapters: `local` (development/test, outside the web root) and
`s3` (S3-compatible, for all three deployment models). Keys are
`{org_id}/{owner_module}/{document_id}`; no public buckets.

## Downloads
`GET /api/v1/documents/download/{token}`: token is an HMAC-signed, single-document,
single-organisation, user-bound value expiring in ≤ 5 minutes. Served with
`Content-Disposition: attachment`, the sniffed content type, `X-Content-Type-Options:
nosniff`. Every link issue and download is audited.

## Permissions
None of its own for business access (owning modules decide). Platform permission
`documents.purge` (platform-only) for retention operations — retention policy BRG-P3.

## Tests
Cross-tenant read refused (RLS and API); another module cannot read a module's file;
spoofed content type refused; oversize refused; expired / tampered / other-user token
refused; download audited; no file reachable without a link.

## Implementation status (25 Nov 2026)

Built: `app/platform/documents` — table with forced RLS and write-once trigger; content
sniffing (pdf, png, jpeg, docx, xlsx, csv/txt); per-module purposes in manifests
(`document_purposes`: id, types, max_mb); safe filenames; SHA-256 and duplicate detection
per subject; `local` storage adapter; HMAC-signed, user-bound download links (≤ 5 min,
audited issue and download, `Content-Disposition: attachment`, `nosniff`, `no-store`);
`documents_shared_meta()` for files an owning module shares across organisations;
soft delete. Production refuses `GOXL_STORAGE_BACKEND=local`.

Not built yet: S3-compatible adapter (needed before production), malware-scanner port
(BRG-P2 — status stays `not_scanned`), `documents.purge` and retention (BRG-P3).
