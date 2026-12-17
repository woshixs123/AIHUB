"""任务路由（图片集）。"""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict

from fastapi import APIRouter, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import selectinload

from app.api.deps import CurrentUser, DbSession
from app.api.list_query import ListQueryParam, paginate, task_spec
from app.core.i18n import api_error
from app.models import AnnotationGuide, Job, Project, Task
from app.schemas.common import Page
from app.schemas.engine import TaskCreate, TaskOut, TaskUpdate
from app.services import chunks, previews, reclaim, uploads
from app.services import guides as guide_storage
from app.services import labels as label_service
from app.services.access import require_users_exist

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/tasks", tags=["tasks"])


async def _attach_progress(tasks: list[Task], db: DbSession) -> None:
    """把作业统计挂到任务上（对齐 SerializedTask.jobs 聚合摘要）。

    cvat-core 用 `taskItem.jobs` 作为 `progress` 来源，按 count/completed/validation
    计算任务卡片进度；缺失时「N 共计」恒为 0、进度条百分比为 NaN。
    """
    if not tasks:
        return

    rows = await db.execute(
        select(Job.task_id, Job.stage, Job.state, func.count())
        .where(Job.task_id.in_([t.id for t in tasks]))
        .group_by(Job.task_id, Job.stage, Job.state)
    )
    agg: dict[int, dict[str, int]] = defaultdict(
        lambda: {"count": 0, "completed": 0, "validation": 0}
    )
    for task_id, stage, state, count in rows:
        item = agg[task_id]
        item["count"] += count
        if state == "completed":
            item["completed"] += count
        if stage == "validation":
            item["validation"] += count

    for task in tasks:
        stats = agg.get(task.id, {"count": 0, "completed": 0, "validation": 0})
        # 非 ORM 列，仅作为序列化输出附加在实例上
        task.jobs = {**stats, "url": f"/api/jobs?task_id={task.id}"}



async def _attach_guide_ids(tasks: list[Task], db: DbSession) -> None:
    """把 guide_id 挂到任务上（CVAT 契约字段，无指南为 null）。

    cvat-core 的 `Task.guideId` 直接读 `guide_id`，缺失会变成 undefined，
    前端 `=== null` 判断失效，进而请求 /api/guides/undefined。
    """
    if not tasks:
        return
    rows = await db.execute(
        select(AnnotationGuide.task_id, AnnotationGuide.id).where(
            AnnotationGuide.task_id.in_([task.id for task in tasks])
        )
    )
    mapping = {task_id: guide_id for task_id, guide_id in rows}
    for task in tasks:
        task.guide_id = mapping.get(task.id)


def _visible_tasks_stmt(user: CurrentUser):
    """task 可见 = owner/assignee=me 或 其 project 对 me 可见。"""
    stmt = (
        select(Task)
        .options(selectinload(Task.owner), selectinload(Task.assignee))
        .outerjoin(Project, Task.project_id == Project.id)
    )
    if user.role != "superuser":
        stmt = stmt.where(
            or_(
                Task.owner_id == user.id,
                Task.assignee_id == user.id,
                Project.owner_id == user.id,
                Project.assignee_id == user.id,
            )
        )
    return stmt.order_by(Task.id)


@router.get("", response_model=Page[TaskOut])
async def list_tasks(
    db: DbSession,
    user: CurrentUser,
    params: ListQueryParam,
    project_id: int | None = None,
) -> Page[TaskOut]:
    stmt = _visible_tasks_stmt(user)
    if project_id is not None:
        stmt = stmt.where(Task.project_id == project_id)
    total, tasks = await paginate(db, stmt, params, task_spec())
    await _attach_progress(tasks, db)
    await _attach_guide_ids(tasks, db)
    return Page(count=total, results=tasks)


