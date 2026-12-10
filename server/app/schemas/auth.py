"""认证相关 schema。"""

from __future__ import annotations

from pydantic import BaseModel, Field, model_validator


class LoginRequest(BaseModel):
    """登录凭据。

    上游用 ``ACCOUNT_LOGIN_METHODS = {"username", "email"}``（`cvat/settings/base.py`）
    配合 allauth 的登录序列化器，用户名和邮箱都能登录；前端登录框的 placeholder
    也是「邮箱或用户名」，凭据里含 ``@`` 就发 ``email``，否则发 ``username``
    （`cvat-core/src/server-proxy.ts:558`，本项目同）。这里两个字段都收，至少给一个。
    """

    username: str | None = None
    email: str | None = None
    password: str

    @model_validator(mode="after")
    def _require_one_credential(self) -> LoginRequest:
        if not (self.username and self.username.strip()) and not (self.email and self.email.strip()):
            raise ValueError("username 或 email 必须提供其中一个")
        return self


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


class RegisterOut(Token):
    """注册成功的响应。

    上游 ``RegisterViewEx`` 返回 SerializedUser，前端读
    ``registeredUser.email`` 与 ``email_verification_required``
    （`ui/src/actions/auth-actions.ts::registerAsync`）。本项目原来只回 Token，
    字段缺失时 `!undefined === true`，前端一律当成「已验证」，强制验证时会误判。
    """

    username: str
    email: str = ""
    first_name: str = ""
    last_name: str = ""
    # 反映**最终**状态：强制验证但邮件发不出去时后端会自动置为已验证（auth.py 的兜底），
    # 这里必须跟着变，否则前端会把可登录的账号引导到「等邮件」页面。
    email_verification_required: bool = False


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
