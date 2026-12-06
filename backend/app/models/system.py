"""系统配置与操作审计（AIHUB 管理后台的数据底座）。

CVAT 里这些能力分散在两处：Django settings（站点名、SMTP、密码策略等，全部是
启动期常量 + 环境变量）和 Django admin（改完即生效，但界面是 Django 自带的）。
AIHUB 没有 Django，因此用两张表承担：

- ``system_settings``：运行时配置，键值结构。读取顺序「DB → 环境变量默认值」，
  后台改完立刻生效，不需要重启（本项目后端未开 --reload，重启代价高）。
- ``audit_logs``：后台写操作留痕。能改账号和密码策略的入口如果没审计，
  出问题就无法回溯；``actor_username`` 存快照，删用户后仍可读。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class SystemSetting(Base):
    """一条运行时配置。值统一存 JSON 文本，布尔/数字/字符串都由调用方解析。"""

    __tablename__ = "system_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    updated_by_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class AuditLog(Base):
    """后台操作审计。只增不改，由 app/services/audit.py 写入。"""

    __tablename__ = "audit_logs"
    __table_args__ = (Index("idx_audit_logs_created", "created_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    actor_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL")
    )
    # 快照：用户被删后 actor_id 变 NULL，仍能看出是谁操作的
    actor_username: Mapped[str] = mapped_column(
        String(64), nullable=False, default="", server_default=""
    )
    action: Mapped[str] = mapped_column(String(64), nullable=False)  # setting.update 等
    target_type: Mapped[str] = mapped_column(String(32), nullable=False, default="", server_default="")
    target_id: Mapped[str] = mapped_column(String(64), nullable=False, default="", server_default="")
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    ip: Mapped[str] = mapped_column(String(64), nullable=False, default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
