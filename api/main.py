import asyncio
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import os
import re
import secrets
from pathlib import Path
from uuid import UUID, uuid4
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field
import psycopg
from alembic import command
from alembic.config import Config

load_dotenv()
DATABASE_URL = os.getenv("DATABASE_URL")
INGESTION_KEY = os.getenv("SIGNALDESK_INGESTION_KEY")
ADMIN_KEY = os.getenv("SIGNALDESK_ADMIN_KEY")
INGESTION_PER_MINUTE = int(os.getenv("SIGNALDESK_INGESTION_PER_MINUTE", "60"))
MAX_EVENT_BYTES = 16_384
last_rate_limit_cleanup = datetime.now(timezone.utc)
DEFAULT_PROJECT_ID = UUID("11111111-1111-4111-8111-111111111111")

app = FastAPI(
    title="SignalDesk API",
    description="A lightweight incident-triage API for small software teams.",
    version="0.1.0",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
    allow_credentials=False,
    allow_methods=["GET", "POST", "PATCH"],
    allow_headers=["Content-Type", "X-API-Key", "X-Admin-Key"],
)


@app.middleware("http")
async def limit_event_payload_size(request: Request, call_next):
    if request.method == "POST" and request.url.path == "/v1/events":
        content_length = request.headers.get("content-length", "")
        if content_length.isdigit() and int(content_length) > MAX_EVENT_BYTES:
            return JSONResponse(
                status_code=413,
                content={"detail": f"Event payload exceeds {MAX_EVENT_BYTES} bytes"},
            )
    return await call_next(request)


class ErrorEvent(BaseModel):
    """The first version of an error event sent by an application."""

    model_config = ConfigDict(extra="forbid")

    service: str = Field(min_length=1, max_length=100)
    message: str = Field(min_length=1, max_length=2000)
    occurred_at: datetime | None = None
    environment: str = Field(default="development", max_length=50)
    client_event_id: UUID | None = None


class EventAccepted(BaseModel):
    status: str
    event_id: UUID
    issue_id: UUID
    service: str
    received_at: datetime


class EventRecord(EventAccepted):
    issue_id: UUID | None
    message: str
    occurred_at: datetime | None
    environment: str


class IssueRecord(BaseModel):
    id: UUID
    service: str
    fingerprint: str
    sample_message: str
    occurrence_count: int
    first_seen: datetime
    last_seen: datetime
    status: str


class IssueStatusUpdate(BaseModel):
    status: Literal["open", "resolved"]


class NoteCreate(BaseModel):
    body: str = Field(min_length=1, max_length=4000)
    author: str = Field(default="You", min_length=1, max_length=100)


class NoteRecord(BaseModel):
    id: UUID
    issue_id: UUID
    body: str
    author: str
    created_at: datetime


class DeploymentCreate(BaseModel):
    service: str = Field(min_length=1, max_length=100)
    version: str = Field(min_length=1, max_length=100)
    commit_sha: str | None = Field(default=None, max_length=100)
    deployed_at: datetime | None = None


class DeploymentRecord(BaseModel):
    id: UUID
    service: str
    version: str
    commit_sha: str | None
    deployed_at: datetime


class EventBucket(BaseModel):
    bucket_start: datetime
    count: int


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class ProjectRecord(BaseModel):
    id: UUID
    name: str
    created_at: datetime


class ProjectKeyCreate(BaseModel):
    name: str = Field(default="Application key", min_length=1, max_length=100)


class ProjectKeyRecord(BaseModel):
    id: UUID
    project_id: UUID
    name: str
    key_prefix: str
    created_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None


class ProjectKeyCreated(ProjectKeyRecord):
    secret: str


class ProjectCreated(BaseModel):
    project: ProjectRecord
    initial_key: ProjectKeyCreated


class IssueDetail(BaseModel):
    issue: IssueRecord
    events: list[EventRecord]
    notes: list[NoteRecord]
    deployments: list[DeploymentRecord]


