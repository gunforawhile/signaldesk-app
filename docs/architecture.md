# SignalDesk architecture

## Request and update flow

```mermaid
flowchart LR
    Demo[Python demo sender] -->|POST event + X-API-Key| API[FastAPI]
    Browser[Next.js dashboard] -->|same-origin request| Proxy[Next.js server proxy]
    Proxy -->|adds private X-API-Key| API
    API -->|transaction| DB[(PostgreSQL)]
    API -->|Server-Sent Events| Proxy
    Proxy --> Browser
    API -->|24 hourly buckets| Proxy
```

The browser never receives the API key. The Next.js route handler reads it from the server-only `web/.env.local` file and forwards dashboard requests to FastAPI. The API independently validates the same key for every `/v1` route. `/health` remains public for a simple local availability check.

## Main records

- **Issue**: one grouped failure, identified by a SHA-256 fingerprint and tracked with count, first/last occurrence, and open/resolved state.
- **Event**: one received error occurrence, associated with an issue and timestamped both at occurrence (when supplied) and receipt.
- **Incident note**: investigator-authored context attached to an issue.
- **Deployment**: service version and optional commit recorded at a deployment time.

The API creates the initial tables on startup. The current schema setup uses `CREATE TABLE IF NOT EXISTS` plus additive columns for this learning MVP. A later production stage should replace this startup setup with versioned Alembic migrations.

## Reliability decisions

### Repeat-safe event submission

A sender may supply a `client_event_id`. PostgreSQL advisory transaction locking serializes concurrent retries for the same service and ID. The API returns the originally stored event and issue IDs without increasing the issue count a second time. A partial unique index is the database-level safety net.

### Failure grouping

The current fingerprint is derived from the lowercased service name and a normalized message where digit runs become `#`. PostgreSQL's unique fingerprint and `ON CONFLICT` update keep count and last-seen changes atomic when events arrive together. This is intentionally a simple first grouping rule; stack frames, exception type, environment, and user-configurable grouping are future improvements.

### Live updates

The browser connects to `/v1/stream` using Server-Sent Events. The API checks for issue changes every two seconds and emits a new snapshot only when it changes. The browser refreshes the selected issue and hourly event series when a snapshot arrives. This is a simple local implementation; at larger scale, use a message broker or database change stream rather than one polling loop per browser.

### Deployment correlation

Issue detail includes deployments for the same service within 24 hours of the issue's most recent occurrence. The UI flags a possible link when a linked event arrived within 60 minutes after a deployment. This is a timing heuristic for investigation, not a causal claim.

### Event volume

The metrics endpoint returns 24 UTC-hour buckets based on `received_at`, including zeros. The browser formats bucket times in the viewer's local time zone. This separates event arrival time from the optional timestamp reported by the source application.

## Security boundary and current limits

- A single shared development API key is configured through ignored local `.env` files.
- Keys are compared with a constant-time comparison, but there is not yet a key-management table, rotation workflow, user login, tenant isolation, or rate limit.
- Do not expose this local service to the public internet or use real customer data.
- API keys are secrets; do not place them in `NEXT_PUBLIC_*` variables, source files, screenshots, or Git commits.
- Free hosting plans have changing limits; local PostgreSQL is the durable development environment.

## Project-scoped keys

- Every project has an isolated UUID scope on issues, events, and deployments.
- Project API keys are random high-entropy tokens; PostgreSQL stores a SHA-256 hash, prefix, creation time, last-used time, and revocation time.
- The existing local key becomes the default Demo workspace key on startup. Existing events, issues, and deployments are assigned to that default project without deleting them.
- Admin project/key management uses a separate `SIGNALDESK_ADMIN_KEY` environment secret. The admin key is not accepted for normal data routes.
- Key creation returns a new raw secret once. Rotation means create a replacement key, move the client/dashboard to it, verify it works, then revoke the old key.

## Ingestion limits

Event ingestion uses a PostgreSQL fixed-minute counter scoped to project. The default is 60 accepted attempts per project per minute, configurable with `SIGNALDESK_INGESTION_PER_MINUTE`. Rejected over-limit attempts receive HTTP 429 and `Retry-After`. Event bodies over 16 KiB are rejected; the Pydantic request model also rejects unexpected fields.

## Migrations and integration example

Alembic revisions are stored in `api/alembic/versions`. Revision 0001 creates/adopts the original tables; revision 0002 creates project/key/rate-limit tables, backfills existing records to the default Demo workspace, and scopes fingerprints and idempotency indexes by project. The API applies pending revisions on startup.

The `examples/` client demonstrates how a service sends a deployment marker and an error using a project-scoped key. It uses Python's standard library and does not expose secrets in source code.
