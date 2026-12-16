"""图片数据端点（对齐 CVAT）：上传 + chunk + meta。"""

from __future__ import annotations

import asyncio
import io
import zipfile
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Query, Request, status
from fastapi.responses import Response
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from starlette.datastructures import UploadFile as StarletteUploadFile

from app.api.deps import CurrentUser, DbSession
from app.core.i18n import api_error, api_error_from, translate
from app.models import Asset, Job, Task
from app.models import Request as LongTask
from app.services import chunks, share, storage, task_media
from app.services.access import get_visible_task, require_job

router = APIRouter(tags=["data"])


async def _get_visible_task(task_id: int, db: DbSession, user: CurrentUser) -> Task:
    # 与标注/作业接口共用同一套判定，避免"任务能看、图片不能拉"这类不一致
    return await get_visible_task(task_id, db, user)


async def _get_job(job_id: int, db: DbSession, user: CurrentUser) -> Job:
    # 图片是原始数据，必须和标注接口用同一套可见性判定，
    # 否则任何登录用户只要猜到 id 就能把别人的数据集整块拉走。
    return await require_job(await db.get(Job, job_id), user, db)


async def _job_assets(job: Job, db: DbSession) -> list[Asset]:
    result = await db.scalars(
        select(Asset)
        .where(Asset.task_id == job.task_id)
        .where(Asset.frame >= job.start_frame, Asset.frame <= job.stop_frame)
        .order_by(Asset.frame)
    )
    return list(result)


async def _store_uploaded(task: Task, files: list, db: DbSession) -> int:
    """把一批上传文件落盘并登记为 assets，返回新增帧数。

    帧号按「当前 task.size 往后顺延」分配。CVAT 前端是按批串行发送的
    （`Upload-Multiple` 每批一次 POST，await 完再发下一批），因此到达顺序
    与帧顺序一致。
    """
    start_frame = task.size or 0
    created = 0

    for idx, file in enumerate(files):
        name = file.filename or f"image_{start_frame + idx}.jpg"
        rows = await asyncio.to_thread(_ingest_local, name, file.file, start_frame + created)
        for row in rows:
            db.add(Asset(task_id=task.id, **row))
        created += len(rows)
    task.size = start_frame + created
    task.stop_frame = task.size - 1
    return created


def _ingest_local(name, stream, start_frame: int) -> list[dict]:
    if not name.lower().endswith(".zip"):
        return _images(start_frame, [(name, stream.read())])
    try:
        with zipfile.ZipFile(stream) as archive:
            return _images(start_frame, share.archive_images(archive))
    except (zipfile.BadZipFile, RuntimeError, share.ShareError) as exc:
        raise api_error(400, "data.image_unrecognized", name=name) from exc


def _images(start_frame: int, images) -> list[dict]:
    rows = []
    for idx, (name, data) in enumerate(images):
        try:
            with Image.open(io.BytesIO(data)) as img:
                width, height = img.size
                if img.getexif().get(274) in (5, 6, 7, 8):
                    width, height = height, width
                ext = (img.format or "jpg").lower()
                img.load()
        except Exception as exc:
            raise api_error(400, "data.image_unrecognized", name=name) from exc
        rel_path, sha256 = storage.save_image(data, ext)
        rows.append(
            dict(
                frame=start_frame + idx,
                name=name,
                rel_path=rel_path,
                sha256=sha256,
                size=len(data),
                width=width,
                height=height,
                mime=f"image/{ext}",
            )
        )
    return rows


def _ingest_share_files(start_frame: int, server_files: list[str]) -> list[dict]:
    return _images(start_frame, share.iter_images(server_files))


async def _store_share_files(task: Task, server_files: list[str], db: DbSession) -> int:
    """把共享目录 / zip 里的图片登记为任务数据（等价 CVAT 的 server_files + copy_data）。"""
    start_frame = task.size or 0
    try:
        rows = await asyncio.to_thread(_ingest_share_files, start_frame, server_files)
    except (zipfile.BadZipFile, RuntimeError) as exc:
        raise api_error(400, "data.invalid_options", field="ZIP") from exc
    except share.ShareError as exc:
        raise api_error_from(status.HTTP_400_BAD_REQUEST, exc) from exc

    for row in rows:
        db.add(Asset(task_id=task.id, **row))

    created = len(rows)
    task.size = start_frame + created
    task.stop_frame = start_frame + created - 1
    return created


