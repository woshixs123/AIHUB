"""用户 schema（对齐 CVAT SerializedUser，snake_case）。

前端 cvat-core/src/user.ts 的 User 类按 CVAT 的字段名取值：
    is_verified = !email_verification_required
    is_staff / is_superuser / groups 决定权限提示
字段缺失会导致 isVerified=undefined，CVATApp 会卡在初始化（不渲染路由）。
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    email: str | None = None
    role: str = Field(default="user", exclude=True)
    is_active: bool = True
    is_email_verified: bool = True
    date_joined: datetime = Field(validation_alias="created_at")
    # 中文习惯先姓后名；DB 列沿用 CVAT 的 last_name / first_name 命名。
    last_name: str = ""
    first_name: str = ""

    @computed_field
    @property
    def url(self) -> str:
        return f"/api/users/{self.id}"

    @computed_field
    @property
    def is_staff(self) -> bool:
        return self.role == "superuser"

    @computed_field
    @property
    def is_superuser(self) -> bool:
        return self.role == "superuser"

    @computed_field
    @property
    def last_login(self) -> datetime | None:
        return None

    @computed_field
    @property
    def groups(self) -> list[str]:
        return ["admin"] if self.role == "superuser" else ["user"]

    @computed_field
    @property
    def email_verification_required(self) -> bool:
        # 前端 cvat-core 用它推导 isVerified。开启「强制邮箱验证」后，
        # 自助注册且未点验证链接的账号会是 true，CVATApp 因此停在登录分支。
        return not self.is_email_verified

    @computed_field
    @property
    def has_analytics_access(self) -> bool:
        return False


class UserUpdate(BaseModel):
    """管理员改用户：只允许动这几个字段，用户名/密码哈希不可直接写。

    密码长度不在这里声明（``min_length`` 是编译期常量，后台可配）：
    由 ``app/core/password.py::validate_password`` 在请求时按当前配置校验。
    """

    email: str | None = Field(default=None, max_length=255)
    is_active: bool | None = None
    role: Literal["user", "superuser"] | None = None
    password: str | None = Field(default=None, max_length=128)
    # 姓名：中文习惯先姓后名，列名沿用 CVAT 的 last_name / first_name
    last_name: str | None = Field(default=None, max_length=64)
    first_name: str | None = Field(default=None, max_length=64)
