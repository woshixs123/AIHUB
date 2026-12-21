"""Track automatic ONNX export state for completed training runs."""

import sqlalchemy as sa

from alembic import op

revision = "a9c4e7b2d610"
down_revision = "f61074000005"


def upgrade():
    op.add_column(
        "training_runs",
        sa.Column(
            "onnx_status",
            sa.String(length=16),
            nullable=False,
            server_default="not_applicable",
        ),
    )
    op.execute("DROP TRIGGER aihub_stream ON training_runs")
    op.execute("""CREATE TRIGGER aihub_stream AFTER INSERT OR DELETE OR UPDATE OF
        status, progress, metrics, message, resource_peaks, termination_reason,
        project_id, owner_id, phase, cancel_requested_at, onnx_status ON training_runs
        FOR EACH ROW EXECUTE FUNCTION aihub_stream_signal()""")


def downgrade():
    op.execute("DROP TRIGGER aihub_stream ON training_runs")
    op.execute("""CREATE TRIGGER aihub_stream AFTER INSERT OR DELETE OR UPDATE OF
        status, progress, metrics, message, resource_peaks, termination_reason,
        project_id, owner_id, phase, cancel_requested_at ON training_runs
        FOR EACH ROW EXECUTE FUNCTION aihub_stream_signal()""")
    op.drop_column("training_runs", "onnx_status")
