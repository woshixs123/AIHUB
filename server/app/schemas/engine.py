"""engine（项目/任务/作业/标签）schema，输出对齐 CVAT SerializedX（snake_case + 嵌套 user）。"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    computed_field,
    field_validator,
    model_validator,
)

from app.core.constants import CHUNK_SIZE, CHUNK_TYPE
from app.schemas.user import UserOut


# ---------- 标签（写入 schema 放前面：项目/任务写入会引用 LabelWrite） ----------
class AttributeSpecIn(BaseModel):
    """标签属性写入（对齐 CVAT `AttributeSerializer`）。

    新增/更新共用一个结构：``id`` 存在表示更新已有属性（无 ``id`` 为新增），
    ``deleted=true`` 表示删除已有属性（必须带 ``id``）。``values`` 兼容前端的
    ``string[]`` 与历史字符串：落库统一用换行分隔（见 ``services/labels.py``）。

    ``extra='forbid'``：仅本项目自带前端与接口测试调用，字段拼错应当立刻报错，
    而不是静默丢弃导致属性没保存成功。
    """

    model_config = ConfigDict(extra="forbid")

    id: int | None = None
    name: str | None = None
    input_type: str | None = None
    mutable: bool | None = None
    default_value: str | None = None
    values: list[str] | str = ""
    deleted: bool = False


class LabelWrite(BaseModel):
    """项目/任务写入时携带的标签条目（对齐 CVAT `LabelSerializer`）。"""

    model_config = ConfigDict(extra="forbid")

    id: int | None = None
    name: str | None = None
    color: str | None = None
    type: str | None = None
    parent_id: int | None = None
    deleted: bool = False
    attributes: list[AttributeSpecIn] = Field(default_factory=list)
    sublabels: list[LabelWrite] = Field(default_factory=list)
    svg: str | None = None
    flip_idx: list[int] | None = None


class LabelCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: int | None = None
    task_id: int | None = None
    name: str = Field(min_length=1, max_length=64)
    color: str = ""
    type: str = "any"
    parent_id: int | None = None
    attributes: list[AttributeSpecIn] = Field(default_factory=list)
    sublabels: list[LabelWrite] = Field(default_factory=list)
    svg: str | None = None
    flip_idx: list[int] | None = None


# ---------- 项目 ----------
class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=256)
    bug_tracker: str = ""
    status: str = "annotation"
    labels: list[LabelWrite] = Field(default_factory=list)


class ProjectUpdate(BaseModel):
    name: str | None = None
    bug_tracker: str | None = None
    status: str | None = None
    assignee_id: int | None = None  # 传 null 表示取消分配（用 model_fields_set 区分）
    labels: list[LabelWrite] = Field(default_factory=list)


class ProjectOut(BaseModel):
    """对齐 upstream `ProjectReadSerializer`（含 `to_representation` 现算的两字段）。

    `task_subsets` / `dimension` 不是项目表上的列：上游
    `cvat/apps/engine/serializers.py::ProjectReadSerializer.to_representation`
    在序列化时从项目下的 task 现算。这里保留同语义的默认值，由
    `api/v1/projects.py::_attach_extras` 批量填真值（避免 N+1）。
    """

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    owner: UserOut | None = None
    assignee: UserOut | None = None
    bug_tracker: str
    status: str
    created_date: datetime = Field(validation_alias="created_at")
    updated_date: datetime = Field(validation_alias="updated_at")
    # {task.subset for task in project.tasks if task.subset}
    task_subsets: list[str] = Field(default_factory=list)
    # next((task.dimension for task in project.tasks if task.dimension), None)
    dimension: str | None = None
    # 标注指南 id（CVAT 契约：无指南为 null）。由 projects.py::_attach_extras 填充。
    guide_id: int | None = None


# ---------- 任务 ----------
class TaskCreate(BaseModel):
    project_id: int | None = None
    name: str = Field(min_length=1, max_length=256)
    subset: str = ""
    segment_size: int = Field(default=0, ge=0, le=2147483647)
    overlap: int | None = Field(default=None, ge=0, le=2147483647)
    image_quality: int = Field(default=70, ge=0, le=100)
    sorting_method: Literal["lexicographical", "natural", "predefined", "random"] = "lexicographical"
    bug_tracker: str = Field(default="", max_length=2000, pattern=r"^(?:https?://[^/\s]+\S*)?$")
    labels: list[LabelWrite] = Field(default_factory=list)


class TaskUpdate(BaseModel):
    name: str | None = None
    status: str | None = None
    subset: str | None = None
    assignee_id: int | None = None
    labels: list[LabelWrite] = Field(default_factory=list)


class TaskOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int | None = None
    name: str
    owner: UserOut | None = None
    assignee: UserOut | None = None
    status: str
    subset: str
    segment_size: int
    bug_tracker: str = ""
    overlap: int | None = None
    sorting_method: str = "lexicographical"
    frame_filter: str = ""
    use_cache: bool = True
    image_quality: int
    size: int
    start_frame: int
    stop_frame: int
    dimension: str = "2d"
    mode: str = "annotation"
    # 前端等地使用：缺失会让 FrameDecoder 拿到 undefined 的 chunk 大小，
    # 进而在切片 chunkFrameNumbers 时算出空数组，图片永远解不出来
    data_chunk_size: int = CHUNK_SIZE
    data_compressed_chunk_type: str = CHUNK_TYPE
    data_original_chunk_type: str = CHUNK_TYPE
    # 任务卡片的进度条 / “N 共计”文案来自这里（对齐 SerializedTask.jobs 聚合摘要）。
    # cvat-core 在 api-implementation 里用 `progress: taskItem.jobs` 取用；
    # 缺失时 numOfJobs=0，进度条百分比会算出 NaN。
    jobs: dict[str, int | str] | None = None
    # 标注指南 id（CVAT 契约：无指南为 null）。由 tasks.py 序列化前填充。
    guide_id: int | None = None
    created_date: datetime = Field(validation_alias="created_at")
    updated_date: datetime = Field(validation_alias="updated_at")


# ---------- 作业 ----------
# 取值与 models/project.py 的 ck_jobs_stage / ck_jobs_state 一致，也与 cvat-core
# enums.ts 的 JobStage / JobState 一致。上游用 DRF ChoiceField 校验（非法值 400），
# 这里用 Literal 让 Pydantic 直接挡在进库之前（422），避免撞数据库 CHECK 约束变成 500。
JobStageValue = Literal["annotation", "validation", "acceptance"]
JobStateValue = Literal["new", "in progress", "completed", "rejected"]


class JobUpdate(BaseModel):
    """对齐上游 `JobWriteSerializer`（`cvat/apps/engine/serializers.py:1346-1353`）。

    上游的写字段是 ``assignee`` / ``stage`` / ``state``（没有 ``reviewer``），
    cvat-core 的 ``Job.save()`` 也发 ``assignee``
    （``cvat-core/src/session-implementation.ts:74-94``）。本项目原先只认
    ``assignee_id``，Pydantic 默认 ``extra='ignore'`` 把 ``assignee`` 静默丢掉，
    于是 PATCH 返回 200 但指派人永远改不掉。

    这里用 ``validation_alias`` 同时收 ``assignee``（契约名）与 ``assignee_id``
    （本项目旧名，保留兼容），内部字段名仍是列名 ``assignee_id``，
    ``model_dump()`` 的结果可以直接 setattr 到 ORM 对象上。

    ``extra='forbid'``：字段名对不上的问题要立刻变成 422，而不是静默成功。
    已核对前端唯一调用点（``session-implementation.ts:75-94``）只发上述三个字段。
    """

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    assignee_id: int | None = Field(
        default=None, validation_alias=AliasChoices("assignee", "assignee_id")
    )
    reviewer_id: int | None = Field(
        default=None, validation_alias=AliasChoices("reviewer", "reviewer_id")
    )
    stage: JobStageValue | None = None
    state: JobStateValue | None = None

    @model_validator(mode="after")
    def _reject_explicit_null(self) -> JobUpdate:
        """stage/state 是 NOT NULL 列，显式传 null 也要在进库前拒掉。

        PATCH 省略字段表示「不改」，与显式传 null 是两回事：前者由
        `model_dump(exclude_unset=True)` 排除，后者必须报错，否则 setattr(None)
        会撞 NOT NULL 约束变成 500。
        """
        for field in ("stage", "state"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} 不能为 null")
        return self


class JobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    task_id: int
    project_id: int | None = None
    assignee: UserOut | None = None
    reviewer: UserOut | None = None
    stage: str
    state: str
    type: str
    start_frame: int
    stop_frame: int
    # 前端据此选择工作区：dimension 缺失会被当成 3D，渲染出空白标注页
    dimension: str = "2d"
    mode: str = "annotation"
    data_chunk_size: int = CHUNK_SIZE
    data_compressed_chunk_type: str = CHUNK_TYPE
    data_original_chunk_type: str = CHUNK_TYPE
    created_date: datetime = Field(validation_alias="created_at")
    updated_date: datetime = Field(validation_alias="updated_at")

    @computed_field
    @property
    def frame_count(self) -> int:
        return self.stop_frame - self.start_frame + 1


# ---------- 标签（输出） ----------
class AttributeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    mutable: bool
    input_type: str
    default_value: str
    values: list[str]

    @field_validator("values", mode="before")
    @classmethod
    def split_values(cls, v: object) -> list[str]:
        # 与 CVAT AttributeSerializer / backup 导入使用的换行分隔保持一致
        if isinstance(v, str):
            return [x for x in v.split("\n") if x]
        return list(v) if v else []


class LabelOut(BaseModel):
    sublabels: list[LabelOut] = Field(default_factory=list)
    svg: str | None = None
    flip_idx: list[int] | None = None
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int | None = None
    task_id: int | None = None
    name: str
    color: str
    type: str
    parent_id: int | None = None
    attributes: list[AttributeOut] = []