@router.post("/tasks/{task_id}/data", status_code=status.HTTP_202_ACCEPTED)
async def upload_images(
    task_id: int,
    request: Request,
    db: DbSession,
    user: CurrentUser,
) -> dict:
    """任务数据上传：兼容 CVAT 的 Upload-Start / Upload-Multiple / Upload-Finish 三段式。

    cvat-core 的 `tasks.create()` 时序：
      1. POST /tasks                        → 建任务（size=0）
      2. POST /tasks/{id}/data  (Upload-Start)    → 仅占位，body 为空
      3. POST /tasks/{id}/data  (Upload-Multiple) → multipart，字段名 client_files[i]
      4. POST /tasks/{id}/data  (Upload-Finish)   → JSON taskDataSpec，无文件
    第 4 步的返回必须带 rq_id，前端会拿它轮询 /api/requests/{id} 判断就绪。
    """
    task = await _get_visible_task(task_id, db, user)
    if user.role != "superuser" and task.owner_id != user.id and task.assignee_id != user.id:
        raise api_error(status.HTTP_403_FORBIDDEN, "data.upload_forbidden")

    if request.headers.get("Upload-Start") and not request.headers.get("Upload-Finish"):
        return {"status": "ok", "created": 0, "size": task.size or 0}

    is_finish = bool(request.headers.get("Upload-Finish")) or not request.headers.get(
        "Upload-Multiple"
    )
    await db.refresh(task, with_for_update=True)
    existing = await db.scalar(select(Job.id).where(Job.task_id == task.id))
    if existing is not None:
        previous = await db.scalar(
            select(LongTask).where(
                LongTask.target_type == "task",
                LongTask.target_id == task.id,
                LongTask.action == "create",
                LongTask.subresource == "dataset",
                LongTask.status == "finished",
            )
        )
        if is_finish and previous:
            return {
                "rq_id": str(previous.id),
                "created": 0,
                "size": task.size,
                "start_frame": task.start_frame,
                "stop_frame": task.stop_frame,
            }
        raise api_error(409, "data.invalid_options", field="Upload-Finish")

    form = await request.form()
    files = [v for _, v in form.multi_items() if isinstance(v, StarletteUploadFile)]
    payload = {k: v for k, v in form.multi_items() if isinstance(v, str)}
    if "json" in request.headers.get("content-type", "").lower():
        try:
            payload = await request.json()
            if not isinstance(payload, dict):
                raise ValueError
        except ValueError as exc:
            raise api_error(400, "data.invalid_options", field="JSON") from exc
    elif form:
        for key in ("server_files", "remote_files"):
            payload[key] = [v for k, v in form.multi_items() if k == key or k.startswith(key + "[")]
    if payload.get("remote_files") or payload.get("cloud_storage_id"):
        raise api_error(400, "data.remote_unsupported")

    created = await _store_uploaded(task, files, db) if files else 0
    if is_finish:
        server_files = payload.get("server_files") or []
        if isinstance(server_files, str):
            server_files = [server_files]
        if not isinstance(server_files, list) or not all(isinstance(f, str) for f in server_files):
            raise api_error(400, "data.invalid_options", field="server_files")
        if server_files:
            created += await _store_share_files(task, server_files, db)
        await task_media.finalize(task, payload, db)
        now = datetime.now(UTC)
        rq = LongTask(
            owner_id=user.id,
            action="create",
            target_type="task",
            target_id=task.id,
            subresource="dataset",
            status="finished",
            progress=1,
            message=translate("data.ready"),
            started_at=now,
            ended_at=now,
        )
        db.add(rq)
        await db.commit()
        await db.refresh(rq)
        return {
            "rq_id": str(rq.id),
            "created": created,
            "size": task.size or 0,
            "start_frame": task.start_frame,
            "stop_frame": task.stop_frame,
        }

    await db.commit()
    return {
        "created": created,
        "size": task.size or 0,
        "start_frame": task.start_frame,
        "stop_frame": task.stop_frame,
    }