@router.post("", response_model=TaskOut, status_code=status.HTTP_201_CREATED)
async def create_task(payload: TaskCreate, db: DbSession, user: CurrentUser) -> Task:
    if payload.project_id is not None and await db.get(Project, payload.project_id) is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "project.not_found")
    if payload.project_id is not None and payload.labels:
        # 对齐 CVAT TaskWriteSerializer.create：项目任务的标签由项目统一管理
        raise api_error(status.HTTP_400_BAD_REQUEST, "label.task_project_conflict")

    task = Task(
        project_id=payload.project_id,
        name=payload.name,
        owner_id=user.id,
        subset=payload.subset,
        bug_tracker=payload.bug_tracker,
        segment_size=payload.segment_size,
        overlap=payload.overlap,
        image_quality=payload.image_quality,
        sorting_method=payload.sorting_method,
    )
    db.add(task)
    try:
        await db.flush()  # 取得 task.id，标签与任务同事务落库
        if payload.labels:
            await label_service.create_labels(db, payload.labels, task=task)
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    return await _get_visible_task(task.id, db, user)


async def _get_visible_task(task_id: int, db: DbSession, user: CurrentUser) -> Task:
    task = await db.scalar(
        select(Task)
        .options(selectinload(Task.owner), selectinload(Task.assignee))
        .where(Task.id == task_id)
    )
    if task is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "task.not_found")
    if user.role != "superuser":
        project = await db.get(Project, task.project_id) if task.project_id else None
        visible = (
            task.owner_id == user.id
            or task.assignee_id == user.id
            or (project is not None and user.id in (project.owner_id, project.assignee_id))
        )
        if not visible:
            raise api_error(status.HTTP_404_NOT_FOUND, "task.not_found")
    await _attach_progress([task], db)
    await _attach_guide_ids([task], db)
    return task


@router.get("/{task_id}", response_model=TaskOut)
async def get_task(task_id: int, db: DbSession, user: CurrentUser) -> Task:
    return await _get_visible_task(task_id, db, user)


@router.patch("/{task_id}", response_model=TaskOut)
async def update_task(
    task_id: int, payload: TaskUpdate, db: DbSession, user: CurrentUser
) -> Task:
    task = await _get_visible_task(task_id, db, user)
    labels_payload = payload.labels if "labels" in payload.model_fields_set else None
    changes = payload.model_dump(exclude_unset=True, exclude={"labels"})
    await require_users_exist(db, changes.get("assignee_id"))
    if labels_payload and task.project_id is not None:
        # 对齐 CVAT TaskWriteSerializer.update_labels：项目内任务的标签由项目维护，忽略
        logger.warning(
            "ignored labels in PATCH /tasks/%s: task belongs to project %s",
            task.id,
            task.project_id,
        )
        labels_payload = None
    try:
        for field, value in changes.items():
            setattr(task, field, value)
        if labels_payload:
            await label_service.update_labels(db, labels_payload, task=task)
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    # expire_on_commit=False：commit 后 identity map 里的 assignee 关系不会失效，
    # 回读的 selectinload 也覆盖不了已加载的关系 —— 响应会带旧值，前端选择框变空。
    await db.refresh(task, ["assignee"])
    return await _get_visible_task(task_id, db, user)


@router.delete("/{task_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_task(task_id: int, db: DbSession, user: CurrentUser) -> None:
    task = await _get_visible_task(task_id, db, user)
    if user.role != "superuser" and task.owner_id != user.id:
        raise api_error(status.HTTP_403_FORBIDDEN, "common.delete_owner_only")
    # datasets 方案 A：先删导出目录（安全校验后）再删行；仍被训练引用的跳过并记 warning
    await reclaim.cleanup_datasets_for_sources(db, "task", [task.id])
    # 指南与图片随任务级联删除：DB 行由 FK 处理，磁盘文件在这里清
    guide_ids = list(await db.scalars(select(AnnotationGuide.id).where(AnnotationGuide.task_id == task.id)))
    if guide_ids:
        await guide_storage.remove_guides_files(db, guide_ids)
    job_ids = list(await db.scalars(select(Job.id).where(Job.task_id == task.id)))
    await db.delete(task)
    await db.commit()
    # 缩略图随任务/作业删除：commit 之后再删文件，线程池执行，失败只记日志
    await asyncio.to_thread(uploads.remove, [task_id])
    await chunks.remove([task_id])
    await previews.remove_previews("task", [task_id])
    await previews.remove_previews("job", job_ids)