def key_digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def require_api_key(
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> UUID:
    """Authenticate a project key and return its project scope."""
    if not x_api_key:
        raise HTTPException(status_code=401, detail="Invalid or missing API key")
    digest = key_digest(x_api_key)
    with psycopg.connect(DATABASE_URL) as connection:
        row = connection.execute(
            """
            SELECT project_id, id
            FROM project_api_keys
            WHERE key_hash = %s AND revoked_at IS NULL
            """,
            (digest,),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=401, detail="Invalid or revoked API key")
    with psycopg.connect(DATABASE_URL) as connection:
        connection.execute(
            """
            UPDATE project_api_keys SET last_used_at = now()
            WHERE id = %s AND (last_used_at IS NULL OR last_used_at < now() - INTERVAL '5 minutes')
            """,
            (row[1],),
        )
    return row[0]


def require_admin_key(
    x_admin_key: str | None = Header(default=None, alias="X-Admin-Key"),
) -> None:
    """Restrict project and key management to the local administrator."""
    if not ADMIN_KEY:
        raise HTTPException(status_code=503, detail="Admin key is not configured")
    if not x_admin_key or not hmac.compare_digest(x_admin_key, ADMIN_KEY):
        raise HTTPException(status_code=401, detail="Invalid or missing admin key")


def record_ingestion_attempt(project_id: UUID) -> tuple[int, int]:
    """Consume one slot in the project's fixed one-minute window."""
    global last_rate_limit_cleanup
    now = datetime.now(timezone.utc)
    window_start = now.replace(second=0, microsecond=0)
    with psycopg.connect(DATABASE_URL) as connection:
        row = connection.execute(
            """
            INSERT INTO project_rate_limits (project_id, window_start, request_count)
            VALUES (%s, %s, 1)
            ON CONFLICT (project_id, window_start) DO UPDATE
            SET request_count = project_rate_limits.request_count + 1
            RETURNING request_count
            """,
            (project_id, window_start),
        ).fetchone()
        if now - last_rate_limit_cleanup > timedelta(hours=1):
            connection.execute(
                "DELETE FROM project_rate_limits WHERE window_start < %s - INTERVAL '24 hours'",
                (now,),
            )
            last_rate_limit_cleanup = now
    return row[0], 60 - now.second


def save_event(event: ErrorEvent, project_id: UUID) -> tuple[UUID, UUID, datetime]:
    """Group a failure and save the event in one database transaction."""
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL is missing. Add it to api/.env.")

    event_id = uuid4()
    received_at = datetime.now(timezone.utc)
    observed_at = event.occurred_at or received_at
    normalized_message = re.sub(r"\d+", "#", event.message.lower())
    fingerprint = hashlib.sha256(
        f"{event.service.lower()}:{normalized_message}".encode("utf-8")
    ).hexdigest()
    with psycopg.connect(DATABASE_URL) as connection:
        if event.client_event_id:
            lock_key = f"{project_id}:{event.service.lower()}:{event.client_event_id}"
            connection.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                (lock_key,),
            )
            existing = connection.execute(
                """
                SELECT id, issue_id, received_at FROM events
                WHERE project_id = %s AND service = %s AND client_event_id = %s
                """,
                (project_id, event.service, event.client_event_id),
            ).fetchone()
            if existing:
                return existing[0], existing[1], existing[2]

        issue = connection.execute(
            """
            INSERT INTO issues
                (id, project_id, service, fingerprint, sample_message, first_seen, last_seen)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (project_id, fingerprint) DO UPDATE SET
                occurrence_count = issues.occurrence_count + 1,
                last_seen = GREATEST(issues.last_seen, EXCLUDED.last_seen)
            RETURNING id
            """,
            (uuid4(), project_id, event.service, fingerprint, event.message, observed_at, observed_at),
        ).fetchone()
        issue_id = issue[0]
        connection.execute(
            """
            INSERT INTO events
                (id, issue_id, service, message, occurred_at, environment, received_at,
                 client_event_id, project_id)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                event_id,
                issue_id,
                event.service,
                event.message,
                event.occurred_at,
                event.environment,
                received_at,
                event.client_event_id,
                project_id,
            ),
        )
    return event_id, issue_id, received_at


@app.on_event("startup")
def initialize_database() -> None:
    """Apply tracked schema changes and seed the default local project key."""
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL is missing. Add it to api/.env.")
    if not INGESTION_KEY:
        raise RuntimeError("SIGNALDESK_INGESTION_KEY is missing from api/.env.")

    config = Config(str(Path(__file__).with_name("alembic.ini")))
    sqlalchemy_url = DATABASE_URL.replace(
        "postgresql://", "postgresql+psycopg://", 1
    )
    config.set_main_option("sqlalchemy.url", sqlalchemy_url.replace("%", "%%"))
    command.upgrade(config, "head")

    with psycopg.connect(DATABASE_URL) as connection:
        connection.execute(
            """
            INSERT INTO project_api_keys
                (id, project_id, name, key_prefix, key_hash, created_at)
            VALUES (%s, %s, 'Initial local key', %s, %s, now())
            ON CONFLICT (key_hash) DO NOTHING
            """,
            (uuid4(), DEFAULT_PROJECT_ID, INGESTION_KEY[:16], key_digest(INGESTION_KEY)),
        )
@app.get("/health")
def health_check() -> dict[str, str]:
    """Report whether the API process is responding."""
    return {"status": "ok"}


@app.post(
    "/v1/events", response_model=EventAccepted, status_code=202,
)
def receive_event(
    event: ErrorEvent,
    project_id: UUID = Depends(require_api_key),
) -> EventAccepted:
    """Validate and save an error event, then acknowledge receipt."""
    request_count, retry_after = record_ingestion_attempt(project_id)
    if request_count > INGESTION_PER_MINUTE:
        raise HTTPException(
            status_code=429,
            detail=f"Project event limit reached ({INGESTION_PER_MINUTE} per minute)",
            headers={"Retry-After": str(retry_after)},
        )
    event_id, issue_id, received_at = save_event(event, project_id)
    return EventAccepted(
        status="accepted",
        event_id=event_id,
        issue_id=issue_id,
        service=event.service,
        received_at=received_at,
    )


@app.get("/v1/events", response_model=list[EventRecord])
def list_events(
    limit: int = Query(default=20, ge=1, le=100),
    project_id: UUID = Depends(require_api_key),
) -> list[EventRecord]:
    """Return the newest saved events, up to 100 at a time."""
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL is missing. Add it to api/.env.")

    with psycopg.connect(DATABASE_URL) as connection:
        rows = connection.execute(
            """
            SELECT id, issue_id, service, message, occurred_at, environment, received_at
            FROM events WHERE project_id = %s
            ORDER BY received_at DESC
            LIMIT %s
            """,
            (project_id, limit),
        ).fetchall()

    return [
        EventRecord(
            event_id=row[0],
            issue_id=row[1],
            service=row[2],
            message=row[3],
            occurred_at=row[4],
            environment=row[5],
            received_at=row[6],
            status="stored",
        )
        for row in rows
    ]


@app.get("/v1/issues", response_model=list[IssueRecord])
def list_issues(
    limit: int = Query(default=20, ge=1, le=100),
    project_id: UUID = Depends(require_api_key),
) -> list[IssueRecord]:
    """Return the most recently seen grouped failures."""
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL is missing. Add it to api/.env.")
    with psycopg.connect(DATABASE_URL) as connection:
        rows = connection.execute(
            """
            SELECT id, service, fingerprint, sample_message, occurrence_count,
                   first_seen, last_seen, status
            FROM issues WHERE project_id = %s
            ORDER BY last_seen DESC
            LIMIT %s
            """,
            (project_id, limit),
        ).fetchall()
    return [IssueRecord(**dict(zip(
        ("id", "service", "fingerprint", "sample_message", "occurrence_count",
         "first_seen", "last_seen", "status"), row
    ))) for row in rows]


@app.get("/v1/metrics/events", response_model=list[EventBucket])
def event_volume(project_id: UUID = Depends(require_api_key)) -> list[EventBucket]:
    """Return event counts for each of the last 24 UTC hours."""
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL is missing. Add it to api/.env.")
    current_hour = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    start = current_hour - timedelta(hours=23)
    with psycopg.connect(DATABASE_URL) as connection:
        rows = connection.execute(
            """
            SELECT date_trunc('hour', received_at) AS bucket_start, COUNT(*)
            FROM events
            WHERE project_id = %s AND received_at >= %s
            GROUP BY bucket_start
            ORDER BY bucket_start
            """,
            (project_id, start),
        ).fetchall()
    counts = {row[0]: row[1] for row in rows}
    return [
        EventBucket(bucket_start=start + timedelta(hours=offset),
                    count=counts.get(start + timedelta(hours=offset), 0))
        for offset in range(24)
    ]


async def issue_update_stream(project_id: UUID):
    """Send a fresh issue snapshot when stored issue data changes."""
    previous = ""
    while True:
        try:
            current = await asyncio.to_thread(
                lambda: json.dumps(jsonable_encoder(list_issues(100, project_id)))
            )
            if current != previous:
                yield f"data: {current}\n\n"
                previous = current
        except Exception:
            # Keep the connection alive; EventSource will reconnect if needed.
            yield ": temporarily unable to read issues\n\n"
        await asyncio.sleep(2)


@app.get("/v1/stream")
def stream_issues(project_id: UUID = Depends(require_api_key)) -> StreamingResponse:
    """Stream issue changes to the browser with Server-Sent Events."""
    return StreamingResponse(
        issue_update_stream(project_id),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.patch("/v1/issues/{issue_id}", response_model=IssueRecord)
def update_issue_status(
    issue_id: UUID,
    update: IssueStatusUpdate,
    project_id: UUID = Depends(require_api_key),
) -> IssueRecord:
    """Resolve an issue or reopen it when the problem returns."""
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL is missing. Add it to api/.env.")
    with psycopg.connect(DATABASE_URL) as connection:
        row = connection.execute(
            """
            UPDATE issues
            SET status = %s
            WHERE id = %s AND project_id = %s
            RETURNING id, service, fingerprint, sample_message, occurrence_count,
                      first_seen, last_seen, status
            """,
            (update.status, issue_id, project_id),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Issue not found")
    return IssueRecord(**dict(zip(
        ("id", "service", "fingerprint", "sample_message", "occurrence_count",
         "first_seen", "last_seen", "status"), row
    )))


@app.get("/v1/issues/{issue_id}", response_model=IssueDetail)
def get_issue_detail(
    issue_id: UUID,
    project_id: UUID = Depends(require_api_key),
) -> IssueDetail:
    """Return one issue and its event history, newest event first."""
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL is missing. Add it to api/.env.")
    with psycopg.connect(DATABASE_URL) as connection:
        issue_row = connection.execute(
            """
            SELECT id, service, fingerprint, sample_message, occurrence_count,
                   first_seen, last_seen, status
            FROM issues
            WHERE id = %s AND project_id = %s
            """,
            (issue_id, project_id),
        ).fetchone()
        if issue_row is None:
            raise HTTPException(status_code=404, detail="Issue not found")
        event_rows = connection.execute(
            """
            SELECT id, issue_id, service, message, occurred_at, environment, received_at
            FROM events
            WHERE issue_id = %s AND project_id = %s
            ORDER BY received_at DESC
            LIMIT 100
            """,
            (issue_id, project_id),
        ).fetchall()
        note_rows = connection.execute(
            """
            SELECT id, issue_id, body, author, created_at
            FROM incident_notes
            WHERE issue_id = %s
            ORDER BY created_at DESC
            LIMIT 100
            """,
            (issue_id,),
        ).fetchall()
        deployment_rows = connection.execute(
            """
            SELECT id, service, version, commit_sha, deployed_at
            FROM deployments
            WHERE service = %s
              AND project_id = %s
              AND deployed_at BETWEEN %s - INTERVAL '24 hours'
                                  AND %s + INTERVAL '24 hours'
            ORDER BY deployed_at DESC
            LIMIT 20
            """,
            (issue_row[1], project_id, issue_row[6], issue_row[6]),
        ).fetchall()

    issue = IssueRecord(**dict(zip(
        ("id", "service", "fingerprint", "sample_message", "occurrence_count",
         "first_seen", "last_seen", "status"), issue_row
    )))
    events = [EventRecord(
        event_id=row[0], issue_id=row[1], service=row[2], message=row[3],
        occurred_at=row[4], environment=row[5], received_at=row[6], status="stored"
    ) for row in event_rows]
    notes = [NoteRecord(
        id=row[0], issue_id=row[1], body=row[2], author=row[3], created_at=row[4]
    ) for row in note_rows]
    deployments = [DeploymentRecord(
        id=row[0], service=row[1], version=row[2], commit_sha=row[3], deployed_at=row[4]
    ) for row in deployment_rows]
    return IssueDetail(issue=issue, events=events, notes=notes, deployments=deployments)


@app.post(
    "/v1/issues/{issue_id}/notes", response_model=NoteRecord, status_code=201,
)
def add_issue_note(
    issue_id: UUID,
    note: NoteCreate,
    project_id: UUID = Depends(require_api_key),
) -> NoteRecord:
    """Add an investigation note to an existing issue."""
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL is missing. Add it to api/.env.")
    note_id = uuid4()
    created_at = datetime.now(timezone.utc)
    with psycopg.connect(DATABASE_URL) as connection:
        issue = connection.execute(
            "SELECT id FROM issues WHERE id = %s AND project_id = %s", (issue_id, project_id)
        ).fetchone()
        if issue is None:
            raise HTTPException(status_code=404, detail="Issue not found")
        connection.execute(
            """
            INSERT INTO incident_notes (id, issue_id, body, author, created_at)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (note_id, issue_id, note.body, note.author, created_at),
        )
    return NoteRecord(
        id=note_id, issue_id=issue_id, body=note.body,
        author=note.author, created_at=created_at
    )


