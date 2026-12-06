"""Create the initial SignalDesk tables."""
from alembic import op

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS issues (
            id UUID PRIMARY KEY,
            service VARCHAR(100) NOT NULL,
            fingerprint VARCHAR(64) NOT NULL UNIQUE,
            sample_message VARCHAR(2000) NOT NULL,
            occurrence_count INTEGER NOT NULL DEFAULT 1,
            first_seen TIMESTAMPTZ NOT NULL,
            last_seen TIMESTAMPTZ NOT NULL,
            status VARCHAR(20) NOT NULL DEFAULT 'open'
        )
    """)
    op.execute("""
        CREATE TABLE IF NOT EXISTS events (
            id UUID PRIMARY KEY,
            issue_id UUID REFERENCES issues(id),
            service VARCHAR(100) NOT NULL,
            message VARCHAR(2000) NOT NULL,
            occurred_at TIMESTAMPTZ,
            environment VARCHAR(50) NOT NULL,
            received_at TIMESTAMPTZ NOT NULL,
            client_event_id UUID
        )
    """)
    op.execute("""
        CREATE TABLE IF NOT EXISTS incident_notes (
            id UUID PRIMARY KEY,
            issue_id UUID NOT NULL REFERENCES issues(id) ON DELETE CASCADE,
            body VARCHAR(4000) NOT NULL,
            author VARCHAR(100) NOT NULL,
            created_at TIMESTAMPTZ NOT NULL
        )
    """)
    op.execute("""
        CREATE TABLE IF NOT EXISTS deployments (
            id UUID PRIMARY KEY,
            service VARCHAR(100) NOT NULL,
            version VARCHAR(100) NOT NULL,
            commit_sha VARCHAR(100),
            deployed_at TIMESTAMPTZ NOT NULL
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS events_received_at_idx ON events (received_at DESC)")
    op.execute("CREATE INDEX IF NOT EXISTS issues_last_seen_idx ON issues (last_seen DESC)")
    op.execute("CREATE INDEX IF NOT EXISTS deployments_service_time_idx ON deployments (service, deployed_at DESC)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS incident_notes")
    op.execute("DROP TABLE IF EXISTS deployments")
    op.execute("DROP TABLE IF EXISTS events")
    op.execute("DROP TABLE IF EXISTS issues")
