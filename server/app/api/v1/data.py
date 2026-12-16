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
from app.core.constants import CHUNK_SIZE
from app.core.i18n import api_error, api_error_from, translate
from app.models import Asset, Job, Task
from app.models import Request as LongTask
from app.services import share, storage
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
        data = await file.read()
        if not data:
            continue
        _register_image(
            task,
            data,
            file.filename or f"image_{start_frame + idx}.jpg",
            start_frame + idx,
            db,
        )
        created += 1

    task.size = start_frame + created
    task.stop_frame = start_frame + created - 1
    return created


def _register_image(task: Task, data: bytes, name: str, frame: int, db: DbSession) -> None:
    """单张图片落盘 + 登记。上传与共享目录两条来路共用，保证行为一致。"""
    try:
        img = Image.open(io.BytesIO(data))
        width, height = img.size
        ext = (img.format or "jpg").lower()
    except Exception as exc:
        raise api_error(
            status.HTTP_400_BAD_REQUEST, "data.image_unrecognized", name=name
        ) from exc

    rel_path, sha256 = storage.save_image(data, ext)
    db.add(
        Asset(
            task_id=task.id,
            frame=frame,
            name=name,
            rel_path=rel_path,
            sha256=sha256,
            size=len(data),
            width=width,
            height=height,
            mime=f"image/{ext}",
        )
    )


def _ingest_share_files(start_frame: int, server_files: list[str]) -> list[dict]:
    """在子线程里把共享目录的图片复制进本地存储，返回待登记的 asset 行。

    只做 IO（读盘 / 解码 / 落盘），不碰数据库会话 —— 会话不能跨线程用，
    登记放在调用方的主线程里做。
    """
    rows: list[dict] = []
    for idx, (name, data) in enumerate(share.iter_images(server_files)):
        try:
            img = Image.open(io.BytesIO(data))
            width, height = img.size
            ext = (img.format or "jpg").lower()
        except Exception as exc:
            raise api_error(
                status.HTTP_400_BAD_REQUEST, "data.image_unrecognized", name=name
            ) from exc
        rel_path, sha256 = storage.save_image(data, ext)
        rows.append({
            "frame": start_frame + idx,
            "name": name,
            "rel_path": rel_path,
            "sha256": sha256,
            "size": len(data),
            "width": width,
            "height": height,
            "mime": f"image/{ext}",
        })
    return rows


async def _store_share_files(task: Task, server_files: list[str], db: DbSession) -> int:
    """把共享目录 / zip 里的图片登记为任务数据（等价 CVAT 的 server_files + copy_data）。"""
    start_frame = task.size or 0
    try:
        rows = await asyncio.to_thread(_ingest_share_files, start_frame, server_files)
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

    is_start = bool(request.headers.get("Upload-Start"))
    is_finish = bool(request.headers.get("Upload-Finish"))

    if is_start and not is_finish:
        # 会话开始：确认任务可写即可，文件在后续 Upload-Multiple 到达
        return {"status": "ok", "created": 0, "size": task.size or 0}

    form = await request.form()
    files = [
        value for _, value in form.multi_items()
        if isinstance(value, StarletteUploadFile)
    ]
    created = await _store_uploaded(task, files, db) if files else 0

    # 局域网共享目录：Upload-Finish 的 body 是 JSON（cvat-core 把 taskDataSpec
    # 原样 POST 回来），其中 server_files 是相对 SHARE_ROOT 的路径列表。
    # 也兼容 multipart 形式（server_files[0] ...），方便 cURL 手工调用。
    server_files: list[str] = []
    if is_finish:
        payload: dict = {}
        if "json" in (request.headers.get("content-type") or "").lower():
            try:
                payload = await request.json() or {}
            except ValueError:
                payload = {}
        elif form:
            payload = {
                key: value for key, value in form.multi_items()
                if key.startswith("server_files")
            }
        raw = payload.get("server_files") or []
        if isinstance(raw, str):
            raw = [raw]
        server_files = [str(item) for item in raw if str(item).strip()]

        remote = payload.get("remote_files") or []
        if isinstance(remote, list) and any(str(item).strip() for item in remote):
            # 远程 URL 要服务端反抓 + 校验，云存储要整套 cloud_provider，目前都没做。
            # 给一条明确的错误，别让用户拿到一个 0 帧的空任务。
            raise api_error(
                status.HTTP_400_BAD_REQUEST,
                "data.remote_unsupported",
            )

    if server_files and not files:
        created += await _store_share_files(task, server_files, db)

    if is_finish:
        # 收尾：补建 job（覆盖全部帧），并登记一条 finished 的 request 供前端轮询
        existing_job = await db.scalar(select(Job).where(Job.task_id == task.id))
        if existing_job is None and (task.size or 0) > 0:
            db.add(Job(
                task_id=task.id,
                start_frame=0,
                stop_frame=task.size - 1,
                assignee_id=task.owner_id,
            ))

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
    assets = await _job_assets(job, db)

    if type != "chunk":
        raise api_error(status.HTTP_400_BAD_REQUEST, "data.chunk_only")

    chunk_assets = assets[index * CHUNK_SIZE:(index + 1) * CHUNK_SIZE]
    if not chunk_assets:
        raise api_error(status.HTTP_404_NOT_FOUND, "data.chunk_not_found")

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as zf:
        for asset in chunk_assets:
            path = storage.resolve_path(asset.rel_path)
            if path.exists():
                zf.write(path, arcname=asset.name)
    buffer.seek(0)

    return Response(
        content=buffer.getvalue(),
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
    image_quality: int,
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
        "chunk_size": CHUNK_SIZE,
        "chapters": [],
        "deleted_frames": sorted(deleted_frames or []),
        "included_frames": None,
        "frame_filter": None,
        "chunks_updated_date": datetime.now(UTC).isoformat(),
        "frames": frames,
        "image_quality": image_quality,
        "size": len(frames),
        "start_frame": start_frame,
        "stop_frame": stop_frame,
        "storage": "local",
        "cloud_storage_id": None,
    }


