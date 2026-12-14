"""models 增加 family（权重型号标签）

模型卡片上显示的型号名（yolo11n-seg、sam2.1_t 等），替代笼统的 "AIHUB"。
服务端 ORM（app/models/dataset.py:146）与 builtin_models 的补种逻辑都已引用
该字段，但迁移链里漏了对应的 DDL，导致全新部署后 models 表缺列：
启动时「内置模型补种」跳过，之后任何查模型列表的请求都会报
`column models.family does not exist`。

Revision ID: a1c5e7f9d2b4
Revises: b3d7f1a95c42
Create Date: 2026-12-14 12:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "a1c5e7f9d2b4"
down_revision: str | Sequence[str] | None = "b3d7f1a95c42"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "models",
        sa.Column("family", sa.String(64), server_default="", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("models", "family")
