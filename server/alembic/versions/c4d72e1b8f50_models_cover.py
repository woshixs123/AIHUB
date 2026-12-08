"""models 增加 cover（卡片封面图文件名）

对齐 CVAT 的模型预览协议：模型可以各带一张封面，`GET /api/models/{id}/preview`
取图，没有封面返回 204，前端退回空占位。字段只存文件名，目录固定在
`settings.covers_root`，避免把服务器路径写进库、也杜绝目录穿越。

Revision ID: c4d72e1b8f50
Revises: 8a1f3c7d2e90
Create Date: 2026-12-06 08:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c4d72e1b8f50"
down_revision: str | Sequence[str] | None = "8a1f3c7d2e90"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "models",
        sa.Column("cover", sa.String(1024), server_default="", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("models", "cover")
