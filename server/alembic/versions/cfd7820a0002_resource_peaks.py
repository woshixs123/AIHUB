"""Store independent per-training resource maxima."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "cfd7820a0002"
down_revision = "bf1771000001"


def upgrade():
    op.add_column(
        "training_runs", sa.Column("resource_peaks", JSONB, nullable=False, server_default="{}")
    )


def downgrade():
    op.drop_column("training_runs", "resource_peaks")
