"""models 增加 kind（detector / interactor），并放开 model_type 约束

交互式分割（SAM）和检测器走同一个 models 表，靠 kind 区分前端的模型下拉；
model_type 之前只允许 'yolo'，现在多一个 'sam'。

Revision ID: 8a1f3c7d2e90
Revises: 5b2e7c9f1a38
Create Date: 2026-12-05 17:40:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "8a1f3c7d2e90"
down_revision: str | Sequence[str] | None = "5b2e7c9f1a38"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "models",
        sa.Column("kind", sa.String(16), server_default="detector", nullable=False),
    )
    op.drop_constraint("ck_models_type", "models", type_="check")
    op.create_check_constraint(
        "ck_models_type", "models", "model_type IN ('yolo', 'sam')"
    )
    op.create_check_constraint(
        "ck_models_kind", "models", "kind IN ('detector', 'interactor')"
    )


def downgrade() -> None:
    op.drop_constraint("ck_models_kind", "models", type_="check")
    op.drop_constraint("ck_models_type", "models", type_="check")
    op.create_check_constraint("ck_models_type", "models", "model_type IN ('yolo')")
    op.drop_column("models", "kind")
