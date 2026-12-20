"""One waiting or running training per project."""

import sqlalchemy as sa

from alembic import op

revision = "f61074000005"
down_revision = "e41074000004"


def upgrade():
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.execute("CREATE INDEX ix_projects_name_trgm ON projects USING gin (name gin_trgm_ops)")
    # Keep submissions from racing the preflight check. Never discard queued work.
    op.execute("LOCK TABLE training_runs IN SHARE MODE")
    op.execute("""
        DO $$ DECLARE conflicts text;
        BEGIN
            SELECT string_agg(project_id::text, ', ') INTO conflicts FROM (
                SELECT project_id FROM training_runs
                WHERE project_id IS NOT NULL AND status IN ('queued','running')
                GROUP BY project_id HAVING count(*) > 1 ORDER BY project_id LIMIT 20
            ) duplicates;
            IF conflicts IS NOT NULL THEN
                RAISE EXCEPTION 'Duplicate active trainings for project IDs: %. Drain or cancel duplicates before retrying.', conflicts;
            END IF;
        END $$""")
    op.create_index(
        "uq_training_project_active",
        "training_runs",
        ["project_id"],
        unique=True,
        postgresql_where=sa.text("project_id IS NOT NULL AND status IN ('queued','running')"),
    )


def downgrade():
    op.drop_index("ix_projects_name_trgm", table_name="projects")
    op.drop_index("uq_training_project_active", table_name="training_runs")
