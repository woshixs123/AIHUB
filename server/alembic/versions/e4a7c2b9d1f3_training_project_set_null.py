"""training_runs：project_id 改 SET NULL + 增加项目名快照

删项目不再删训练记录（用户 2026-12-15 确认的方案）：

* ``training_runs.project_id`` 由 ``ON DELETE CASCADE`` 改为 ``ON DELETE SET NULL``。
  训练产物（best.pt / 日志 / 指标）是独立资产，项目删掉不等于这次训练没发生过；
  旧行为会连带删行，而训练子进程仍在跑，24 小时后兜底任务再按 TTL 把
  ``run_<id>/`` 删掉——权重跟着一起没。
* 新增 ``project_name`` 快照。行留下但 ``project_id`` 为空之后，列表与详情仍要
  显示「哪个项目的这次训练」，光靠 join 是查不出来的。
* 发起人**不加**快照列：``owner_id`` 本来就是 ``SET NULL``，展示时按 id 关联
  ``users`` 即可（用户列删掉后显示为空属预期）。

回填是幂等的：只填 ``project_name = ''`` 的行，重复执行不会覆盖已有值。

Revision ID: e4a7c2b9d1f3
Revises: a1c5e7f9d2b4
Create Date: 2026-12-15 11:20:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e4a7c2b9d1f3"
down_revision: str | Sequence[str] | None = "a1c5e7f9d2b4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FK_NAME = "fk_training_runs_project_id"


def upgrade() -> None:
    # 1) 外键 CASCADE → SET NULL。列本来就可空（nullable=True），不需要动数据。
    op.drop_constraint(FK_NAME, "training_runs", type_="foreignkey")
    op.create_foreign_key(
        FK_NAME,
        "training_runs",
        "projects",
        ["project_id"],
        ["id"],
        ondelete="SET NULL",
    )
    # 2) 项目名快照
    op.add_column(
        "training_runs",
        sa.Column("project_name", sa.String(256), server_default="", nullable=False),
    )
    # 3) 回填：只填空值，重复执行无副作用
    op.execute(
        """
        UPDATE training_runs AS r
           SET project_name = p.name
          FROM projects AS p
         WHERE p.id = r.project_id
           AND r.project_name = ''
        """
    )


def downgrade() -> None:
    # 回退到 CASCADE 是**有损**的：project_id 已经为空的行不会被删（没有父行可级联），
    # 但下次删项目时训练记录会再次被连带删除。需要保留训练记录时不要 downgrade。
    op.drop_column("training_runs", "project_name")
    op.drop_constraint(FK_NAME, "training_runs", type_="foreignkey")
    op.create_foreign_key(
        FK_NAME,
        "training_runs",
        "projects",
        ["project_id"],
        ["id"],
        ondelete="CASCADE",
    )