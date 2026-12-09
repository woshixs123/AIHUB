"""个人访问令牌（PAT）

对齐 CVAT ``cvat/apps/access_tokens/models.py::AccessToken``（本项目只保留必要列：
明文不落库、只存 sha256 ``hashed_key`` 与展示用 ``prefix``）。

Revision ID: b3d7f1a95c42
Revises: f2b4c6d8e910
Create Date: 2026-12-10 02:10:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b3d7f1a95c42"
down_revision: str | Sequence[str] | None = "f2b4c6d8e910"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "access_tokens",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("prefix", sa.String(length=32), nullable=False),
        sa.Column("hashed_key", sa.String(length=64), nullable=False),
        sa.Column("read_only", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("expiry_date", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_date", sa.DateTime(timezone=True), nullable=True),
        sa.Column("owner_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("hashed_key"),
    )
    op.create_index("idx_access_tokens_owner", "access_tokens", ["owner_id"])


def downgrade() -> None:
    op.drop_index("idx_access_tokens_owner", table_name="access_tokens")
    op.drop_table("access_tokens")