@router.get("/jobs/{job_id}/data")
async def get_chunk(
    job_id: int,
    db: DbSession,
    _: CurrentUser,
    type: str = Query("chunk"),
    index: int = Query(0),
    quality: str = Query("compressed"),
) -> Response:
    """返回第 index 个 chunk（zip 打包的图片），供前端 FrameDecoder 解压。"""
    job = await _get_job(job_id, db, _)
    if type != "chunk":
        raise api_error(400, "data.chunk_only")
    if quality not in {"compressed", "original"} or index < 0:
        raise api_error(400, "data.invalid_options", field="quality / index")
    task = await db.get(Task, job.task_id)
    first = job.start_frame + index * task.data_chunk_size
    last = min(first + task.data_chunk_size - 1, job.stop_frame)
    if first > last:
        raise api_error(404, "data.chunk_not_found")
    assets = list(
        await db.scalars(
            select(Asset)
            .where(Asset.task_id == job.task_id, Asset.frame.between(first, last))
            .order_by(Asset.frame)
        )
    )
    if len(assets) != last - first + 1:
        raise api_error(404, "data.chunk_not_found")
    try:
        content = await chunks.get(task, job, assets, quality)
    except OSError as exc:
        raise api_error(404, "data.chunk_not_found") from exc
    return Response(
        content=content,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="chunk_{index}.zip"'},
    )


FrameIndex = Annotated[int, Field(ge=0)]


class JobMetaUpdate(BaseModel):
    """``PATCH /api/jobs/{id}/data/meta`` 的请求体（对齐上游 JobDataMetaWriteSerializer）。

    上游只声明 ``deleted_frames``（必填），``cloud_storage_id`` 会被 DRF 忽略；
    前端 saveMeta 固定同时发送这两个字段，因此这里保留并忽略后者。
    """

    model_config = ConfigDict(extra="ignore")

    deleted_frames: list[FrameIndex]
    cloud_storage_id: int | None = None


class TaskMetaUpdate(BaseModel):
    """``PATCH /api/tasks/{id}/data/meta`` 的请求体（对齐上游 DataMetaWriteSerializer）。

    ``deleted_frames`` 可省略（省略即不改）；本项目不支持云存储，传入非 null 的
    ``cloud_storage_id`` 会明确拒绝，而不是假装保存成功。
    """

    model_config = ConfigDict(extra="ignore")

    deleted_frames: list[FrameIndex] | None = None
    cloud_storage_id: int | None = None


def _validate_task_deleted_frames(frames: list[int], size: int) -> list[int]:
    """对齐 DataMetaWriteSerializer.validate_deleted_frames：不可重复、不可越界。"""
    if len(set(frames)) != len(frames):
        raise api_error(status.HTTP_400_BAD_REQUEST, "data.deleted_frames_duplicate")
    unknown = sorted({frame for frame in frames if frame >= size})
    if unknown:
        raise api_error(
            status.HTTP_400_BAD_REQUEST,
            "data.deleted_frames_unknown",
            frames=", ".join(str(frame) for frame in unknown),
        )
    return sorted(frames)


def _frames_meta(
    assets: list[Asset],
    *,
    task: Task,
    start_frame: int,
    stop_frame: int,
    deleted_frames: list[int] | None = None,
) -> dict:
    """构造 SerializedFramesMetaData；job 与 task 两个 meta 端点共用。"""
    frames = [
        {
            "width": a.width or 0,
            "height": a.height or 0,
            "name": a.name,
            "related_files": 0,
        }
        for a in assets
    ]
    return {
        "chunk_size": task.data_chunk_size,
        "chapters": [],
        "deleted_frames": sorted(deleted_frames or []),
        "included_frames": None,
        "frame_filter": task.frame_filter or None,
        "chunks_updated_date": task.chunks_updated_date.isoformat(),
        "frames": frames,
        "image_quality": task.image_quality,
        "size": len(frames),
        "start_frame": start_frame,
        "stop_frame": stop_frame,
        "storage": "local",
        "cloud_storage_id": None,
    }


def _deleted_in_job(frames: list[int] | None, job: Job) -> list[int]:
    """作业 meta 只回传落在本作业区间内的删除帧（对齐上游 JobViewSet.metadata）。"""
    return sorted(frame for frame in (frames or []) if job.start_frame <= frame <= job.stop_frame)


