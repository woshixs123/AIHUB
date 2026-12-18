"""Training lifecycle, export ownership and durable cleanup work."""

from alembic import op

revision = "bf1771000001"
down_revision = "ab10d6749001"


def upgrade():
    for stmt in (
        "ALTER TABLE training_runs ADD termination_reason varchar(32)",
        "ALTER TABLE requests ADD download_name varchar(256)",
        "ALTER TABLE datasets DROP CONSTRAINT ck_datasets_source_type, ADD CONSTRAINT ck_datasets_source_type CHECK (source_type IN ('project','task','job')), ADD purpose varchar(16) NOT NULL DEFAULT 'legacy', ADD request_id bigint, ADD archive_path text, ADD expires_at timestamptz",
        "CREATE INDEX ix_requests_expiry ON requests(action,status,ended_at) WHERE ended_at IS NOT NULL",
        "CREATE INDEX ix_runs_retention ON training_runs(project_id,created_at DESC,id DESC) WHERE status IN ('finished','failed')",
        "CREATE TABLE cleanup_work (path text PRIMARY KEY, kind text NOT NULL, sha text, run_id bigint, due timestamptz NOT NULL DEFAULT now(), retries int NOT NULL DEFAULT 0, error text)",
        "CREATE INDEX ix_cleanup_due ON cleanup_work(kind,due)",
        "CREATE TABLE cleanup_schedule (name text PRIMARY KEY, next_run timestamptz NOT NULL, cursor_key text, deferred_since timestamptz)",
        """CREATE FUNCTION enqueue_dropped_asset() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF OLD.sha256 <> '' AND OLD.rel_path <> '' THEN
            INSERT INTO cleanup_work(path,kind,sha,due) VALUES (OLD.rel_path,'image',OLD.sha256,clock_timestamp()+interval '1 hour')
            ON CONFLICT(path) DO UPDATE SET due=excluded.due, sha=excluded.sha;
          END IF;
          RETURN OLD;
        END $$""",
        "CREATE TRIGGER asset_cleanup AFTER DELETE OR UPDATE OF rel_path,sha256 ON assets FOR EACH ROW EXECUTE FUNCTION enqueue_dropped_asset()",
    ):
        op.execute(stmt)


def downgrade():
    # Abort rather than silently discard job exports or pending run deletions.
    op.execute(
        "ALTER TABLE datasets DROP CONSTRAINT ck_datasets_source_type, ADD CONSTRAINT ck_datasets_source_type CHECK (source_type IN ('project','task')), DROP purpose, DROP request_id, DROP archive_path, DROP expires_at"
    )
    for stmt in (
        "DROP TRIGGER asset_cleanup ON assets",
        "DROP FUNCTION enqueue_dropped_asset()",
        "DROP TABLE cleanup_schedule,cleanup_work",
        "DROP INDEX ix_requests_expiry,ix_runs_retention",
        "ALTER TABLE requests DROP download_name",
        "ALTER TABLE training_runs DROP termination_reason",
    ):
        op.execute(stmt)
