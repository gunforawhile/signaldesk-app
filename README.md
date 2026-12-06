# SignalDesk

SignalDesk is an incident-triage MVP for small software teams. It accepts application errors, groups repeats into issues, shows live event volume, and gives engineers an investigation timeline with notes and deployment context.

## What it does

- Ingests validated error events through a FastAPI endpoint protected by an API key.
- Stores events and issue groups in PostgreSQL.
- Groups repeated failures with a stable fingerprint; retries with the same client event ID do not inflate counts.
- Streams issue changes to the dashboard with Server-Sent Events.
- Charts hourly event volume for the last 24 hours.
- Lets an investigator resolve/reopen issues and add notes.
- Records deployment markers and shows nearby releases; a cautious hint appears when an issue event follows a release within an hour.
- Includes a Python demo event generator that uses only the standard library.

## Architecture

See [docs/architecture.md](docs/architecture.md) for the request flow, data model, design decisions, and current limitations.

## Free local setup

The development setup uses free software and runs on your computer: Python, Node.js/npm, Git, PostgreSQL, FastAPI, Next.js, and their open-source packages. No paid API, AI key, cloud hosting, or custom domain is needed.

### 1. Configure the API

Create `api/.env` with your local PostgreSQL connection and a random development key:

```text
DATABASE_URL=postgresql://postgres:YOUR_POSTGRES_PASSWORD@localhost:5432/signaldesk
SIGNALDESK_INGESTION_KEY=YOUR_RANDOM_LOCAL_KEY
SIGNALDESK_ADMIN_KEY=YOUR_SEPARATE_RANDOM_ADMIN_KEY
```

Keep this file private. It is ignored by Git. The ingestion key scopes your local dashboard to the default Demo workspace. Use that same project key in `web/.env.local`:

```text
SIGNALDESK_INGESTION_KEY=YOUR_RANDOM_LOCAL_KEY
SIGNALDESK_API_URL=http://127.0.0.1:8000
```

### 2. Start the API

In PowerShell, from `SignalDesk/api`:

```powershell
.\.venv\Scripts\python.exe -m uvicorn main:app --reload
```

The API creates its starter tables when it starts. Check `http://127.0.0.1:8000/health`. Interactive API docs are at `http://127.0.0.1:8000/docs`; protected routes ask for the `X-API-Key` header.

Project/key management routes use `X-Admin-Key`. They can create an isolated project, issue/revoke project keys, and list key metadata. Raw project keys are shown only once at creation; the database stores hashes.

### 3. Start the dashboard

In a second PowerShell window, from `SignalDesk/web`:

```powershell
npm.cmd run dev
```

Open `http://localhost:3000`.

### 4. Generate demo traffic

In a third PowerShell window, from the `SignalDesk` folder:

```powershell
python scripts\generate_demo_events.py
```

The dashboard receives issue updates live. Run the generator more than once to show repeated-event grouping and a rising chart.

## Useful project paths

- API and database schema setup: `api/main.py`
- Dashboard and live chart: `web/src/app/page.tsx`
- Server-side API proxy: `web/src/app/api/backend/[...path]/route.ts`
- Demo event producer: `scripts/generate_demo_events.py`
- Architecture and decisions: `docs/architecture.md`

## Current limits

This is a local portfolio MVP. It uses one shared development key, has no user accounts or per-team authorization, and has no rate limiting yet. Error grouping currently lowercases messages and replaces digit runs before fingerprinting; real monitoring products need richer stack-trace parsing and configurable grouping. The event stream polls PostgreSQL every two seconds and emits changed issue snapshots. It is suitable for a local demo, not a production on-call service.

## Portfolio presentation

Show the issue list, live 24-hour chart, an issue’s event history and notes, and a deployment marker followed by an event. Explain the retry-safe event ID, PostgreSQL uniqueness constraint/advisory lock, SSE stream, and the limits listed above. Only add performance numbers to a resume after measuring them yourself.

## Project keys

The app creates a default `Demo workspace` and assigns existing local data to it at startup. Its existing `SIGNALDESK_INGESTION_KEY` is seeded as a project key, stored only as a SHA-256 hash, and continues to power the local dashboard. Create a separate `SIGNALDESK_ADMIN_KEY` in `api/.env` to manage projects and keys. Admin routes can create projects, create additional project keys, list key prefixes/last-used metadata, and revoke keys. A new raw project key is returned only when created; the database stores its hash.
- Event ingestion is limited to 60 requests per project per minute by default; `SIGNALDESK_INGESTION_PER_MINUTE` can change the limit. Excess requests receive HTTP 429 with a `Retry-After` value.
- Event request bodies over 16 KiB are rejected, and unknown event fields are rejected instead of silently ignored.
- Per-project keys are issued by the admin endpoints and shown only once; the admin key is separate from project keys.
- Outstanding Alembic revisions are applied at API startup; the initial revision adopts an existing database safely, then the project-scope revision backfills existing rows into Demo workspace.
- `examples/signaldesk_client.py` is a small zero-extra-dependency Python integration client; `examples/run_sample_service.py` simulates a release followed by an error.

## Database migrations

Schema history lives in `api/alembic/versions`. The API applies pending Alembic revisions at startup and then ensures the existing local ingestion key is registered for Demo workspace. The initial revision uses idempotent table creation so a database created by the earlier learning version can be adopted without deleting its data. The next revision assigns old rows to the default project.

## Integrate a sample service

Save a project-scoped key as `SIGNALDESK_DEMO_PROJECT_KEY` in `api/.env`, then run from the project root:

```powershell
python examples\run_sample_service.py
```

The example sends a deployment marker, followed by a structured error event. It uses only Python's standard library. The secret stays in the ignored local `.env` file.

For a compact interview walkthrough and a resume bullet, see [docs/portfolio-walkthrough.md](docs/portfolio-walkthrough.md).
