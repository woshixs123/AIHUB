"""作业路由（图片子集）。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import or_, select
from sqlalchemy.orm import selectinload

from app.api.deps import CurrentUser, DbSession
from app.models import Job
from app.schemas.common import Page
from app.schemas.engine import JobOut, JobUpdate

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.get("", response_model=Page[JobOut])
async def list_jobs(
    db: DbSession,
    user: CurrentUser,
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
        stmt = stmt.where(
            or_(Job.assignee_id == user.id, Job.reviewer_id == user.id)
        )
    jobs = list(await db.scalars(stmt.order_by(Job.id)))
    return Page(count=len(jobs), results=jobs)


async def _get_visible_job(job_id: int, db: DbSession, user: CurrentUser) -> Job:
    job = await db.scalar(
        select(Job)
        .options(selectinload(Job.assignee), selectinload(Job.reviewer))
        .where(Job.id == job_id)
    )
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "作业不存在")
    if user.role != "superuser" and user.id not in (job.assignee_id, job.reviewer_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "作业不存在")
    return job


@router.get("/{job_id}", response_model=JobOut)
async def get_job(job_id: int, db: DbSession, user: CurrentUser) -> Job:
    return await _get_visible_job(job_id, db, user)


@router.patch("/{job_id}", response_model=JobOut)
async def update_job(job_id: int, payload: JobUpdate, db: DbSession, user: CurrentUser) -> Job:
    job = await _get_visible_job(job_id, db, user)
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(job, field, value)
    await db.commit()
    return await _get_visible_job(job_id, db, user)
