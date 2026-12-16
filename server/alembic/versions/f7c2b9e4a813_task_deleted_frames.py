"""tasks 增加 deleted_frames（删除帧）

对齐 CVAT ``engine.Data.deleted_frames``（``cvat/apps/engine/models.py``）。
此前 AIHUB 的 ``data/meta`` 只有 GET，没有 PATCH；cvat-core 在保存标注前
（``ui/packages/aihub-core/src/session-implementation.ts::Job.frames.save``）
会 ``PATCH /api/jobs/{id}/data/meta`` 提交删除/恢复帧的结果，后端直接 405，
整次保存被判为失败并弹「无法保存标注 Method Not Allowed」。
本表没有独立的 Data 表，帧元数据挂在 Task 上，故列加在 ``tasks``。

Revision ID: f7c2b9e4a813
Revises: e4a7c2b9d1f3
Create Date: 2026-12-16 12:20:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "f7c2b9e4a813"
down_revision: str | Sequence[str] | None = "e4a7c2b9d1f3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "tasks",
        sa.Column(
            "deleted_frames",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("tasks", "deleted_frames")
