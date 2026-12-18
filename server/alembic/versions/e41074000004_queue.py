"""Durable FIFO, submission deduplication and one GPU slot."""

from alembic import op

revision = "e41074000004"
down_revision = "d3a470010003"


def guard(condition):
    op.execute("LOCK TABLE training_runs IN ACCESS EXCLUSIVE MODE")
    op.execute(f"""
    DO $$ BEGIN
      IF {condition} THEN
        RAISE EXCEPTION 'Drain active trainings before changing queue schema';
      END IF;
    END $$""")
    op.execute("DROP INDEX uq_training_runs_single_active")


def trigger(columns):
    op.execute("DROP TRIGGER aihub_stream ON training_runs")
    op.execute(f"""CREATE TRIGGER aihub_stream AFTER INSERT OR DELETE OR UPDATE OF
        status, progress, metrics, message, resource_peaks, termination_reason,
        project_id, owner_id{columns} ON training_runs
        FOR EACH ROW EXECUTE FUNCTION aihub_stream_signal()""")


def upgrade():
    guard("EXISTS (SELECT 1 FROM training_runs WHERE status = 'running')")
    op.execute("""ALTER TABLE training_runs
        ADD COLUMN phase varchar(16) NOT NULL DEFAULT 'waiting',
        ADD COLUMN idempotency_key varchar(128),
        ADD COLUMN request_hash varchar(64),
        ADD COLUMN cancel_requested_at timestamptz""")
    op.execute("""UPDATE training_runs SET phase = CASE
        WHEN status='finished' THEN 'done'
        WHEN termination_reason='cancelled' OR trim(message)='Cancelled' THEN 'cancelled'
        ELSE 'error' END WHERE status IN ('finished', 'failed')""")
    op.execute(
        "CREATE UNIQUE INDEX uq_training_runs_single_active ON training_runs ((true)) WHERE status='running'"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_training_submission ON training_runs(owner_id,idempotency_key)"
    )
    op.execute(
        "CREATE INDEX ix_training_fifo ON training_runs(created_at,id) WHERE status='queued'"
    )
    trigger(", phase, cancel_requested_at")


def downgrade():
    guard(
        "(SELECT count(*) FROM training_runs WHERE status IN ('running','queued')) > 1 OR EXISTS (SELECT 1 FROM training_runs WHERE status='running')"
    )
    trigger("")
    op.execute("DROP INDEX ix_training_fifo")
    op.execute("DROP INDEX uq_training_submission")
    op.execute(
        "CREATE UNIQUE INDEX uq_training_runs_single_active ON training_runs ((true)) WHERE status IN ('queued','running')"
    )
    op.execute("""ALTER TABLE training_runs DROP COLUMN phase, DROP COLUMN idempotency_key,
        DROP COLUMN request_hash, DROP COLUMN cancel_requested_at""")