@app.post(
    "/v1/deployments", response_model=DeploymentRecord, status_code=201,
)
def record_deployment(
    deployment: DeploymentCreate,
    project_id: UUID = Depends(require_api_key),
) -> DeploymentRecord:
    """Record a release marker for a service's incident timeline."""
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL is missing. Add it to api/.env.")
    record = DeploymentRecord(
        id=uuid4(),
        service=deployment.service,
        version=deployment.version,
        commit_sha=deployment.commit_sha,
        deployed_at=deployment.deployed_at or datetime.now(timezone.utc),
    )
    with psycopg.connect(DATABASE_URL) as connection:
        connection.execute(
            """
            INSERT INTO deployments (id, service, version, commit_sha, deployed_at, project_id)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (record.id, record.service, record.version, record.commit_sha, record.deployed_at, project_id),
        )
    return record


@app.get("/v1/admin/projects", response_model=list[ProjectRecord])
def list_projects(
    _admin: None = Depends(require_admin_key),
) -> list[ProjectRecord]:
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL is missing. Add it to api/.env.")
    with psycopg.connect(DATABASE_URL) as connection:
        rows = connection.execute(
            "SELECT id, name, created_at FROM projects ORDER BY created_at"
        ).fetchall()
    return [ProjectRecord(id=row[0], name=row[1], created_at=row[2]) for row in rows]


@app.post("/v1/admin/projects", response_model=ProjectCreated, status_code=201)
def create_project(
    request: ProjectCreate,
    _admin: None = Depends(require_admin_key),
) -> ProjectCreated:
    """Create an isolated project and return its first key once."""
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL is missing. Add it to api/.env.")
    project = ProjectRecord(id=uuid4(), name=request.name, created_at=datetime.now(timezone.utc))
    key_id = uuid4()
    secret = f"sd_live_{secrets.token_urlsafe(32)}"
    key = ProjectKeyCreated(
        id=key_id,
        project_id=project.id,
        name="Initial project key",
        key_prefix=secret[:16],
        created_at=project.created_at,
        last_used_at=None,
        revoked_at=None,
        secret=secret,
    )
    with psycopg.connect(DATABASE_URL) as connection:
        connection.execute(
            "INSERT INTO projects (id, name, created_at) VALUES (%s, %s, %s)",
            (project.id, project.name, project.created_at),
        )
        connection.execute(
            """
            INSERT INTO project_api_keys
                (id, project_id, name, key_prefix, key_hash, created_at)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (key.id, project.id, key.name, key.key_prefix, key_digest(secret), key.created_at),
        )
    return ProjectCreated(project=project, initial_key=key)


