"""Add project scopes, key records, and rate limits."""
from alembic import op

revision = "0002_project_scopes"
down_revision = "0001_initial"
branch_labels = None
depends_on = None

DEFAULT_PROJECT = "11111111-1111-4111-8111-111111111111"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS projects (
            id UUID PRIMARY KEY,
            name VARCHAR(100) NOT NULL,
            created_at TIMESTAMPTZ NOT NULL
        )
    """)
    op.execute(f"""
        INSERT INTO projects (id, name, created_at)
        VALUES ('{DEFAULT_PROJECT}', 'Demo workspace', now())
        ON CONFLICT (id) DO NOTHING
    """)
    op.execute("""
        CREATE TABLE IF NOT EXISTS project_api_keys (
            id UUID PRIMARY KEY,
            project_id UUID NOT NULL REFERENCES projects(id),
            name VARCHAR(100) NOT NULL,
            key_prefix VARCHAR(24) NOT NULL,
            key_hash VARCHAR(64) NOT NULL UNIQUE,
            created_at TIMESTAMPTZ NOT NULL,
            last_used_at TIMESTAMPTZ,
            revoked_at TIMESTAMPTZ
        )
    """)
    op.execute("""
        CREATE TABLE IF NOT EXISTS project_rate_limits (
            project_id UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            window_start TIMESTAMPTZ NOT NULL,
            request_count INTEGER NOT NULL,
            PRIMARY KEY (project_id, window_start)
        )
    """)
    for table in ("issues", "events", "deployments"):
        op.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS project_id UUID")
        op.execute(f"UPDATE {table} SET project_id = '{DEFAULT_PROJECT}' WHERE project_id IS NULL")
        op.execute(f"ALTER TABLE {table} ALTER COLUMN project_id SET NOT NULL")
        op.execute(f"""
            DO $$ BEGIN
                IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = '{table}_project_id_fkey') THEN
                    ALTER TABLE {table} ADD CONSTRAINT {table}_project_id_fkey
                    FOREIGN KEY (project_id) REFERENCES projects(id);
                END IF;
            END $$;
        """)
    op.execute("ALTER TABLE issues DROP CONSTRAINT IF EXISTS issues_fingerprint_key")
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS issues_project_fingerprint_uq ON issues (project_id, fingerprint)")
    op.execute("DROP INDEX IF EXISTS events_service_client_id_uq")
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS events_service_client_id_uq ON events (project_id, service, client_event_id) WHERE client_event_id IS NOT NULL")
    op.execute("CREATE INDEX IF NOT EXISTS project_api_keys_project_idx ON project_api_keys (project_id, created_at DESC)")


def downgrade() -> None:
    raise RuntimeError("Project-scope downgrade can merge tenant data; back up and migrate manually.")
