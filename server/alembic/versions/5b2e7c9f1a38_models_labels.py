"""models 增加 labels（类别名列表）

Revision ID: 5b2e7c9f1a38
Revises: 3f8c1d2a6b04
Create Date: 2026-12-05 01:20:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "5b2e7c9f1a38"
down_revision: str | Sequence[str] | None = "3f8c1d2a6b04"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "models",
        sa.Column(
            "labels",
            postgresql.JSONB(),
            server_default="[]",
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("models", "labels")
