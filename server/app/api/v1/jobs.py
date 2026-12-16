"""作业路由（图片子集）。"""

from __future__ import annotations

from fastapi import APIRouter, Query
from sqlalchemy import or_, select
from sqlalchemy.orm import selectinload

from app.api.deps import CurrentUser, DbSession
from app.api.list_query import ListQueryParam, job_spec, paginate
from app.models import Job, Project, Task
from app.schemas.common import Page
from app.schemas.engine import JobOut, JobUpdate
from app.services.access import require_job, require_users_exist

router = APIRouter(prefix="/jobs", tags=["jobs"])


async def _attach_chunk_sizes(db: DbSession, jobs: list[Job]) -> None:
    if jobs:
        sizes = dict((await db.execute(select(Task.id, Task.data_chunk_size)
            .where(Task.id.in_({job.task_id for job in jobs})))).all())
        for job in jobs:
            job.data_chunk_size = sizes[job.task_id]


@router.get("", response_model=Page[JobOut])
async def list_jobs(
    db: DbSession,
    user: CurrentUser,
    params: ListQueryParam,
    task_id: int | None = None,
    job_type: str | None = Query(None, alias="type"),
) -> Page[JobOut]:
    stmt = select(Job).options(selectinload(Job.assignee), selectinload(Job.reviewer))
    if task_id is not None:
        stmt = stmt.where(Job.task_id == task_id)
    # cvat-core 会用 type=ground_truth 探测 GT 作业；不支持该过滤会把它当成普通作业返回，
    # 进而触发质量报告等 AIHUB 尚未实现的链路。
    if job_type is not None:
        stmt = stmt.where(Job.type == job_type)
    if user.role != "superuser":
        # 作业没有负责人时（历史数据 / 上传时未回填），退到任务与项目层级判定，
        # 否则普通用户连自己任务的作业都看不到。
        stmt = stmt.join(Task, Task.id == Job.task_id).outerjoin(
            Project, Project.id == Task.project_id
        ).where(
            or_(
                Job.assignee_id == user.id,
                Job.reviewer_id == user.id,
                Task.owner_id == user.id,
                Task.assignee_id == user.id,
                Project.owner_id == user.id,
                Project.assignee_id == user.id,
            )
        )
    total, jobs = await paginate(db, stmt, params, job_spec())
    await _attach_chunk_sizes(db, jobs)
    return Page(count=total, results=jobs)


async def _get_visible_job(job_id: int, db: DbSession, user: CurrentUser) -> Job:
    job = await db.scalar(
        select(Job)
        .options(selectinload(Job.assignee), selectinload(Job.reviewer))
        .where(Job.id == job_id)
    )
    visible = await require_job(job, user, db)
    await _attach_chunk_sizes(db, [visible])
    return visible


@router.get("/{job_id}", response_model=JobOut)
async def get_job(job_id: int, db: DbSession, user: CurrentUser) -> Job:
    return await _get_visible_job(job_id, db, user)


@router.patch("/{job_id}", response_model=JobOut)
async def update_job(job_id: int, payload: JobUpdate, db: DbSession, user: CurrentUser) -> Job:
    job = await _get_visible_job(job_id, db, user)
    changes = payload.model_dump(exclude_unset=True)
    await require_users_exist(db, changes.get("assignee_id"), changes.get("reviewer_id"))
    for field, value in changes.items():
        setattr(job, field, value)
    await db.commit()
    # 会话是 expire_on_commit=False（app/db/base.py），commit 后 identity map 里的
    # 旧关系对象不会自动失效，`_get_visible_job` 的 selectinload 也覆盖不了已加载的关系，
    # 于是响应里的 assignee / reviewer 还是旧值，前端 reinit 后选择框变空。
    await db.refresh(job, ["assignee", "reviewer"])
    return await _get_visible_job(job_id, db, user)
