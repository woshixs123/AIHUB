"""标注指南（对齐 CVAT engine 的 AnnotationGuide / Asset）。

上游：``cvat/apps/engine/models.py::AnnotationGuide`` 与 ``::Asset``。
差异说明：
- 本项目的 ``assets`` 表已被「任务图片元数据」占用（见 app/models/asset.py），
  指南图片另立 ``guide_assets`` 表；对外 HTTP 路径仍是 CVAT 契约的 ``/api/assets``。
- 物理文件按 ``{guides_root}/{asset_uuid}/{safe_filename}`` 存放（上游同构），
  目录名是服务端生成的 UUID，不使用用户提供的任何路径片段。
"""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin

# 关系注解需要在运行时能解析到 User（SQLAlchemy 会 eval Mapped[...]），
# 因此这里是运行期 import，不能放 TYPE_CHECKING；app.models.user 不 import 本模块，
# 不存在循环依赖。
from app.models.user import User


class AnnotationGuide(Base, TimestampMixin):
    """一条标注指南，归属项目或任务（二者恰有其一）。"""

    __tablename__ = "guides"
    __table_args__ = (
        CheckConstraint(
            "(project_id IS NULL) <> (task_id IS NULL)", name="ck_guides_target_exclusive"
        ),
        # 上游 AnnotationGuide 对 project / task 都是一对一
        UniqueConstraint("project_id", name="uq_guides_project"),
        UniqueConstraint("task_id", name="uq_guides_task"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    project_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("projects.id", ondelete="CASCADE")
    )
    task_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("tasks.id", ondelete="CASCADE")
    )
    markdown: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")

    assets: Mapped[list[GuideAsset]] = relationship(
        back_populates="guide", cascade="all, delete-orphan", passive_deletes=True
    )


class GuideAsset(Base, TimestampMixin):
    """指南内嵌图片。主键是 UUID（前端 markdown 里写 ``/api/assets/{uuid}``）。"""

    __tablename__ = "guide_assets"
    __table_args__ = (Index("idx_guide_assets_guide", "guide_id"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    guide_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("guides.id", ondelete="CASCADE"), nullable=False
    )
    filename: Mapped[str] = mapped_column(String(1024), nullable=False)
    mime: Mapped[str] = mapped_column(String(128), nullable=False)
    size: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    owner_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))

    guide: Mapped[AnnotationGuide] = relationship(back_populates="assets")
    # 上游 Asset.owner 是到 User 的外键，序列化时直接输出 BasicUserSerializer；
    # 这里同名映射一份只读关系，供 AssetOut.owner 使用。
    owner: Mapped[User | None] = relationship("User", lazy="selectin")
