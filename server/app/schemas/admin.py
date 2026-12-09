"""管理后台 schema。

字段是给后台界面直白用的（不像 UserOut 那样贴 CVAT 契约），
所以单独一套，不与前端 cvat-core 的解析逻辑耦合。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class AdminUserOut(BaseModel):
    id: int
    username: str
    email: str | None = None
    role: str
    is_active: bool
    is_email_verified: bool
    created_at: datetime
    # 名下资源数量：删除用户时用来提示「会产生无主资源」
    project_count: int = 0
    task_count: int = 0


class AdminUserCreate(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    email: str | None = Field(default=None, max_length=255)
    password: str = Field(min_length=1, max_length=128)
    role: Literal["user", "superuser"] = "user"


class AdminUserUpdate(BaseModel):
    email: str | None = None
    role: Literal["user", "superuser"] | None = None
    is_active: bool | None = None
    is_email_verified: bool | None = None


class AdminPasswordReset(BaseModel):
    password: str = Field(min_length=1, max_length=128)


class AdminBatchStatus(BaseModel):
    ids: list[int]
    is_active: bool


class AdminTestMail(BaseModel):
    to: str = Field(min_length=3, max_length=255)
    # 测试邮件用哪份语言档（不传按中文）
    locale: Literal["zh", "en"] = "zh"


class AdminSettingsIn(BaseModel):
    """配置批量更新。secret 型字段：不传/传 null 表示保持不变，空串表示清除。"""

    values: dict[str, Any]


class AdminAuditOut(BaseModel):
    id: int
    actor_username: str
    action: str
    target_type: str
    target_id: str
    summary: str
    ip: str
    created_at: datetime


class AdminMailTemplateIn(BaseModel):
    """邮件模板保存。长度上限与 system_settings.SCHEMA 里的 max 保持一致。"""

    # 保存到哪个语言档（docs/i18n-plan.md §4.9）；缺省中文
    locale: Literal["zh", "en"] = "zh"
    subject: str = Field(default="", max_length=512)
    body: str = Field(default="", max_length=20000)


class AdminMailTemplatePreviewIn(BaseModel):
    """预览：可以带上未保存的草稿，便于「边改边看」。"""

    locale: Literal["zh", "en"] = "zh"
    subject: str | None = None
    body: str | None = None
