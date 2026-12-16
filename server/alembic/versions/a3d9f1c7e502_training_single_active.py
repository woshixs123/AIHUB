"""training_runs：全局同时只允许一条活跃训练（部分唯一索引）

本项目部署形态是单机单卡，训练子进程都固定使用 GPU 0。此前 ``create_run`` 只按
项目查重（同一项目同时只允许一条 queued/running），不同项目仍能各起一个训练子进程
争同一张显卡的显存。这里改为全局唯一：

* 业务层检查（``services/training.py::create_run``）不再按 project_id 过滤；
* 数据库层用部分唯一索引兜底并发创建竞态：``status IN ('queued','running')``
  的行最多一条（索引列是常量 ``(true)``，使唯一性作用在整张表而非 status 值上）。

升级前若历史数据里同时存在多条活跃行（旧逻辑允许跨项目并发），保留最新的一条
running（没有 running 则保留最新 queued），其余标记为 failed，否则建索引会失败。

Revision ID: a3d9f1c7e502
Revises: f7c2b9e4a813
Create Date: 2026-12-16 13:55:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "a3d9f1c7e502"
down_revision: str | Sequence[str] | None = "f7c2b9e4a813"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INDEX_NAME = "uq_training_runs_single_active"
ACTIVE_WHERE = sa.text("status IN ('queued', 'running')")


def upgrade() -> None:
    # 1) 归一化历史并发活跃行：优先保留 running（多条时保留 id 最大的），否则保留最新 queued
    op.execute(
        """
        UPDATE training_runs
           SET status = 'failed',
               ended_at = COALESCE(ended_at, now()),
               message = 'Superseded by global single-active training limit'
         WHERE status IN ('queued', 'running')
           AND id <> (
               SELECT id
                 FROM training_runs
                WHERE status IN ('queued', 'running')
                ORDER BY (status = 'running') DESC, id DESC
                LIMIT 1
           )
        """
    )
    # 2) 部分唯一索引：常量列 (true) 上唯一 → 最多一条活跃行
    op.create_index(
        INDEX_NAME,
        "training_runs",
        [sa.text("(true)")],
        unique=True,
        postgresql_where=ACTIVE_WHERE,
    )


def downgrade() -> None:
    op.drop_index(INDEX_NAME, table_name="training_runs", postgresql_where=ACTIVE_WHERE)
