"""认证相关 schema。"""

from __future__ import annotations

from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    username: str
    password: str


class RegisterRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    # 长度由管理后台的 password_min_length 决定，见 app/core/password.py
    password: str = Field(max_length=128)
    email: str | None = None


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"


class ResendVerificationRequest(BaseModel):
    """重发验证邮件：未验证账号拿不到 token，因此用用户名 + 密码自证身份。"""

    username: str = Field(min_length=1, max_length=64)
    password: str = Field(max_length=128)
