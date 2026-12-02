"""图片数据端点（对齐 CVAT）：上传 + chunk + meta。"""

from __future__ import annotations

import io
import zipfile
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, File, HTTPException, Query, UploadFile, status
from fastapi.responses import Response
from PIL import Image
from sqlalchemy import select

from app.api.deps import CurrentUser, DbSession
from app.models import Asset, Job, Task
from app.services import storage

router = APIRouter(tags=["data"])

CHUNK_SIZE = 36  # 对齐 CVAT 默认 chunk 大小


async def _get_visible_task(task_id: int, db: DbSession, user: CurrentUser) -> Task:
    task = await db.get(Task, task_id)
    if task is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "任务不存在")
    return task


async def _get_job(job_id: int, db: DbSession) -> Job:
    job = await db.get(Job, job_id)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "作业不存在")
    return job


async def _job_assets(job: Job, db: DbSession) -> list[Asset]:
    result = await db.scalars(
        select(Asset)
        .where(Asset.task_id == job.task_id)
        .where(Asset.frame >= job.start_frame, Asset.frame <= job.stop_frame)
        .order_by(Asset.frame)
    )
    return list(result)


@router.post("/tasks/{task_id}/data", status_code=status.HTTP_202_ACCEPTED)
async def upload_images(
    task_id: int,
    db: DbSession,
    user: CurrentUser,
    files: Annotated[list[UploadFile], File(...)],
) -> dict:
    """上传图片到任务：内容寻址落盘 + 创建 assets + 自动创建 job。"""
    task = await _get_visible_task(task_id, db, user)
    if user.role != "superuser" and task.owner_id != user.id and task.assignee_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "仅创建人/分配人可上传")

    start_frame = task.size or 0
    created = 0

    for idx, file in enumerate(files):
        data = await file.read()
        if not data:
            continue
        try:
            img = Image.open(io.BytesIO(data))
            width, height = img.size
            ext = (img.format or "jpg").lower()
        except Exception as exc:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, f"无法识别的图片: {file.filename}"
            ) from exc

        rel_path, sha256 = storage.save_image(data, ext)
        db.add(
            Asset(
                task_id=task.id,
                frame=start_frame + idx,
                name=file.filename or f"image_{start_frame + idx}.{ext}",
                rel_path=rel_path,
                sha256=sha256,
                size=len(data),
                width=width,
                height=height,
                mime=f"image/{ext}",
            )
        )
        created += 1

    task.size = start_frame + created
    task.stop_frame = start_frame + created - 1

    # 自动创建 job（覆盖全部图片；segment_size 切分后续支持）
    existing_job = await db.scalar(select(Job).where(Job.task_id == task.id))
    if existing_job is None and created > 0:
        db.add(Job(task_id=task.id, start_frame=0, stop_frame=task.stop_frame))

    await db.commit()
    return {"created": created, "size": task.size, "start_frame": task.start_frame, "stop_frame": task.stop_frame}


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
    job = await _get_job(job_id, db)
    assets = await _job_assets(job, db)

    if type != "chunk":
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "仅支持 type=chunk")

    chunk_assets = assets[index * CHUNK_SIZE:(index + 1) * CHUNK_SIZE]
    if not chunk_assets:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "chunk 不存在")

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


@router.get("/jobs/{job_id}/data/meta")
async def get_meta(job_id: int, db: DbSession, _: CurrentUser) -> dict:
    """返回作业帧元数据（对齐 SerializedFramesMetaData）。"""
    job = await _get_job(job_id, db)
    task = await db.get(Task, job.task_id)
    assets = await _job_assets(job, db)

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
        "deleted_frames": [],
        "included_frames": None,
        "frame_filter": None,
        "chunks_updated_date": datetime.now(UTC).isoformat(),
        "frames": frames,
        "image_quality": task.image_quality if task else 50,
        "size": len(frames),
        "start_frame": job.start_frame,
        "stop_frame": job.stop_frame,
        "storage": "local",
        "cloud_storage_id": None,
    }
