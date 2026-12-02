"""标注路由（对齐 CVAT：/jobs/{job_id}/annotations，快照读写简化版）。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select

from app.api.deps import CurrentUser, DbSession
from app.models import AnnotationSnapshot, Job

router = APIRouter(tags=["annotations"])


async def _get_visible_job(job_id: int, db: DbSession, user: CurrentUser) -> Job:
    job = await db.get(Job, job_id)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "作业不存在")
    if user.role != "superuser" and user.id not in (job.assignee_id, job.reviewer_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "作业不存在")
    return job


@router.get("/jobs/{job_id}/annotations")
async def get_annotations(job_id: int, db: DbSession, user: CurrentUser) -> dict[str, Any]:
    await _get_visible_job(job_id, db, user)
    snapshot = await db.scalar(
        select(AnnotationSnapshot).where(AnnotationSnapshot.job_id == job_id)
    )
    if snapshot is None:
        return {"version": 0, "payload": {}}
    return {"version": snapshot.version, "payload": snapshot.payload}


@router.put("/jobs/{job_id}/annotations")
async def save_annotations(
    job_id: int, payload: dict[str, Any], db: DbSession, user: CurrentUser
) -> dict[str, Any]:
    await _get_visible_job(job_id, db, user)
    snapshot = await db.scalar(
        select(AnnotationSnapshot).where(AnnotationSnapshot.job_id == job_id)
    )
    if snapshot is None:
        snapshot = AnnotationSnapshot(job_id=job_id, version=1, payload=payload)
        db.add(snapshot)
    else:
        snapshot.version += 1
        snapshot.payload = payload
    await db.commit()
    return {"version": snapshot.version, "payload": snapshot.payload}
