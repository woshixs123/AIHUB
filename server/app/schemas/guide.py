"""标注指南与指南图片的 schema（对齐 CVAT AnnotationGuide / Asset 的序列化形状）。"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.user import UserOut


class GuideCreate(BaseModel):
    """上游 AnnotationGuideWriteSerializer：project_id / task_id 恰有其一。

    "恰有其一" 的判定放在路由层（``api/v1/guides.py::_resolve_target``）里做，
    与项目其它接口一致地返回 400 + 本地化文案，避免同一约束在 schema 与路由
    两处各报一种错误（422 与 400）。
    """

    project_id: int | None = None
    task_id: int | None = None
    markdown: str = Field(default="", max_length=1_000_000)


class GuideUpdate(BaseModel):
    """上游 PartialUpdate：只有 markdown 可改（项目/任务归属写入后不可变）。"""

    markdown: str = Field(default="", max_length=1_000_000)


class GuideOut(BaseModel):
    """对齐 AnnotationGuideReadSerializer：id / task_id / project_id / 时间 / markdown。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    task_id: int | None = None
    project_id: int | None = None
    created_date: datetime = Field(validation_alias="created_at")
    updated_date: datetime = Field(validation_alias="updated_at")
    markdown: str


class AssetOut(BaseModel):
    """对齐 AssetReadSerializer：uuid / filename / created_date / owner / guide_id。"""

    model_config = ConfigDict(from_attributes=True)

    uuid: str = Field(validation_alias="id")
    filename: str
    created_date: datetime = Field(validation_alias="created_at")
    owner: UserOut | None = None
    guide_id: int
