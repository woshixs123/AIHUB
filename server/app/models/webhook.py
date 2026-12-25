"""事件回调与长任务（对齐 CVAT Webhook / Request）。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class Webhook(Base, TimestampMixin):
    __tablename__ = "webhooks"
    __table_args__ = (
        CheckConstraint(
            "target_type IN ('project', 'task', 'job')", name="ck_webhooks_target_type"
        ),
        Index("idx_webhooks_target", "target_type", "target_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    target_type: Mapped[str] = mapped_column(String(16), nullable=False)
    target_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    url: Mapped[str] = mapped_column(String(2048), nullable=False)
    secret: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    events: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")


class Request(Base, TimestampMixin):
    """长任务（导入 / 导出 / 自动标注 / 训练请求），前端按 id 轮询进度。"""

    __tablename__ = "requests"
    __table_args__ = (
        CheckConstraint(
            "action IN ('autoannotate', 'create', 'import', 'export', 'train')",
            name="ck_requests_action",
        ),
        CheckConstraint(
            "target_type IN ('project', 'task', 'job')", name="ck_requests_target_type"
        ),
        CheckConstraint(
            "subresource IN ('annotations', 'dataset', 'backup', 'weights')",
            name="ck_requests_subresource",
        ),
        CheckConstraint(
            "status IN ('queued', 'started', 'finished', 'failed', 'canceled')", name="ck_requests_status"
        ),
        Index("idx_requests_owner", "owner_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    owner_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL")
    )
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    target_type: Mapped[str] = mapped_column(String(16), nullable=False)
    target_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    subresource: Mapped[str | None] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="queued", server_default="queued"
    )
    progress: Mapped[float] = mapped_column(Float, nullable=False, default=0, server_default="0")
    message: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    # 导出/训练产物的绝对路径（下载链接 /api/requests/{id}/download 直接读它）
    download_name: Mapped[str | None] = mapped_column(String(256))
    output_path: Mapped[str] = mapped_column(
        String(1024), nullable=False, default="", server_default=""
    )
    cancel_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
