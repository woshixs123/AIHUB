"""项目 / 任务标签写入服务（对齐 CVAT ``LabelSerializer`` 的 create/update 语义）。

上游位置：
- ``cvat/apps/engine/serializers.py::LabelSerializer.create_labels``（968-1040）
- ``cvat/apps/engine/serializers.py::LabelSerializer.update_labels`` /
  ``update_label``（1019-1220）
- ``cvat/apps/engine/serializers.py::AttributeSerializer``（554-585）
- ``cvat/apps/engine/serializers.py::ProjectWriteSerializer`` /
  ``TaskWriteSerializer`` 对 ``labels`` 的调用（3437-3450、3762-3835）

本模块只做事务内的增删改（flush，不 commit），由路由在项目/任务写入的
同一个事务里提交；任何校验失败都抛 ``HTTPException``，由路由回滚整个事务，
因此不会留下「标签建了一半」或「项目改了字段但标签失败」的半成品。
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime

from fastapi import status
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.i18n import api_error
from app.models import AttributeSpec, Job, Label, Project, Task
from app.schemas.engine import AttributeSpecIn, LabelWrite
from app.services.label_colors import get_label_color

LABEL_TYPES = frozenset(
    {"any", "rectangle", "polygon", "polyline", "points", "ellipse", "mask", "tag", "skeleton"}
)
ATTRIBUTE_INPUT_TYPES = frozenset({"checkbox", "radio", "number", "text", "select"})
_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_MAX_NAME = 64


def normalize_attribute_values(value: list[str] | str | None) -> str:
    """把前端 ``string[]`` / 历史字符串统一成落库格式（换行分隔）。

    CVAT ``AttributeSerializer.values = DelimitedStringListField`` 用
    ``"\\n".join`` 落库、``value.split("\\n")`` 输出（serializers.py:554-560），
    我们的 ``AttributeOut`` 与备份导入也统一使用同一格式。
    """
    if value is None:
        return ""
    if isinstance(value, str):
        text = value.replace("\r\n", "\n").replace("\r", "\n")
        parts = text.split("\n")
    else:
        parts = [str(item) for item in value]
    return "\n".join(part for part in parts if part != "")


def _split_attribute_values(values: str) -> list[str]:
    return [part for part in values.split("\n") if part]


def _provided(model, field_name: str) -> bool:
    return field_name in model.model_fields_set


def _clean_name(raw: str | None, *, error_key: str) -> str:
    if raw is None:
        raise api_error(status.HTTP_400_BAD_REQUEST, error_key)
    name = raw.strip()
    if not name:
        raise api_error(status.HTTP_400_BAD_REQUEST, error_key)
    if len(name) > _MAX_NAME:
        raise api_error(status.HTTP_400_BAD_REQUEST, "label.name_too_long", max=_MAX_NAME)
    return name


def _validate_label_type(value: str) -> str:
    if value not in LABEL_TYPES:
        raise api_error(status.HTTP_400_BAD_REQUEST, "label.type_invalid", type=value)
    return value


def _validate_color(value: str | None) -> str | None:
    if value is None or value == "":
        return None
    if not _COLOR_RE.fullmatch(value):
        raise api_error(status.HTTP_400_BAD_REQUEST, "label.color_invalid", color=value)
    return value


def _validate_attribute_default(input_type: str, default_value: str, values: str) -> None:
    """对齐 CVAT ``LabelSerializer._validate_attribute_value``（非空默认值时校验）。"""
    if input_type == "number":
        try:
            low, high, step = map(float, values.split("\n"))
            if not (all(map(math.isfinite, (low, high, step))) and low < high and 0 < step <= high - low):
                raise ValueError
        except ValueError as exc:
            raise api_error(400, "label.attribute_default_invalid", default_value=values) from exc
    if input_type == "text" or default_value == "":
        return
    if input_type == "checkbox":
        valid = default_value.lower() in {"true", "false"}
    elif input_type == "number":
        attr_values = _split_attribute_values(values)
        try:
            valid = float(attr_values[0]) <= float(default_value) <= float(attr_values[1])
        except (IndexError, ValueError):
            valid = False
    else:
        valid = default_value in _split_attribute_values(values)
    if not valid:
        raise api_error(
            status.HTTP_400_BAD_REQUEST,
            "label.attribute_default_invalid",
            default_value=default_value,
        )


@dataclass
class _AttrPlan:
    action: str  # delete / update / create
    existing: AttributeSpec | None
    name: str = ""
    input_type: str = ""
    mutable: bool = True
    default_value: str = ""
    values: str = ""


@dataclass
class _LabelPlan:
    action: str  # delete / update / create
    existing: Label | None
    name: str = ""
    type: str = ""
    color: str = ""
    parent_id: int | None = None
    attributes: list[_AttrPlan] = field(default_factory=list)


def _plan_attributes(
    existing_label: Label | None, items: Sequence[AttributeSpecIn]
) -> list[_AttrPlan]:
    existing_attrs: dict[int, AttributeSpec] = (
        {attr.id: attr for attr in existing_label.attributes} if existing_label is not None else {}
    )
    is_create_label = existing_label is None

    seen_ids: set[int] = set()
    for item in items:
        if item.id is not None:
            if item.id in seen_ids:
                raise api_error(status.HTTP_400_BAD_REQUEST, "label.attribute_duplicate_id")
            seen_ids.add(item.id)

    plans: list[_AttrPlan] = []
    deleted_ids: set[int] = set()
    updated_ids: set[int] = set()

    for item in items:
        if item.deleted:
            if is_create_label:
                raise api_error(
                    status.HTTP_400_BAD_REQUEST, "label.attribute_deleted_on_create"
                )
            if item.id is None:
                raise api_error(
                    status.HTTP_400_BAD_REQUEST, "label.attribute_deleted_id_required"
                )
            if item.id not in existing_attrs:
                raise api_error(status.HTTP_404_NOT_FOUND, "label.attribute_not_found")
            deleted_ids.add(item.id)
            plans.append(_AttrPlan(action="delete", existing=existing_attrs[item.id]))

    for item in items:
        if item.deleted:
            continue
        if item.id is not None:
            if is_create_label or item.id not in existing_attrs:
                raise api_error(status.HTTP_404_NOT_FOUND, "label.attribute_not_found")
            db_attr = existing_attrs[item.id]
            updated_ids.add(item.id)

            if _provided(item, "name"):
                name = _clean_name(item.name, error_key="label.attribute_name_required")
            else:
                name = db_attr.name

            if _provided(item, "input_type"):
                if item.input_type is None or item.input_type not in ATTRIBUTE_INPUT_TYPES:
                    raise api_error(
                        status.HTTP_400_BAD_REQUEST,
                        "label.attribute_type_invalid",
                        type=str(item.input_type),
                    )
                if item.input_type != db_attr.input_type:
                    raise api_error(
                        status.HTTP_400_BAD_REQUEST,
                        "label.attribute_immutable",
                        field="input_type",
                    )

            if _provided(item, "mutable"):
                if item.mutable is None:
                    raise api_error(
                        status.HTTP_400_BAD_REQUEST, "label.attribute_mutable_invalid"
                    )
                if item.mutable != db_attr.mutable:
                    raise api_error(
                        status.HTTP_400_BAD_REQUEST,
                        "label.attribute_immutable",
                        field="mutable",
                    )

            values = db_attr.values
            if _provided(item, "values"):
                values = normalize_attribute_values(item.values)
                if values != db_attr.values:
                    if db_attr.input_type in ("radio", "select"):
                        old_values = _split_attribute_values(db_attr.values)
                        new_values = _split_attribute_values(values)
                        if not set(old_values).issubset(new_values):
                            raise api_error(
                                status.HTTP_400_BAD_REQUEST,
                                "label.attribute_values_restricted",
                            )
                    elif db_attr.input_type == "number":
                        raise api_error(
                            status.HTTP_400_BAD_REQUEST,
                            "label.attribute_values_restricted",
                        )

            default_value = db_attr.default_value
            if _provided(item, "default_value"):
                default_value = "" if item.default_value is None else item.default_value
                if default_value != db_attr.default_value:
                    _validate_attribute_default(db_attr.input_type, default_value, values)

            plans.append(
                _AttrPlan(
                    action="update",
                    existing=db_attr,
                    name=name,
                    input_type=db_attr.input_type,
                    mutable=db_attr.mutable,
                    default_value=default_value,
                    values=values,
                )
            )
        else:
            name = _clean_name(item.name, error_key="label.attribute_name_required")
            if item.input_type is None or item.input_type not in ATTRIBUTE_INPUT_TYPES:
                raise api_error(
                    status.HTTP_400_BAD_REQUEST,
                    "label.attribute_type_invalid",
                    type=str(item.input_type),
                )
            mutable = True if item.mutable is None else item.mutable
            values = normalize_attribute_values(item.values)
            default_value = "" if item.default_value is None else item.default_value
            _validate_attribute_default(item.input_type, default_value, values)
            plans.append(
                _AttrPlan(
                    action="create",
                    existing=None,
                    name=name,
                    input_type=item.input_type,
                    mutable=mutable,
                    default_value=default_value,
                    values=values,
                )
            )

    # 属性名称最终必须唯一（已删除 / 被改名腾出的名字可复用）
    final_names: list[str] = []
    if not is_create_label:
        for attr in existing_attrs.values():
            if attr.id in deleted_ids or attr.id in updated_ids:
                continue
            final_names.append(attr.name)
    for plan in plans:
        if plan.action in ("update", "create"):
            final_names.append(plan.name)
    seen_names: set[str] = set()
    for name in final_names:
        if name in seen_names:
            raise api_error(
                status.HTTP_400_BAD_REQUEST, "label.attribute_name_duplicate", name=name
            )
        seen_names.add(name)

    # 对齐 CVAT check_attribute_names_available：不能改成同标签上另一个现存属性
    # 正在占用的名字（即使它同一请求里也要改名，属于 swap，顺序执行会撞唯一约束）。
    if not is_create_label:
        occupied = {
            attr.name: attr.id
            for attr in existing_attrs.values()
            if attr.id not in deleted_ids
        }
        for plan in plans:
            if plan.action != "update" or plan.existing is None:
                continue
            old_name = existing_attrs[plan.existing.id].name
            holder_id = occupied.get(plan.name)
            if plan.name != old_name and holder_id is not None and holder_id != plan.existing.id:
                raise api_error(
                    status.HTTP_400_BAD_REQUEST,
                    "label.attribute_name_duplicate",
                    name=plan.name,
                )

    return plans


async def _load_scope_labels(
    db: AsyncSession, *, project: Project | None, task: Task | None
) -> list[Label]:
    stmt = select(Label).where(Label.parent_id.is_(None)).options(selectinload(Label.attributes))
    if project is not None:
        stmt = stmt.where(Label.project_id == project.id, Label.task_id.is_(None))
    else:
        assert task is not None
        stmt = stmt.where(Label.task_id == task.id, Label.project_id.is_(None))
    return list(await db.scalars(stmt.order_by(Label.id)))


async def _lock_parent(db: AsyncSession, *, project: Project | None, task: Task | None) -> None:
    """锁住父对象行，串行化同一项目/任务的并发标签写入。"""
    if project is not None:
        await db.execute(select(Project.id).where(Project.id == project.id).with_for_update())
    elif task is not None:
        await db.execute(select(Task.id).where(Task.id == task.id).with_for_update())


def _resolve_color(name: str, provided: str | None, other_colors: list[str]) -> str:
    explicit = _validate_color(provided)
    if explicit is not None:
        return explicit
    return get_label_color(name, other_colors)


def _plan_changes(
    items: Sequence[LabelWrite],
    existing: list[Label],
) -> list[_LabelPlan]:
    existing_by_id = {label.id: label for label in existing}

    seen_label_ids: set[int] = set()
    for item in items:
        if item.id is not None:
            if item.id in seen_label_ids:
                raise api_error(
                    status.HTTP_400_BAD_REQUEST, "label.duplicate_id", id=item.id
                )
            seen_label_ids.add(item.id)

    plans: list[_LabelPlan] = []
    deleted_ids: set[int] = set()

    # 1) 删除：先校验并按 payload 顺序登记；真正执行会在更新/新增之前 flushed
    for item in items:
        if not item.deleted:
            continue
        if item.id is None:
            raise api_error(status.HTTP_400_BAD_REQUEST, "label.deleted_id_required")
        target = existing_by_id.get(item.id)
        if target is None:
            raise api_error(status.HTTP_404_NOT_FOUND, "label.not_found")
        deleted_ids.add(item.id)
        plans.append(_LabelPlan(action="delete", existing=target))

    active_existing = [label for label in existing if label.id not in deleted_ids]
    active_current_names = {label.name: label.id for label in active_existing}
    colors_by_label_id: dict[int, str] = {
        label.id: label.color for label in active_existing if label.color
    }
    final_names_seen: set[str] = set()
    synthetic_id = -1

    # 2) 更新
    for item in items:
        if item.deleted or item.id is None:
            continue
        target = existing_by_id.get(item.id)
        if target is None:
            raise api_error(status.HTTP_404_NOT_FOUND, "label.not_found")

        if _provided(item, "name"):
            name = _clean_name(item.name, error_key="label.name_required")
        else:
            name = target.name

        if name != target.name:
            holder = active_current_names.get(name)
            if holder is not None and holder != target.id:
                raise api_error(
                    status.HTTP_400_BAD_REQUEST, "label.name_duplicate", name=name
                )
        if name in final_names_seen:
            raise api_error(status.HTTP_400_BAD_REQUEST, "label.name_duplicate", name=name)
        final_names_seen.add(name)

        label_type = target.type
        if _provided(item, "type") and item.type is not None:
            label_type = _validate_label_type(item.type)
        elif _provided(item, "type") and item.type is None:
            raise api_error(status.HTTP_400_BAD_REQUEST, "label.type_invalid", type="null")

        parent_id = target.parent_id
        if _provided(item, "parent_id") and item.parent_id != target.parent_id:
            if item.parent_id is not None and item.parent_id not in existing_by_id:
                raise api_error(status.HTTP_404_NOT_FOUND, "label.not_found")
            parent_id = item.parent_id

        other_colors = [
            color
            for label_id, color in colors_by_label_id.items()
            if label_id != target.id
        ]
        color = _resolve_color(name, item.color, other_colors)
        colors_by_label_id[target.id] = color

        attr_plans = _plan_attributes(target, item.attributes)
        plans.append(
            _LabelPlan(
                action="update",
                existing=target,
                name=name,
                type=label_type,
                color=color,
                parent_id=parent_id,
                attributes=attr_plans,
            )
        )

    # 3) 新增
    for item in items:
        if item.deleted or item.id is not None:
            continue
        name = _clean_name(item.name, error_key="label.name_required")
        if name in active_current_names:
            raise api_error(status.HTTP_400_BAD_REQUEST, "label.name_duplicate", name=name)
        if name in final_names_seen:
            raise api_error(status.HTTP_400_BAD_REQUEST, "label.name_duplicate", name=name)
        final_names_seen.add(name)

        label_type = _validate_label_type(item.type) if item.type is not None else "any"
        parent_id = item.parent_id
        if parent_id is not None and parent_id not in existing_by_id:
            raise api_error(status.HTTP_404_NOT_FOUND, "label.not_found")

        other_colors = list(colors_by_label_id.values())
        color = _resolve_color(name, item.color, other_colors)
        colors_by_label_id[synthetic_id] = color
        synthetic_id -= 1

        attr_plans = _plan_attributes(None, item.attributes)
        plans.append(
            _LabelPlan(
                action="create",
                existing=None,
                name=name,
                type=label_type,
                color=color,
                parent_id=parent_id,
                attributes=attr_plans,
            )
        )

    return plans


async def _touch_parent(
    db: AsyncSession,
    *,
    project: Project | None,
    task: Task | None,
    now: datetime,
) -> None:
    """对齐 CVAT ``update_child_objects_on_labels_update``（serializers.py:3554、3839）。

    标签变化后父对象 ``updated_at`` 刷新，并把更早的子任务 / 作业同步到同一时间。
    """
    if project is not None:
        project.updated_at = now
        await db.flush()
        task_ids = select(Task.id).where(Task.project_id == project.id)
        await db.execute(
            update(Task)
            .where(Task.project_id == project.id, Task.updated_at < now)
            .values(updated_at=now)
            .execution_options(synchronize_session="fetch")
        )
        await db.execute(
            update(Job)
            .where(Job.task_id.in_(task_ids), Job.updated_at < now)
            .values(updated_at=now)
            .execution_options(synchronize_session="fetch")
        )
    elif task is not None:
        task.updated_at = now
        await db.flush()
        await db.execute(
            update(Job)
            .where(Job.task_id == task.id, Job.updated_at < now)
            .values(updated_at=now)
            .execution_options(synchronize_session="fetch")
        )


async def _apply_changes(
    db: AsyncSession,
    items: Sequence[LabelWrite],
    *,
    project: Project | None,
    task: Task | None,
) -> list[Label]:
    if not items:
        return []
    if (project is None) == (task is None):
        raise api_error(status.HTTP_400_BAD_REQUEST, "label.scope_required")

    await _lock_parent(db, project=project, task=task)
    existing = await _load_scope_labels(db, project=project, task=task)
    plans = _plan_changes(items, existing)
    from app.services.skeleton import define, require
    require(not any(item.parent_id is not None for item in items))
    for change in plans:
        if change.action=="update":
            require((change.type=="skeleton") == (change.existing.type=="skeleton"))

    created_labels: list[Label] = []

    # 先删除：flush 释放被删除标签占用的名称，后续「删旧名并新增同名」才不撞唯一索引
    deleted = [plan for plan in plans if plan.action == "delete"]
    for plan in deleted:
        assert plan.existing is not None
        await db.delete(plan.existing)
    if deleted:
        await db.flush()

    # 更新
    for plan in plans:
        if plan.action != "update":
            continue
        assert plan.existing is not None
        label = plan.existing
        label.name = plan.name
        label.type = plan.type
        label.color = plan.color
        label.parent_id = plan.parent_id

        deleted_attrs = [
            attr_plan
            for attr_plan in plan.attributes
            if attr_plan.action == "delete"
        ]
        for attr_plan in deleted_attrs:
            assert attr_plan.existing is not None
            await db.delete(attr_plan.existing)
        if deleted_attrs:
            await db.flush()

        for attr_plan in plan.attributes:
            if attr_plan.action == "update":
                assert attr_plan.existing is not None
                db_attr = attr_plan.existing
                db_attr.name = attr_plan.name
                db_attr.default_value = attr_plan.default_value
                db_attr.values = attr_plan.values
            elif attr_plan.action == "create":
                db.add(
                    AttributeSpec(
                        label_id=label.id,
                        name=attr_plan.name,
                        input_type=attr_plan.input_type,
                        mutable=attr_plan.mutable,
                        default_value=attr_plan.default_value,
                        values=attr_plan.values,
                    )
                )

    # 新增
    for plan in plans:
        if plan.action != "create":
            continue
        label = Label(
            project_id=project.id if project is not None else None,
            task_id=task.id if task is not None else None,
            name=plan.name,
            color=plan.color,
            type=plan.type,
            parent_id=plan.parent_id,
        )
        db.add(label)
        await db.flush()  # 取得 label.id
        created_labels.append(label)
        for attr_plan in plan.attributes:
            if attr_plan.action != "create":
                continue
            db.add(
                AttributeSpec(
                    label_id=label.id,
                    name=attr_plan.name,
                    input_type=attr_plan.input_type,
                    mutable=attr_plan.mutable,
                    default_value=attr_plan.default_value,
                    values=attr_plan.values,
                )
            )

    await db.flush()
    new_labels=iter(created_labels)
    by_id={label.id:label for label in existing}
    for item in items:
        if item.deleted:
            continue
        current=by_id[item.id] if item.id is not None else next(new_labels)
        if current.type=="skeleton" and (item.id is None or item.sublabels):
            payload=item.model_dump(exclude_unset=True)
            if payload.get("flip_idx") is None:
                payload.pop("flip_idx",None)
            await define(db,current,payload)
            await db.refresh(current,attribute_names=['attributes'])
        elif current.type!="skeleton":
            require(not item.sublabels and not item.svg)
    await _touch_parent(db, project=project, task=task, now=datetime.now(UTC))
    return created_labels


async def create_labels(
    db: AsyncSession,
    items: Sequence[LabelWrite],
    *,
    project: Project | None = None,
    task: Task | None = None,
) -> list[Label]:
    """创建标签（也可与删除/更新混合在同一个项目/任务 PATCH 里）。"""
    return await _apply_changes(db, items, project=project, task=task)


async def update_labels(
    db: AsyncSession,
    items: Sequence[LabelWrite],
    *,
    project: Project | None = None,
    task: Task | None = None,
) -> None:
    """按项目/任务粒度增删改标签（对齐 CVAT LabelSerializer.update_labels）。"""
    await _apply_changes(db, items, project=project, task=task)


async def delete_label(
    db: AsyncSession,
    label: Label,
    *,
    project: Project | None = None,
    task: Task | None = None,
) -> None:
    """删除单个标签并刷新父对象/子对象更新时间（路由 DELETE /labels/{id}）。"""
    if (project is None) == (task is None):
        raise api_error(status.HTTP_400_BAD_REQUEST, "label.scope_required")
    await _lock_parent(db, project=project, task=task)
    await db.delete(label)
    await db.flush()
    await _touch_parent(db, project=project, task=task, now=datetime.now(UTC))