@app.get("/v1/admin/projects/{project_id}/keys", response_model=list[ProjectKeyRecord])
def list_project_keys(
    project_id: UUID,
    _admin: None = Depends(require_admin_key),
) -> list[ProjectKeyRecord]:
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL is missing. Add it to api/.env.")
    with psycopg.connect(DATABASE_URL) as connection:
        rows = connection.execute(
            """
            SELECT id, project_id, name, key_prefix, created_at, last_used_at, revoked_at
            FROM project_api_keys WHERE project_id = %s ORDER BY created_at DESC
            """,
            (project_id,),
        ).fetchall()
    return [ProjectKeyRecord(
        id=row[0], project_id=row[1], name=row[2], key_prefix=row[3],
        created_at=row[4], last_used_at=row[5], revoked_at=row[6]
    ) for row in rows]


@app.post(
    "/v1/admin/projects/{project_id}/keys",
    response_model=ProjectKeyCreated,
    status_code=201,
)
def create_project_key(
    project_id: UUID,
    request: ProjectKeyCreate,
    _admin: None = Depends(require_admin_key),
) -> ProjectKeyCreated:
    """Create a project-scoped key; the raw secret is returned only once."""
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL is missing. Add it to api/.env.")
    key_id = uuid4()
    created_at = datetime.now(timezone.utc)
    secret = f"sd_live_{secrets.token_urlsafe(32)}"
    key = ProjectKeyCreated(
        id=key_id,
        project_id=project_id,
        name=request.name,
        key_prefix=secret[:16],
        created_at=created_at,
        last_used_at=None,
        revoked_at=None,
        secret=secret,
    )
    with psycopg.connect(DATABASE_URL) as connection:
        project = connection.execute("SELECT id FROM projects WHERE id = %s", (project_id,)).fetchone()
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found")
        connection.execute(
            """
            INSERT INTO project_api_keys
                (id, project_id, name, key_prefix, key_hash, created_at)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (key.id, project_id, key.name, key.key_prefix, key_digest(secret), created_at),
        )
    return key


@app.delete("/v1/admin/projects/{project_id}/keys/{key_id}", status_code=204)
def revoke_project_key(
    project_id: UUID,
    key_id: UUID,
    _admin: None = Depends(require_admin_key),
) -> None:
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL is missing. Add it to api/.env.")
    with psycopg.connect(DATABASE_URL) as connection:
        row = connection.execute(
            """
            UPDATE project_api_keys SET revoked_at = now()
            WHERE id = %s AND project_id = %s AND revoked_at IS NULL
            RETURNING id
            """,
            (key_id, project_id),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Active project key not found")
