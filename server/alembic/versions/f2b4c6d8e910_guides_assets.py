"""标注指南与指南图片

对齐 CVAT engine 的 AnnotationGuide / Asset（cvat/apps/engine/models.py）。
本项目的 ``assets`` 表已被任务图片占用，故指南图片落在 ``guide_assets``，
对外仍走 ``/api/assets``。

Revision ID: f2b4c6d8e910
Revises: d5e2a8c4f701
Create Date: 2026-12-10 01:20:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "f2b4c6d8e910"
down_revision: str | Sequence[str] | None = "d5e2a8c4f701"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "guides",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=True),
        sa.Column("task_id", sa.BigInteger(), nullable=True),
        sa.Column("markdown", sa.Text(), server_default="", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["task_id"], ["tasks.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            "(project_id IS NULL) <> (task_id IS NULL)", name="ck_guides_target_exclusive"
        ),
        sa.UniqueConstraint("project_id", name="uq_guides_project"),
        sa.UniqueConstraint("task_id", name="uq_guides_task"),
    )

    op.create_table(
        "guide_assets",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("guide_id", sa.BigInteger(), nullable=False),
        sa.Column("filename", sa.String(length=1024), nullable=False),
        sa.Column("mime", sa.String(length=128), nullable=False),
        sa.Column("size", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("owner_id", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["guide_id"], ["guides.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_guide_assets_guide", "guide_assets", ["guide_id"])


def downgrade() -> None:
    op.drop_index("idx_guide_assets_guide", table_name="guide_assets")
    op.drop_table("guide_assets")
    op.drop_table("guides")
