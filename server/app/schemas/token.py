"""个人访问令牌的 schema（对齐 CVAT ``AccessTokenReadSerializer`` /
``AccessTokenWriteSerializer``）。

对外字段与上游逐项对齐：``id`` / ``name`` / ``created_date`` / ``updated_date`` /
``expiry_date`` / ``last_used_date`` / ``read_only`` / ``owner`` / ``value``。
其中 ``value``（明文）**只在创建响应里出现一次**（上游 ``raw_token``）。
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.user import UserOut


class AccessTokenCreate(BaseModel):
    """上游 WriteSerializer：name 必填，expiry_date 可空，read_only 默认 True。"""

    name: str = Field(min_length=1, max_length=128)
    expiry_date: datetime | None = None
    read_only: bool = True


class AccessTokenUpdate(BaseModel):
    """PATCH 语义：三个字段都可选，未传的不动。"""

    name: str | None = Field(default=None, min_length=1, max_length=128)
    expiry_date: datetime | None = None
    read_only: bool | None = None


class AccessTokenOut(BaseModel):
    """上游 ReadSerializer 的字段形状。``value`` 只在创建时由路由填。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    created_date: datetime = Field(validation_alias="created_at")
    updated_date: datetime = Field(validation_alias="updated_at")
    expiry_date: datetime | None = None
    last_used_date: datetime | None = None
    read_only: bool
    owner: UserOut | None = None
    # 明文令牌：仅 POST 的响应里带，其余情况为 None（不会序列化出 null? 会，但字段存在）
    value: str | None = None
