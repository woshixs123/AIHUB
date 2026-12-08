"""图片媒体（对齐 CVAT Image，本地内容寻址去重：同一图片只存一份）。"""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class Asset(Base, TimestampMixin):
    """任务内一张图片的元数据。

    物理存储采用内容寻址：{data_root}/images/{sha256[:2]}/{sha256}.{ext}，
    因此不同任务引用的相同图片指向同一物理文件（"图片只有一份"）。
    """

    __tablename__ = "assets"
    __table_args__ = (
        UniqueConstraint("task_id", "frame", name="uq_assets_task_frame"),
        Index("idx_assets_task", "task_id"),
        Index("idx_assets_sha256", "sha256"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    task_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False
    )
    frame: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(String(1024), nullable=False)  # 原始文件名（YOLO txt 命名）
    rel_path: Mapped[str] = mapped_column(
        String(1024), nullable=False, default="", server_default=""
    )  # 相对 data_root 的存储路径
    sha256: Mapped[str] = mapped_column(
        String(64), nullable=False, default="", server_default=""
    )  # 内容哈希（去重依据）
    size: Mapped[int | None] = mapped_column(BigInteger)
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    mime: Mapped[str | None] = mapped_column(String(64))
