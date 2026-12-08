"""用户账号（参考 CVAT Django User，简化：无组织，双角色）。"""

from __future__ import annotations

from sqlalchemy import BigInteger, Boolean, CheckConstraint, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class User(Base, TimestampMixin):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("role IN ('superuser', 'user')", name="ck_users_role"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    email: Mapped[str | None] = mapped_column(String(255), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(
        String(16), nullable=False, default="user", server_default="user"
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    # 邮箱验证状态。CVAT 用 allauth 的 EmailAddress.verified 表达，
    # 由 ACCOUNT_EMAIL_VERIFICATION 控制是否强制；AIHUB 用一个布尔列即可。
    # 默认 true：存量账号与管理员代建的账号不必回头验证，只有开启
    # 「强制验证」后自助注册的账号才会被置为 false。
    is_email_verified: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    # 姓名：对应 CVAT Django User 的 first_name / last_name（中文习惯「先姓后名」，
    # 前端录入顺序与显示都按「姓 + 名」拼接）。允许空串，注册时非必填。
    last_name: Mapped[str] = mapped_column(
        String(64), nullable=False, default="", server_default=""
    )
    first_name: Mapped[str] = mapped_column(
        String(64), nullable=False, default="", server_default=""
    )
