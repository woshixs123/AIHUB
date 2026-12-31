"""标注路由（对齐 CVAT SerializedCollection：/jobs/{job_id}/annotations）。

前端保存有两套语义，都要支持：

- `PUT`   —— 整份覆盖（collection.flush 为真时用，比如删改后重写）；
- `PATCH ?action=create|update|delete` —— 增量提交，前端按「请求里对象的顺序」
  去回填服务端 id（见 cvat-core 的 _updateCreatedObjects），所以 PATCH 只回
  受影响的那一小撮对象，不能整份返回。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query, status
from sqlalchemy import delete, select

from app.api.deps import CurrentUser, DbSession
from app.core.i18n import api_error
from app.models import AnnotationSnapshot, Job, Label, LabeledShape, LabeledTag
from app.services.access import require_job
from app.services.skeleton import grouped, require, set_elements

router = APIRouter(tags=["annotations"])


async def _get_visible_job(job_id: int, db: DbSession, user: CurrentUser) -> Job:
    return await require_job(await db.get(Job, job_id), user, db)


async def _lock_job(db: DbSession, job_id: int) -> None:
    """写入前锁住作业行（`SELECT ... FOR UPDATE`），对齐 CVAT 的做法。

    cvat/apps/dataset_manager/task.py 的 `patch_job_data` 是 `@transaction.atomic`
    包着 `init_from_db()`，而 `init_from_db` 用 `db_jobs.select_for_update()`
    把并发保存串行化；没有锁的时候两个请求能各自读到旧快照再分别写回，
    最后一个覆盖前一个（部分更新还会互相交错）。这里用同样的行级锁：
    先锁作业行，再动 shapes/tags，同一作业的写入天然排队。
    """
    await db.execute(select(Job.id).where(Job.id == job_id).with_for_update())


async def _check_version(db: DbSession, job_id: int, payload: dict) -> int:
    # An unversioned initial import is valid only before the very first save.
    expected = payload.get("version", 0)
    current = await db.scalar(
        select(AnnotationSnapshot.version).where(AnnotationSnapshot.job_id == job_id)
    )
    if type(expected) is not int or expected != (current or 0):
        raise api_error(409, "annotation.version_conflict")
    return expected


def _shape_to_json(shape: LabeledShape) -> dict[str, Any]:
    return {
        "id": shape.id,
        "label_id": shape.label_id,
        "group": shape.group_id or 0,
        "frame": shape.frame,
        "source": shape.source,
        "score": shape.score if shape.score is not None else 1.0,
        "attributes": shape.attributes or [],
        "elements": [_shape_to_json(x) for x in getattr(shape, "keypoints", [])],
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


def _new_shape(job_id: int, data: dict[str, Any]) -> LabeledShape:
    return LabeledShape(
        job_id=job_id,
        label_id=data.get("label_id"),
        type=data.get("type") or "rectangle",
        frame=data.get("frame") or 0,
        group_id=data.get("group") or 0,
        source=data.get("source") or "manual",
        points=data.get("points") or [],
        attributes=data.get("attributes") or [],
        occluded=bool(data.get("occluded")),
        outside=bool(data.get("outside")),
        z_order=data.get("z_order") or 0,
        rotation=data.get("rotation") or 0,
        score=data.get("score") if data.get("score") is not None else 1.0,
    )


def _new_tag(job_id: int, data: dict[str, Any]) -> LabeledTag:
    return LabeledTag(
        job_id=job_id,
        label_id=data.get("label_id"),
        frame=data.get("frame") or 0,
        group_id=data.get("group") or 0,
        source=data.get("source") or "manual",
        attributes=data.get("attributes") or [],
    )


async def _apply_shape_update(shape: LabeledShape, data: dict[str, Any]) -> None:
    """PATCH 的 update：只覆盖前端带过来的字段。"""
    if "label_id" in data:
        shape.label_id = data["label_id"]
    if "type" in data:
        shape.type = data["type"] or shape.type
    if "frame" in data:
        shape.frame = data["frame"] or 0
    if "group" in data:
        shape.group_id = data["group"] or 0
    if "source" in data:
        shape.source = data["source"] or shape.source
    if "points" in data:
        shape.points = data["points"] or []
    if "attributes" in data:
        shape.attributes = data["attributes"] or []
    if "occluded" in data:
        shape.occluded = bool(data["occluded"])
    if "outside" in data:
        shape.outside = bool(data["outside"])
    if "z_order" in data:
        shape.z_order = data["z_order"] or 0
    if "rotation" in data:
        shape.rotation = data["rotation"] or 0
    if "score" in data:
        shape.score = data["score"] if data["score"] is not None else 1.0


async def _validate_roots(db, shapes, tags):
    """A keypoint is writable only under its skeleton, even in partial patches."""
    identities={item.get("label_id") for item in [*shapes,*tags]}-{None}
    if not identities:
        return
    labels={label.id:label for label in await db.scalars(select(Label).where(Label.id.in_(identities)))}
    for item in [*shapes,*tags]:
        label=labels.get(item.get("label_id"))
        if label:
            require(label.parent_id is None)
            if "type" in item or item in tags:
                require((label.type=="skeleton")== (item.get("type")=="skeleton"))


async def _bump_version(db: DbSession, job_id: int) -> int:
    snapshot = await db.scalar(
        select(AnnotationSnapshot)
        .where(AnnotationSnapshot.job_id == job_id)
        .execution_options(populate_existing=True)
    )
    if snapshot is None:
        snapshot = AnnotationSnapshot(job_id=job_id, version=1, payload={})
        db.add(snapshot)
        return 1
    snapshot.version += 1
    return snapshot.version


@router.get("/jobs/{job_id}/annotations")
async def get_annotations(job_id: int, db: DbSession, user: CurrentUser) -> dict[str, Any]:
    await _get_visible_job(job_id, db, user)
    # Keep the three reads on one revision even at READ COMMITTED.
    await db.execute(select(Job.id).where(Job.id == job_id).with_for_update(read=True))

    shapes = list(await db.scalars(select(LabeledShape).where(LabeledShape.job_id == job_id)))
    tags = list(await db.scalars(select(LabeledTag).where(LabeledTag.job_id == job_id)))
    snapshot = await db.scalar(
        select(AnnotationSnapshot).where(AnnotationSnapshot.job_id == job_id)
    )

    return {
        "tags": [_tag_to_json(t) for t in tags],
        "shapes": [_shape_to_json(s) for s in grouped(shapes)],
        "tracks": [],
        "version": snapshot.version if snapshot else 0,
    }


@router.put("/jobs/{job_id}/annotations")
async def save_annotations(
    job_id: int, payload: dict[str, Any], db: DbSession, user: CurrentUser
) -> dict[str, Any]:
    await _get_visible_job(job_id, db, user)
    await _lock_job(db, job_id)
    await _check_version(db, job_id, payload)

    shapes = payload.get("shapes") or []
    tags = payload.get("tags") or []
    await _validate_roots(db,shapes,tags)

    # 清空旧标注，重写（图片版无 tracks）
    await db.execute(delete(LabeledShape).where(LabeledShape.job_id == job_id))
    await db.execute(delete(LabeledTag).where(LabeledTag.job_id == job_id))

    for s in shapes:
        row = _new_shape(job_id, s)
        db.add(row)
        if row.type == "skeleton" or s.get("elements"):
            await db.flush()
            await set_elements(db, row, s.get("elements"))

    for t in tags:
        db.add(_new_tag(job_id, t))

    await _bump_version(db, job_id)
    await db.flush()
    result = await get_annotations(job_id, db, user)
    await db.commit()
    return result


@router.patch("/jobs/{job_id}/annotations")
async def patch_annotations(
    job_id: int,
    payload: dict[str, Any],
    db: DbSession,
    user: CurrentUser,
    action: str = Query("create"),
) -> dict[str, Any]:
    """增量保存：create 追加、update 改字段、delete 删除。

    返回体只包含本次受影响的对象，顺序与请求一致 —— 前端靠这个顺序把服务端 id
    回填到本地对象上（数量对不上会直接抛 DataError）。
    """
    action = (action or "create").lower()
    if action == "put":
        return await save_annotations(job_id, payload, db, user)
    await _get_visible_job(job_id, db, user)
    await _lock_job(db, job_id)
    version = await _check_version(db, job_id, payload)
    shapes = payload.get("shapes") or []
    tags = payload.get("tags") or []
    await _validate_roots(db,shapes,tags)
    affected_shapes: list[dict[str, Any]] = []
    affected_tags: list[dict[str, Any]] = []

    if action == "create":
        for data in shapes:
            row = _new_shape(job_id, data)
            db.add(row)
            await db.flush()
            await set_elements(db, row, data.get("elements"))
            affected_shapes.append(_shape_to_json(row))
        for data in tags:
            row = _new_tag(job_id, data)
            db.add(row)
            await db.flush()
            affected_tags.append(_tag_to_json(row))
    elif action == "update":
        for data in shapes:
            row = await db.get(LabeledShape, data.get("id"))
            if row is None or row.job_id != job_id:
                raise api_error(status.HTTP_404_NOT_FOUND, "annotation.shape_not_found")
            require(row.parent_id is None and (row.type=="skeleton") == (data.get("type",row.type)=="skeleton"))
            if row.type=="skeleton":
                require(data.get("label_id",row.label_id)==row.label_id)
            await _apply_shape_update(row, data)
            await set_elements(db,row,data.get("elements"))
            affected_shapes.append(_shape_to_json(row))
        for data in tags:
            row = await db.get(LabeledTag, data.get("id"))
            if row is None or row.job_id != job_id:
                raise api_error(status.HTTP_404_NOT_FOUND, "annotation.label_not_found")
            row.label_id = data.get("label_id", row.label_id)
            row.attributes = data.get("attributes") or []
            affected_tags.append(_tag_to_json(row))
    elif action == "delete":
        for data in shapes:
            row = await db.get(LabeledShape, data.get("id"))
            if row is None or row.job_id != job_id:
                continue
            require(row.parent_id is None)
            affected_shapes.append(_shape_to_json(row))
            await db.delete(row)
        for data in tags:
            row = await db.get(LabeledTag, data.get("id"))
            if row is None or row.job_id != job_id:
                continue
            affected_tags.append(_tag_to_json(row))
            await db.delete(row)
    else:
        raise api_error(status.HTTP_400_BAD_REQUEST, "annotation.unsupported_action", action=action)

    if affected_shapes or affected_tags:
        version = await _bump_version(db, job_id)
    await db.commit()

    return {
        "tags": affected_tags,
        "shapes": affected_shapes,
        "tracks": [],
        "version": version,
    }
