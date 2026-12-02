"""标注路由（对齐 CVAT SerializedCollection：/jobs/{job_id}/annotations）。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import delete, select

from app.api.deps import CurrentUser, DbSession
from app.models import AnnotationSnapshot, Job, LabeledShape, LabeledTag

router = APIRouter(tags=["annotations"])


async def _get_visible_job(job_id: int, db: DbSession, user: CurrentUser) -> Job:
    job = await db.get(Job, job_id)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "作业不存在")
    if user.role != "superuser" and user.id not in (job.assignee_id, job.reviewer_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "作业不存在")
    return job


def _shape_to_json(shape: LabeledShape) -> dict[str, Any]:
    return {
        "id": shape.id,
        "label_id": shape.label_id,
        "group": shape.group_id or 0,
        "frame": shape.frame,
        "source": shape.source,
        "score": shape.score if shape.score is not None else 1.0,
        "attributes": shape.attributes or [],
        "elements": [],
        "occluded": shape.occluded,
        "outside": shape.outside,
        "points": shape.points or [],
        "rotation": shape.rotation or 0,
        "z_order": shape.z_order or 0,
        "type": shape.type,
    }


def _tag_to_json(tag: LabeledTag) -> dict[str, Any]:
    return {
        "id": tag.id,
        "label_id": tag.label_id,
        "frame": tag.frame,
        "group": tag.group_id or 0,
        "source": tag.source,
        "attributes": tag.attributes or [],
    }


@router.get("/jobs/{job_id}/annotations")
async def get_annotations(job_id: int, db: DbSession, user: CurrentUser) -> dict[str, Any]:
    await _get_visible_job(job_id, db, user)

    shapes = list(await db.scalars(select(LabeledShape).where(LabeledShape.job_id == job_id)))
    tags = list(await db.scalars(select(LabeledTag).where(LabeledTag.job_id == job_id)))
    snapshot = await db.scalar(select(AnnotationSnapshot).where(AnnotationSnapshot.job_id == job_id))

    return {
        "tags": [_tag_to_json(t) for t in tags],
        "shapes": [_shape_to_json(s) for s in shapes],
        "tracks": [],
        "version": snapshot.version if snapshot else 0,
    }


@router.put("/jobs/{job_id}/annotations")
async def save_annotations(
    job_id: int, payload: dict[str, Any], db: DbSession, user: CurrentUser
) -> dict[str, Any]:
    await _get_visible_job(job_id, db, user)

    shapes = payload.get("shapes") or []
    tags = payload.get("tags") or []

    # 清空旧标注，重写（图片版无 tracks）
    await db.execute(delete(LabeledShape).where(LabeledShape.job_id == job_id))
    await db.execute(delete(LabeledTag).where(LabeledTag.job_id == job_id))

    for s in shapes:
        db.add(
            LabeledShape(
                job_id=job_id,
                label_id=s.get("label_id"),
                type=s.get("type") or "rectangle",
                frame=s.get("frame") or 0,
                group_id=s.get("group") or 0,
                source=s.get("source") or "manual",
                points=s.get("points") or [],
                attributes=s.get("attributes") or [],
                occluded=bool(s.get("occluded")),
                outside=bool(s.get("outside")),
                z_order=s.get("z_order") or 0,
                rotation=s.get("rotation") or 0,
                score=s.get("score") if s.get("score") is not None else 1.0,
            )
        )

    for t in tags:
        db.add(
            LabeledTag(
                job_id=job_id,
                label_id=t.get("label_id"),
                frame=t.get("frame") or 0,
                group_id=t.get("group") or 0,
                source=t.get("source") or "manual",
                attributes=t.get("attributes") or [],
            )
        )

    # 版本递增
    snapshot = await db.scalar(select(AnnotationSnapshot).where(AnnotationSnapshot.job_id == job_id))
    if snapshot is None:
        snapshot = AnnotationSnapshot(job_id=job_id, version=1, payload={})
        db.add(snapshot)
    else:
        snapshot.version += 1

    await db.commit()
    return await get_annotations(job_id, db, user)
