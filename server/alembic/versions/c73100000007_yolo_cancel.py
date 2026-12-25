"""Keep canceled annotation requests visible until expiry."""
import sqlalchemy as sa
from alembic import op

revision = "c73100000007"
down_revision = "b62074000006"


def _statuses(values):
    op.drop_constraint("ck_requests_status", "requests", type_="check")
    op.create_check_constraint("ck_requests_status", "requests", f"status IN ({values})")


def upgrade():
    op.add_column("requests", sa.Column("cancel_requested_at", sa.DateTime(timezone=True)))
    _statuses("'queued', 'started', 'finished', 'failed', 'canceled'")


def downgrade():
    op.execute("UPDATE requests SET status='failed' WHERE status='canceled'")
    _statuses("'queued', 'started', 'finished', 'failed'")
    op.drop_column("requests", "cancel_requested_at")
