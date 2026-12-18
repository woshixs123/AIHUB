"""Commit-ordered training signals and stream access invalidation."""

from alembic import op

revision = "d3a470010003"
down_revision = "cfd7820a0002"


def upgrade():
    op.execute("""
    CREATE FUNCTION aihub_stream_signal() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE msg json;
    BEGIN
      IF TG_TABLE_NAME = 'training_runs' THEN
        IF TG_OP = 'DELETE' THEN
          msg := json_build_object('kind','deleted','id',OLD.id,
              'project',OLD.project_id,'owner',OLD.owner_id);
        ELSE
          msg := json_build_object('kind',
            CASE WHEN TG_OP = 'INSERT' THEN 'created'
                 WHEN NEW.status = 'finished' THEN 'finished'
                 WHEN NEW.termination_reason = 'cancelled' THEN 'cancelled'
                 WHEN NEW.status = 'failed' THEN 'failed'
                 ELSE 'progress' END, 'id', NEW.id);
        END IF;
      ELSIF TG_TABLE_NAME = 'projects' THEN
        msg := json_build_object('kind', 'projects', 'id', OLD.id,
          'previous', json_build_array(OLD.owner_id, OLD.assignee_id),
          'current', CASE WHEN TG_OP = 'DELETE' THEN '[]'::json
                          ELSE json_build_array(NEW.owner_id, NEW.assignee_id) END);
      ELSE
        msg := json_build_object('kind', TG_TABLE_NAME, 'id', OLD.id);
      END IF;
      PERFORM pg_notify('aihub_events', msg::text);
      RETURN NULL;
    END $$""")
    for table, events in (
        (
            "training_runs",
            "INSERT OR DELETE OR UPDATE OF status,progress,metrics,message,resource_peaks,termination_reason,project_id,owner_id",
        ),
        ("projects", "DELETE OR UPDATE OF owner_id,assignee_id"),
        ("users", "DELETE OR UPDATE OF role,is_active,password_hash"),
    ):
        op.execute(
            f"CREATE TRIGGER aihub_stream AFTER {events} ON {table} FOR EACH ROW EXECUTE FUNCTION aihub_stream_signal()"
        )


def downgrade():
    for table in ("training_runs", "projects", "users"):
        op.execute(f"DROP TRIGGER aihub_stream ON {table}")
    op.execute("DROP FUNCTION aihub_stream_signal()")
