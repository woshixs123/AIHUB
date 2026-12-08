"""users 增加姓名（last_name / first_name）

对齐 CVAT Django User 的 first_name / last_name。AIHUB 早期简化时只留了
username，注册页的两个姓名输入框提交后被直接丢弃（UserOut 里硬编码返回空串）。
这里补上真实列，列名沿用 CVAT 的 last_name / first_name，中文习惯先姓后名，
录入顺序与显示拼接都在前端处理。允许空串：注册时姓名非必填。

Revision ID: d5e2a8c4f701
Revises: b3f81a6d47c2
Create Date: 2026-12-08 10:50:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d5e2a8c4f701"
down_revision: str | Sequence[str] | None = "b3f81a6d47c2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("last_name", sa.String(64), server_default="", nullable=False),
    )
    op.add_column(
        "users",
        sa.Column("first_name", sa.String(64), server_default="", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("users", "first_name")
    op.drop_column("users", "last_name")
