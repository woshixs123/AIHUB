"""Persist media layout without renumbering existing frames."""

import sqlalchemy as sa
from alembic import op

revision = "ab10d6749001"
down_revision = "a3d9f1c7e502"


def upgrade() -> None:
    op.add_column(
        "tasks", sa.Column("data_chunk_size", sa.Integer(), nullable=False, server_default="36")
    )
    op.add_column(
        "tasks",
        sa.Column(
            "chunks_updated_date",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.add_column(
        "tasks", sa.Column("frame_filter", sa.String(32), nullable=False, server_default="")
    )
    op.add_column(
        "tasks", sa.Column("use_cache", sa.Boolean(), nullable=False, server_default=sa.true())
    )


def downgrade() -> None:
    for name in ("use_cache", "frame_filter", "chunks_updated_date", "data_chunk_size"):
        op.drop_column("tasks", name)
