"""项目路由（ACL：superuser 全部；普通用户 owner/assignee 可见）。"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence

from fastapi import APIRouter, status
from sqlalchemy import or_, select
from sqlalchemy.orm import selectinload

from app.api.deps import CurrentUser, DbSession
from app.api.list_query import ListQueryParam, paginate, project_spec
from app.core.i18n import api_error
from app.models import AnnotationGuide, Job, Project, Task, TrainingRun
from app.schemas.common import Page
from app.schemas.engine import ProjectCreate, ProjectOut, ProjectUpdate
from app.services import chunks, previews, reclaim, uploads
from app.services import guides as guide_storage
from app.services import labels as label_service
from app.services.access import require_users_exist

router = APIRouter(prefix="/projects", tags=["projects"])


def _visible_projects_stmt(user: CurrentUser):
    stmt = select(Project).options(
        selectinload(Project.owner), selectinload(Project.assignee)
    )
    if user.role != "superuser":
        stmt = stmt.where(or_(Project.owner_id == user.id, Project.assignee_id == user.id))
    return stmt.order_by(Project.id)


async def _attach_extras(db: DbSession, projects: Sequence[Project]) -> list[ProjectOut]:
    """对齐 upstream `ProjectReadSerializer.to_representation`。

    上游在序列化时现算两个非表列字段（`cvat/apps/engine/serializers.py:3706-3715`）：

        task_subsets = {task.subset for task in instance.tasks.all() if task.subset}
        task_dimension = next((task.dimension for task in ... if task.dimension), None)

    这里用一条聚合查询批量取（避免 N+1）；`task_subsets` 用保序去重代替 set，
    语义一致但输出稳定。`dimension` 本项目 tasks 表没有该列、且只支持图片任务，
    故有任务即 ``"2d"``、无任务即 ``None`` —— 与上游 next() 的结果等价。
    """
    ids = [project.id for project in projects]
    subsets: dict[int, list[str]] = {}
    has_task: set[int] = set()
    guides: dict[int, int] = {}
    if ids:
        # 标注指南：CVAT 契约里 project/task JSON 都带 guide_id（无指南为 null）。
        # 缺这个字段会让前端拿 undefined 去请求 /api/guides/undefined。
        guide_rows = await db.execute(
            select(AnnotationGuide.project_id, AnnotationGuide.id).where(
                AnnotationGuide.project_id.in_(ids)
            )
        )
        guides = {project_id: guide_id for project_id, guide_id in guide_rows}
    if ids:
        rows = await db.execute(
            select(Task.project_id, Task.subset).where(Task.project_id.in_(ids))
        )
        for project_id, subset in rows:
            if project_id is None:  # 未归属项目的任务不在索引里
                continue
            has_task.add(project_id)
            if subset:
                bucket = subsets.setdefault(project_id, [])
                if subset not in bucket:
                    bucket.append(subset)

    out: list[ProjectOut] = []
    for project in projects:
        item = ProjectOut.model_validate(project)
        item.task_subsets = subsets.get(project.id, [])
        item.dimension = "2d" if project.id in has_task else None
        item.guide_id = guides.get(project.id)
        out.append(item)
    return out


@router.get("", response_model=Page[ProjectOut])
async def list_projects(
    db: DbSession, user: CurrentUser, params: ListQueryParam
) -> Page[ProjectOut]:
    total, projects = await paginate(db, _visible_projects_stmt(user), params, project_spec())
    return Page(count=total, results=await _attach_extras(db, projects))


@router.post("", response_model=ProjectOut, status_code=status.HTTP_201_CREATED)
async def create_project(payload: ProjectCreate, db: DbSession, user: CurrentUser) -> ProjectOut:
    project = Project(name=payload.name, bug_tracker=payload.bug_tracker, owner_id=user.id)
    db.add(project)
    try:
        await db.flush()  # 取得 project.id，标签与项目同事务落库
        if payload.labels:
            await label_service.create_labels(db, payload.labels, project=project)
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    created = await _get_visible_project(project.id, db, user)
    return (await _attach_extras(db, [created]))[0]


async def _get_visible_project(project_id: int, db: DbSession, user: CurrentUser) -> Project:
    project = await db.scalar(
        select(Project)
        .options(selectinload(Project.owner), selectinload(Project.assignee))
        .where(Project.id == project_id)
    )
    if project is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "project.not_found")
    if user.role != "superuser" and user.id not in (project.owner_id, project.assignee_id):
        raise api_error(status.HTTP_404_NOT_FOUND, "project.not_found")
    return project


@router.get("/{project_id}", response_model=ProjectOut)
async def get_project(project_id: int, db: DbSession, user: CurrentUser) -> ProjectOut:
    project = await _get_visible_project(project_id, db, user)
    return (await _attach_extras(db, [project]))[0]


@router.patch("/{project_id}", response_model=ProjectOut)
async def update_project(
    project_id: int, payload: ProjectUpdate, db: DbSession, user: CurrentUser
) -> ProjectOut:
    project = await _get_visible_project(project_id, db, user)
    if (
        "assignee_id" in payload.model_fields_set
        and user.role != "superuser"
        and project.owner_id != user.id
    ):
        raise api_error(status.HTTP_403_FORBIDDEN, "project.assign_owner_only")
    labels_payload = payload.labels if "labels" in payload.model_fields_set else None
    changes = payload.model_dump(exclude_unset=True, exclude={"labels"})
    await require_users_exist(db, changes.get("assignee_id"))
    try:
        for field, value in changes.items():
            setattr(project, field, value)
        if labels_payload:
            await label_service.update_labels(db, labels_payload, project=project)
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    # expire_on_commit=False 时 identity map 里的 assignee 关系仍是旧值，
    # 显式刷新后再序列化，否则 PATCH 响应把前端选择框清空（库里的值是对的）。
    await db.refresh(project, ["assignee"])
    updated = await _get_visible_project(project_id, db, user)
    return (await _attach_extras(db, [updated]))[0]


@router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_project(project_id: int, db: DbSession, user: CurrentUser) -> None:
    project = await _get_visible_project(project_id, db, user)
    if user.role != "superuser" and project.owner_id != user.id:
        raise api_error(status.HTTP_403_FORBIDDEN, "common.delete_owner_only")

    # 锁住这一行再检查 + 删除：
    #   1. 并发建训练时，INSERT 会对父行取 FOR KEY SHARE，与本行的 FOR UPDATE 冲突，
    #      于是插入方会等到这个事务结束——不会出现「检查时没有活跃训练，删之前插进来一条」；
    #   2. 删除提交后插入方拿到 fk_training_runs_project_id 违例，
    #      由 services/training.py::create_run 翻译成 training.project_gone。
    await db.scalar(select(Project.id).where(Project.id == project.id).with_for_update())
    active = await db.scalar(
        select(TrainingRun)
        .where(
            TrainingRun.project_id == project.id,
            TrainingRun.status.in_(("queued", "running")),
        )
        .limit(1)
    )
    if active is not None:
        # 409：请求本身没问题，是对象当前状态不允许删（训练子进程还在写 run_<id>/）
        raise api_error(
            status.HTTP_409_CONFLICT,
            "project.has_active_training",
            id=active.id,
            name=active.name,
        )

    # 项目下的指南（项目本身 + 其任务上的）随级联删除：DB 行由 FK 处理，磁盘文件在这里清
    task_ids = list(await db.scalars(select(Task.id).where(Task.project_id == project.id)))
    job_ids = (
        list(await db.scalars(select(Job.id).where(Job.task_id.in_(task_ids))))
        if task_ids
        else []
    )
    # datasets 方案 A：删项目（含其任务）时联动清导出目录再删行；仍被训练引用的跳过并记 warning
    await reclaim.cleanup_datasets_for_sources(db, "project", [project.id])
    if task_ids:
        await reclaim.cleanup_datasets_for_sources(db, "task", task_ids)
    guide_conditions = [AnnotationGuide.project_id == project.id]
    if task_ids:
        guide_conditions.append(AnnotationGuide.task_id.in_(task_ids))
    guide_ids = list(await db.scalars(select(AnnotationGuide.id).where(or_(*guide_conditions))))
    if guide_ids:
        await guide_storage.remove_guides_files(db, guide_ids)
    await db.delete(project)
    await db.commit()
    # 缩略图随对象删除：commit 之后再删文件（不在行锁/事务内），线程池执行，失败只记日志
    await previews.remove_previews("project", [project_id])
    await asyncio.to_thread(uploads.remove, task_ids)
    await chunks.remove(task_ids)
    await previews.remove_previews("task", task_ids)
    await previews.remove_previews("job", job_ids)
