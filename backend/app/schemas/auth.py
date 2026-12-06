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


class ChangePasswordRequest(BaseModel):
    """修改密码。

    字段名与 CVAT 的 ``PasswordChangeSerializerEx``（dj-rest-auth 的
    PasswordChangeSerializer）完全一致：前端 ``cvat.server.changePassword``
    就是按 old_password / new_password1 / new_password2 发的。
    """

    old_password: str
    new_password1: str = Field(max_length=128)
    new_password2: str = Field(max_length=128)


class ResendVerificationRequest(BaseModel):
    """重发验证邮件：未验证账号拿不到 token，因此用用户名 + 密码自证身份。"""

    username: str = Field(min_length=1, max_length=64)
    password: str = Field(max_length=128)
