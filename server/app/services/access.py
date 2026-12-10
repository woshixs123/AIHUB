"""资源可见性判定（项目 / 任务 / 作业）。

CVAT 的权限模型是「作业负责人可见」，AIHUB 简化成两种角色，但作业创建时
并不会自动带上负责人，导致普通用户的作业对自己不可见。这里统一成一条链：

    superuser  → 全部可见
    作业       → 负责人 / 审核人 / 所属任务的负责人、被分配人 / 所属项目的负责人、被分配人
    任务       → 负责人 / 被分配人 / 所属项目的负责人、被分配人

判定拆成 "is_*" 谓词 + "require_*" 断言两层：调用方往往已经用
selectinload 取好了对象（避免序列化时触发懒加载报 MissingGreenlet），
所以不在 helper 里重复查询。
"""

from __future__ import annotations

from fastapi import status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.i18n import api_error
from app.models import Job, Project, Task, User


async def require_users_exist(db: AsyncSession, *user_ids: int | None) -> None:
    """校验「指派 / 审核」目标用户存在。

    上游 `JobWriteSerializer.validate` / `ProjectWriteSerializer` 都是先取 user 再写，
    不存在的 id 报 400；本项目直接把外键写进库，撞 `*_assignee_id_fkey` 变成 500。
    传 null（取消指派）不校验。
    """
    ids = {user_id for user_id in user_ids if user_id is not None}
    if not ids:
        return
    found = set(await db.scalars(select(User.id).where(User.id.in_(ids))))
    if len(found) != len(ids):
        raise api_error(status.HTTP_400_BAD_REQUEST, "engine.assignee_not_found")


async def is_task_visible(task: Task, user: User, db: AsyncSession) -> bool:
    if user.role == "superuser":
        return True
    if user.id in (task.owner_id, task.assignee_id):
        return True
    if task.project_id is not None:
        project = await db.get(Project, task.project_id)
        if project is not None and user.id in (project.owner_id, project.assignee_id):
            return True
    return False


async def is_job_visible(job: Job, user: User, db: AsyncSession) -> bool:
    if user.role == "superuser":
        return True
    if user.id in (job.assignee_id, job.reviewer_id):
        return True
    task = await db.get(Task, job.task_id)
    return task is not None and await is_task_visible(task, user, db)


async def require_job(job: Job | None, user: User, db: AsyncSession) -> Job:
    """作业不可见时统一按 404 处理（不暴露资源是否存在）。"""
    if job is None or not await is_job_visible(job, user, db):
        raise api_error(status.HTTP_404_NOT_FOUND, "job.not_found")
    return job


async def get_visible_task(task_id: int, db: AsyncSession, user: User) -> Task:
    task = await db.get(Task, task_id)
    if task is None or not await is_task_visible(task, user, db):
        raise api_error(status.HTTP_404_NOT_FOUND, "task.not_found")
    return task


async def is_project_visible(project: Project, user: User) -> bool:
    if user.role == "superuser":
        return True
    return user.id in (project.owner_id, project.assignee_id)


async def get_visible_project(project_id: int, db: AsyncSession, user: User) -> Project:
    project = await db.get(Project, project_id)
    if project is None or not await is_project_visible(project, user):
        raise api_error(status.HTTP_404_NOT_FOUND, "project.not_found")
    return project
