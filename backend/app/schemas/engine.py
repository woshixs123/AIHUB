"""engine（项目/任务/作业/标签）schema。"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


# ---------- 项目 ----------
class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=256)
    bug_tracker: str = ""
    status: str = "annotation"


class ProjectUpdate(BaseModel):
    name: str | None = None
    bug_tracker: str | None = None
    status: str | None = None
    assignee_id: int | None = None  # 传 null 表示取消分配（用 model_fields_set 区分）


class ProjectOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    owner_id: int | None
    assignee_id: int | None
    bug_tracker: str
    status: str
    created_at: datetime
    updated_at: datetime


# ---------- 任务 ----------
class TaskCreate(BaseModel):
    project_id: int | None = None
    name: str = Field(min_length=1, max_length=256)
    subset: str = ""
    segment_size: int = 0
    overlap: int | None = None
    image_quality: int = 50
    sorting_method: str = "lexicographical"


class TaskUpdate(BaseModel):
    name: str | None = None
    status: str | None = None
    subset: str | None = None
    assignee_id: int | None = None


class TaskOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int | None
    name: str
    owner_id: int | None
    assignee_id: int | None
    status: str
    subset: str
    segment_size: int
    image_quality: int
    size: int
    start_frame: int
    stop_frame: int
    sorting_method: str
    created_at: datetime
    updated_at: datetime


# ---------- 作业 ----------
class JobUpdate(BaseModel):
    assignee_id: int | None = None
    reviewer_id: int | None = None
    stage: str | None = None
    state: str | None = None


class JobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    task_id: int
    assignee_id: int | None
    reviewer_id: int | None
    stage: str
    state: str
    type: str
    start_frame: int
    stop_frame: int
    created_at: datetime
    updated_at: datetime


# ---------- 标签 ----------
class AttributeSpecIn(BaseModel):
    name: str
    input_type: str
    mutable: bool = True
    default_value: str = ""
    values: str = ""


class LabelCreate(BaseModel):
    project_id: int | None = None
    task_id: int | None = None
    name: str = Field(min_length=1, max_length=64)
    color: str = ""
    type: str = "any"
    parent_id: int | None = None
    attributes: list[AttributeSpecIn] = []


class LabelOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int | None
    task_id: int | None
    name: str
    color: str
    type: str
    parent_id: int | None
