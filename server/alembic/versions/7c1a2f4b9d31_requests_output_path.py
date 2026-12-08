"""requests.output_path：导出产物路径（供 /api/requests/{id}/download 下载）

Revision ID: 7c1a2f4b9d31
Revises: 9d0e9e88bb59
Create Date: 2026-12-04 18:10:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = '7c1a2f4b9d31'
down_revision: Union[str, Sequence[str], None] = '9d0e9e88bb59'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """新增导出产物路径列（默认空串，兼容存量行）。"""
    op.add_column(
        'requests',
        sa.Column('output_path', sa.String(length=1024), server_default='', nullable=False),
    )


def downgrade() -> None:
    op.drop_column('requests', 'output_path')
