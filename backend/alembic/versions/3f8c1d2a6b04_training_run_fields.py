"""training_runs 增加 project_id / message / started_at / ended_at

Revision ID: 3f8c1d2a6b04
Revises: 7c1a2f4b9d31
Create Date: 2026-12-04 23:50:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "3f8c1d2a6b04"
down_revision: str | Sequence[str] | None = "7c1a2f4b9d31"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("training_runs", sa.Column("project_id", sa.BigInteger(), nullable=True))
    op.add_column(
        "training_runs",
        sa.Column("message", sa.Text(), server_default="", nullable=False),
    )
    op.add_column(
        "training_runs",
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "training_runs",
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_training_runs_project_id",
        "training_runs",
        "projects",
        ["project_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index("idx_training_project", "training_runs", ["project_id"])


def downgrade() -> None:
    op.drop_index("idx_training_project", table_name="training_runs")
    op.drop_constraint("fk_training_runs_project_id", "training_runs", type_="foreignkey")
    op.drop_column("training_runs", "ended_at")
    op.drop_column("training_runs", "started_at")
    op.drop_column("training_runs", "message")
    op.drop_column("training_runs", "project_id")
