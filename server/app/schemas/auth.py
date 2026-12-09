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
    # 姓名对应 CVAT 的 first_name / last_name；中文习惯「先姓后名」，录入顺序由前端决定
    last_name: str = Field(default="", max_length=64)
    first_name: str = Field(default="", max_length=64)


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
    """重发验证邮件：只要邮箱地址。

    对应上游「验证邮件没收到，再发一封」的场景。刻意**不收**用户名 + 密码：
    开启强制验证后，未验证账号本来就被登录拒绝，要求它先自证身份等于把用户
    锁死；既然接口免登录，就必须做到「不区分邮箱是否存在」来防账号枚举
    （见 app/api/v1/auth.py::resend_verification）。
    """

    email: str = Field(min_length=3, max_length=254)


class PasswordResetRequest(BaseModel):
    """申请重置密码。字段名照 dj-rest-auth 的 ``PasswordResetSerializer``（只有 email）。"""

    email: str = Field(min_length=1, max_length=254)


class ResetPasswordConfirmRequest(BaseModel):
    """用邮件链接设置新密码。

    字段名与上游 ``PasswordResetConfirmSerializerEx`` 完全一致：前端
    ``cvat.server.resetPassword`` 发的就是 new_password1 / new_password2 / uid / token。
    """

    new_password1: str = Field(max_length=128)
    new_password2: str = Field(max_length=128)
    uid: str
    token: str
