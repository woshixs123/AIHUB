"""标签路由（project/task 级标签树 + 属性）。"""

from __future__ import annotations

from fastapi import APIRouter, status
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import selectinload

from app.api.deps import CurrentUser, DbSession
from app.core.i18n import api_error
from app.models import Job, Label, Project, Task
from app.schemas.common import Page
from app.schemas.engine import LabelCreate, LabelOut, LabelWrite
from app.services import labels as label_service
from app.services.access import get_visible_project, get_visible_task, require_job

router = APIRouter(prefix="/labels", tags=["labels"])


def _label_stmt():
    return select(Label).where(Label.parent_id.is_(None)).options(selectinload(Label.attributes))


async def _visible_label_scope(
    db: DbSession, user: CurrentUser
) -> tuple[list[int] | None, list[int] | None]:
    """普通用户可见的 (project_ids, task_ids)；superuser 返回 (None, None) 表示不过滤。

    标签没有自己的负责人，可见性完全由所属项目 / 任务决定。无参列表如果不过滤，
    任何登录用户都能枚举全站标签名与颜色。
    """
    if user.role == "superuser":
        return None, None
    project_ids = list(await db.scalars(
        select(Project.id).where(
            or_(Project.owner_id == user.id, Project.assignee_id == user.id)
        )
    ))
    task_ids = list(await db.scalars(
        select(Task.id)
        .outerjoin(Project, Project.id == Task.project_id)
        .where(
            or_(
                Task.owner_id == user.id,
                Task.assignee_id == user.id,
                Project.owner_id == user.id,
                Project.assignee_id == user.id,
            )
        )
    ))
    return project_ids, task_ids


def _task_label_condition(task: Task):
    """某任务可见的标签：任务自己的 + 所属项目的（项目级标签 task_id 为空）。"""
    condition = Label.task_id == task.id
    if task.project_id is not None:
        condition = or_(
            condition,
            and_(Label.project_id == task.project_id, Label.task_id.is_(None)),
        )
    return condition


@router.get("", response_model=Page[LabelOut])
async def list_labels(
    db: DbSession,
    user: CurrentUser,
    project_id: int | None = None,
    task_id: int | None = None,
    job_id: int | None = None,
) -> Page[LabelOut]:
    stmt = _label_stmt()

    # 作业 → 任务：cvat-core 打开作业时发的是 /labels?job_id=
    # （server-proxy.ts::getLabels 的过滤键里有它）。原先后端不认这个参数，
    # 请求会落到「无参」分支返回全部标签——标注页和自动标注的标签映射表里
    # 会混进其它项目的标签。
    #
    # 这里只要求**作业**可见，不要求任务可见：作业的标注员本来就看不到任务详情
    # （任务负责人是别人），但他必须能拿到该作业要用的标签。上游也正是这么分的
    # ——LabelViewSet 里写着「Job assignees are not supposed to work with separate
    # labels. They should only use the list operation.」（permissions.py:1363-1365）。
    if job_id is not None:
        job = await require_job(await db.get(Job, job_id), user, db)
        job_task = await db.get(Task, job.task_id)
        if job_task is None:
            raise api_error(status.HTTP_404_NOT_FOUND, "task.not_found")
        stmt = stmt.where(_task_label_condition(job_task))
    elif project_id is not None:
        await get_visible_project(project_id, db, user)
        stmt = stmt.where(Label.project_id == project_id)
    elif task_id is not None:
        # CVAT 里 task 的标签是「自己的 + 所属项目的」：项目任务通常只在项目上
        # 建标签，只查 task_id 会让标注页和自动标注的映射表都拿不到标签。
        task = await get_visible_task(task_id, db, user)
        stmt = stmt.where(_task_label_condition(task))
    else:
        project_ids, task_ids = await _visible_label_scope(db, user)
        if project_ids is not None:
            stmt = stmt.where(
                or_(
                    Label.project_id.in_(project_ids or [-1]),
                    Label.task_id.in_(task_ids or [-1]),
                )
            )

    labels = list(await db.scalars(stmt.order_by(Label.id)))
    from app.services.skeleton import hydrate
    await hydrate(db, labels)
    return Page(count=len(labels), results=labels)


@router.post("", response_model=LabelOut, status_code=status.HTTP_201_CREATED)
async def create_label(payload: LabelCreate, db: DbSession, user: CurrentUser) -> Label:
    if (payload.project_id is None) == (payload.task_id is None):
        raise api_error(status.HTTP_400_BAD_REQUEST, "label.scope_required")

    # 标签没有自己的负责人，可见性完全由所属项目 / 任务决定；不可见按 404 处理
    if payload.project_id is not None:
        project = await get_visible_project(payload.project_id, db, user)
        task = None
    else:
        assert payload.task_id is not None
        task = await get_visible_task(payload.task_id, db, user)
        project = None

    write = LabelWrite(
        id=None,
        name=payload.name,
        color=payload.color,
        type=payload.type,
        parent_id=payload.parent_id,
        attributes=payload.attributes,
        sublabels=payload.sublabels, svg=payload.svg, flip_idx=payload.flip_idx,
    )
    try:
        created = await label_service.create_labels(db, [write], project=project, task=task)
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    label_id = created[0].id
    result = await db.scalar(
        _label_stmt()
        .where(Label.id == label_id)
        .execution_options(populate_existing=True)
    )
    from app.services.skeleton import hydrate
    await hydrate(db, [result])
    return result


@router.patch("/{label_id}", response_model=LabelOut)
async def update_label(
    label_id: int, payload: LabelWrite, db: DbSession, user: CurrentUser
) -> Label:
    label = await db.scalar(_label_stmt().where(Label.id == label_id))
    if label is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "label.not_found")

    project = None
    task = None
    if label.project_id is not None:
        project = await get_visible_project(label.project_id, db, user)
    elif label.task_id is not None:
        task = await get_visible_task(label.task_id, db, user)
    else:
        raise api_error(status.HTTP_404_NOT_FOUND, "label.not_found")

    if payload.deleted:
        # 对齐 CVAT LabelSerializer.validate：独立端点不能用 deleted=true，走 DELETE
        raise api_error(status.HTTP_400_BAD_REQUEST, "label.delete_use_delete_endpoint")

    write = payload.model_copy(update={"id": label_id, "deleted": False})
    try:
        await label_service.update_labels(db, [write], project=project, task=task)
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    result = await db.scalar(
        _label_stmt()
        .where(Label.id == label_id)
        .execution_options(populate_existing=True)
    )
    from app.services.skeleton import hydrate
    await hydrate(db, [result])
    return result


@router.delete("/{label_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_label(label_id: int, db: DbSession, user: CurrentUser) -> None:
    label = await db.scalar(_label_stmt().where(Label.id == label_id))
    if label is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "label.not_found")

    project = None
    task = None
    if label.project_id is not None:
        project = await get_visible_project(label.project_id, db, user)
    elif label.task_id is not None:
        task = await get_visible_task(label.task_id, db, user)
    else:
        raise api_error(status.HTTP_404_NOT_FOUND, "label.not_found")

    try:
        await label_service.delete_label(db, label, project=project, task=task)
        await db.commit()
    except Exception:
        await db.rollback()
        raise
