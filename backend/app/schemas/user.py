"""用户 schema（对齐 CVAT SerializedUser）。"""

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
    def first_name(self) -> str:
        return ""

    @computed_field
    @property
    def last_name(self) -> str:
        return ""

    @computed_field
    @property
    def is_superuser(self) -> bool:
        return self.role == "superuser"

    @computed_field
    @property
    def groups(self) -> list[str]:
        return ["admin"] if self.role == "superuser" else ["user"]
