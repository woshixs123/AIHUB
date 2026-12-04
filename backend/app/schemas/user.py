"""用户 schema（对齐 CVAT SerializedUser，snake_case）。

前端 cvat-core/src/user.ts 的 User 类按 CVAT 的字段名取值：
    is_verified = !email_verification_required
    is_staff / is_superuser / groups 决定权限提示
字段缺失会导致 isVerified=undefined，CVATApp 会卡在初始化（不渲染路由）。
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, computed_field


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    email: str | None = None
    role: str = Field(default="user", exclude=True)
    is_active: bool = True
    date_joined: datetime = Field(validation_alias="created_at")

    @computed_field
    @property
    def url(self) -> str:
        return f"/api/users/{self.id}"

    @computed_field
    @property
    def first_name(self) -> str:
        return ""

    @computed_field
    @property
    def last_name(self) -> str:
        return ""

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
        # AIHUB 不做邮箱验证，前端据此判定 isVerified=true
        return False

    @computed_field
    @property
    def has_analytics_access(self) -> bool:
        return False