def _deleted_in_job(frames: list[int] | None, job: Job) -> list[int]:
    """作业 meta 只回传落在本作业区间内的删除帧（对齐上游 JobViewSet.metadata）。"""
    return sorted(
        frame
        for frame in (frames or [])
        if job.start_frame <= frame <= job.stop_frame
    )


@router.get("/jobs/{job_id}/data/meta")
async def get_meta(job_id: int, db: DbSession, _: CurrentUser) -> dict:
    """返回作业帧元数据（对齐 SerializedFramesMetaData）。"""
    job = await _get_job(job_id, db, _)
    task = await db.get(Task, job.task_id)
    assets = await _job_assets(job, db)
    return _frames_meta(
        assets,
        image_quality=task.image_quality if task else 50,
        start_frame=job.start_frame,
        stop_frame=job.stop_frame,
        deleted_frames=_deleted_in_job(task.deleted_frames if task else [], job),
    )


@router.patch("/jobs/{job_id}/data/meta")
async def patch_meta(
    job_id: int, payload: JobMetaUpdate, db: DbSession, user: CurrentUser
) -> dict:
    """保存作业的删除帧状态（对齐上游 JobViewSet.metadata 的 PATCH 分支）。

    删除帧落在任务级 ``deleted_frames``（与上游共用 ``Data.deleted_frames`` 一致）：
    作业区间内按提交值整体替换，区间外的既有删除状态保持不变。
    """
    job = await _get_job(job_id, db, user)
    task = await db.get(Task, job.task_id)
    if task is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "task.not_found")

    frames = payload.deleted_frames
    if len(set(frames)) != len(frames):
        raise api_error(status.HTTP_400_BAD_REQUEST, "data.deleted_frames_duplicate")
    unknown = sorted(frame for frame in set(frames) if not job.start_frame <= frame <= job.stop_frame)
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
        image_quality=task.image_quality or 50,
        start_frame=job.start_frame,
        stop_frame=job.stop_frame,
        deleted_frames=_deleted_in_job(task.deleted_frames, job),
    )


@router.get("/tasks/{task_id}/data/meta")
async def get_task_meta(task_id: int, db: DbSession, user: CurrentUser) -> dict:
    """任务级帧元数据；任务详情页据此渲染数据源/帧数（缺失会让页面崩）。"""
    task = await _get_visible_task(task_id, db, user)
    assets = list(await db.scalars(
        select(Asset).where(Asset.task_id == task.id).order_by(Asset.frame)
    ))
    return _frames_meta(
        assets,
        image_quality=task.image_quality or 50,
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
        task.deleted_frames = _validate_task_deleted_frames(
            payload.deleted_frames, task.size or 0
        )
        await db.commit()

    assets = list(await db.scalars(
        select(Asset).where(Asset.task_id == task.id).order_by(Asset.frame)
    ))
    return _frames_meta(
        assets,
        image_quality=task.image_quality or 50,
        start_frame=task.start_frame or 0,
        stop_frame=task.stop_frame if task.stop_frame is not None else max(len(assets) - 1, 0),
        deleted_frames=task.deleted_frames,
    )