@router.get("/jobs/{job_id}/data/meta")
async def get_meta(job_id: int, db: DbSession, _: CurrentUser) -> dict:
    """返回作业帧元数据（对齐 SerializedFramesMetaData）。"""
    job = await _get_job(job_id, db, _)
    task = await db.get(Task, job.task_id)
    assets = await _job_assets(job, db)
    return _frames_meta(
        assets,
        task=task,
        start_frame=task_media.data_frame(task, job.start_frame),
        stop_frame=task_media.data_frame(task, job.stop_frame),
        deleted_frames=_deleted_in_job(task.deleted_frames if task else [], job),
    )


@router.patch("/jobs/{job_id}/data/meta")
async def patch_meta(job_id: int, payload: JobMetaUpdate, db: DbSession, user: CurrentUser) -> dict:
    """保存作业的删除帧状态（对齐上游 JobViewSet.metadata 的 PATCH 分支）。

    删除帧落在任务级 ``deleted_frames``（与上游共用 ``Data.deleted_frames`` 一致）：
    作业区间内按提交值整体替换，区间外的既有删除状态保持不变。
    """
    job = await _get_job(job_id, db, user)
    task = await db.get(Task, job.task_id)
    if task is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "task.not_found")

    await db.refresh(task, with_for_update=True)
    frames = payload.deleted_frames
    if len(set(frames)) != len(frames):
        raise api_error(status.HTTP_400_BAD_REQUEST, "data.deleted_frames_duplicate")
    unknown = sorted(
        frame for frame in set(frames) if not job.start_frame <= frame <= job.stop_frame
    )
    if unknown:
        raise api_error(
            status.HTTP_400_BAD_REQUEST,
            "data.deleted_frames_not_in_job",
            frames=", ".join(str(frame) for frame in unknown),
        )

    outside = [
        frame
        for frame in (task.deleted_frames or [])
        if frame < job.start_frame or frame > job.stop_frame
    ]
    task.deleted_frames = sorted(set(frames) | set(outside))
    await db.commit()

    assets = await _job_assets(job, db)
    return _frames_meta(
        assets,
        task=task,
        start_frame=task_media.data_frame(task, job.start_frame),
        stop_frame=task_media.data_frame(task, job.stop_frame),
        deleted_frames=_deleted_in_job(task.deleted_frames, job),
    )


@router.get("/tasks/{task_id}/data/meta")
async def get_task_meta(task_id: int, db: DbSession, user: CurrentUser) -> dict:
    """任务级帧元数据；任务详情页据此渲染数据源/帧数（缺失会让页面崩）。"""
    task = await _get_visible_task(task_id, db, user)
    assets = list(
        await db.scalars(select(Asset).where(Asset.task_id == task.id).order_by(Asset.frame))
    )
    return _frames_meta(
        assets,
        task=task,
        start_frame=task.start_frame or 0,
        stop_frame=task.stop_frame if task.stop_frame is not None else max(len(assets) - 1, 0),
        deleted_frames=task.deleted_frames,
    )


@router.patch("/tasks/{task_id}/data/meta")
async def patch_task_meta(
    task_id: int, payload: TaskMetaUpdate, db: DbSession, user: CurrentUser
) -> dict:
    """保存任务级删除帧状态（对齐上游 DataMetaWriteSerializer）。"""
    task = await _get_visible_task(task_id, db, user)
    if payload.cloud_storage_id is not None:
        raise api_error(status.HTTP_400_BAD_REQUEST, "data.cloud_storage_unsupported")

    if payload.deleted_frames is not None:
        task.deleted_frames = _validate_task_deleted_frames(payload.deleted_frames, task.size or 0)
        await db.commit()

    assets = list(
        await db.scalars(select(Asset).where(Asset.task_id == task.id).order_by(Asset.frame))
    )
    return _frames_meta(
        assets,
        task=task,
        start_frame=task.start_frame or 0,
        stop_frame=task.stop_frame if task.stop_frame is not None else max(len(assets) - 1, 0),
        deleted_frames=task.deleted_frames,
    )
