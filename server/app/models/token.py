"""个人访问令牌（对齐 CVAT ``cvat/apps/access_tokens/models.py::AccessToken``）。

差异说明：
- 上游继承 ``rest_framework_api_key`` 的 ``AbstractAPIKey``（含 ``id`` 字符串主键、
  ``prefix`` / ``hashed_key`` / ``created`` / ``revoked`` 等列），本项目只保留需要的列，
  主键用自增 BIGINT（上游也显式改写成 ``AutoField``）。
- 上游撤销是软删除（``revoked = True``），本项目直接删行：没有审计需求时，
  留着一条永远不可用的行只会让「列表为什么少一条」变得难解释。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin

# 关系注解在运行时需要能解析到 User（SQLAlchemy 会 eval Mapped[...]）
from app.models.user import User


class AccessToken(Base, TimestampMixin):
    """一条 PAT。明文不落库，只存 ``hashed_key`` 与展示用 ``prefix``。"""

    __tablename__ = "access_tokens"
    __table_args__ = (Index("idx_access_tokens_owner", "owner_id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    # 展示用前缀（aihub_pat_ + 前 8 位），不是秘密
    prefix: Mapped[str] = mapped_column(String(32), nullable=False)
    # sha256 十六进制，唯一：同一明文不可能重复出现
    hashed_key: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    # 默认只读（上游 read_only 默认 True）
    read_only: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    # 为空表示永不过期
    expiry_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    owner_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )

    owner: Mapped[User] = relationship("User", lazy="selectin")
