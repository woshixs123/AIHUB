"""Optional notification recipient for a training run."""

import sqlalchemy as sa

from alembic import op

revision = "b62074000006"
down_revision = "a9c4e7b2d610"


def upgrade() -> None:
    op.add_column("training_runs", sa.Column("assignee_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "fk_training_runs_assignee_id", "training_runs", "users",
        ["assignee_id"], ["id"], ondelete="SET NULL",
    )
    op.create_index("ix_training_runs_assignee_id", "training_runs", ["assignee_id"])

    # A user deletion also clears the FK. Publish metadata edits without replaying
    # terminal events or sending a second signal for a combined PATCH.
    op.execute("""
        CREATE FUNCTION aihub_training_metadata_signal() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          PERFORM pg_notify('aihub_events', json_build_object('kind','updated','id',NEW.id)::text);
          RETURN NULL;
        END $$
    """)
    op.execute("""
        CREATE TRIGGER aihub_training_metadata AFTER UPDATE OF name, assignee_id ON training_runs
        FOR EACH ROW WHEN (OLD.name IS DISTINCT FROM NEW.name
                        OR OLD.assignee_id IS DISTINCT FROM NEW.assignee_id)
        EXECUTE FUNCTION aihub_training_metadata_signal()
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER aihub_training_metadata ON training_runs")
    op.execute("DROP FUNCTION aihub_training_metadata_signal()")
    op.drop_index("ix_training_runs_assignee_id", table_name="training_runs")
    op.drop_constraint("fk_training_runs_assignee_id", "training_runs", type_="foreignkey")
    op.drop_column("training_runs", "assignee_id")
