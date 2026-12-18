"""数据集导入 / 导出端点（YOLO）。

导出对齐 CVAT 契约：
    POST /api/{projects|tasks|jobs}/{id}/dataset/export?format=YOLO 1.1&save_images=false
    → 202 {"rq_id": "..."}，前端据此轮询 /api/requests/{rq_id}，
      完成后 requests 页给出下载链接（/api/requests/{id}/download）。

导入（仅项目级，与 CVAT 一致）：
    POST /api/projects/{id}/dataset  三段式（Upload-Start / Upload-Multiple / Upload-Finish）
    → 202 {"rq_id": "...", "task_id": ...}，压缩包解析成「新任务 + 帧 + 标签 + 框」。

注意：当前导出/导入都在请求内同步完成（局域网数据集规模下够快）。
P4 接 ARQ 后改成入队执行，端点形状不变。
"""

from __future__ import annotations

import asyncio

from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, Request, status
from starlette.datastructures import UploadFile as StarletteUploadFile

from app.api.deps import CurrentUser, DbSession
from app.core.config import settings
from app.core.i18n import api_error, api_error_from, translate
from app.models import Dataset, Job
from app.models import Request as LongTask
from app.services import yolo
from app.services.access import get_visible_project, get_visible_task, require_job

router = APIRouter(tags=["datasets"])

IMPORT_TMP = Path(settings.data_root) / "tmp" / "imports"


def _check_format(fmt: str | None) -> yolo.DatasetFormat:
    """校验并解析格式名（CVAT 传的是格式名，如 `Ultralytics YOLO Detection 1.0`）。

    认不出的名字直接 400 并列出可选项，而不是静默按检测格式导出一份
    用户以为「分割」的标签。
    """
    try:
        return yolo.resolve_format(fmt)
    except yolo.DatasetError as exc:
        raise api_error_from(status.HTTP_400_BAD_REQUEST, exc) from exc


async def _assert_visible(
    db: DbSession, user: CurrentUser, source_type: str, source_id: int
) -> None:
    if source_type == "job":
        await require_job(await db.get(Job, source_id), user, db)
    elif source_type == "task":
        await get_visible_task(source_id, db, user)
    else:
        await get_visible_project(source_id, db, user)


def _failed_request(
    db: DbSession,
    user: CurrentUser,
    source_type: str,
    source_id: int,
    message: str,
    started: datetime,
    *,
    action: str,
    subresource: str = "dataset",
) -> None:
    """失败也落一条 request，前端轮询/列表里能看到原因，而不是静默 500。"""
    now = datetime.now(UTC)
    db.add(
        LongTask(
            owner_id=user.id,
            action=action,
            target_type=source_type,
            target_id=source_id,
            subresource=subresource,
            status="failed",
            progress=0,
            message=message[:1000],
            started_at=started,
            ended_at=now,
        )
    )


async def _export(
    db: DbSession,
    user: CurrentUser,
    source_type: str,
    source_id: int,
    fmt: str | None,
    save_images: bool,
    filename: str | None,
) -> dict:
    spec = _check_format(fmt)
    await _assert_visible(db, user, source_type, source_id)

    started = datetime.now(UTC)
    try:
        result = await yolo.export_dataset(
            db,
            source_type=source_type,
            source_id=source_id,
            save_images=save_images,
            scheme=spec.scheme,
            format_name=spec.name,
            filename=filename,
        )
    except yolo.DatasetError as exc:
        _failed_request(db, user, source_type, source_id, str(exc), started, action="export")
        await db.commit()
        raise api_error_from(status.HTTP_400_BAD_REQUEST, exc) from exc

    now = datetime.now(UTC)
    dataset = Dataset(
        name=result.name,
        purpose="download",archive_path=str(result.zip_path),
        expires_at=now+timedelta(seconds=settings.export_cache_ttl),
        source_type=source_type,
        source_id=source_id,
        export_dir=str(result.export_dir),
        classes=result.classes,
        image_count=result.image_count,
        status="finished",
        message=translate(
            "dataset.preview_frames",
            frames=result.image_count,
            shapes=result.shape_count,
        ),
        split=result.split,
    )
    db.add(dataset)

    rq = LongTask(
        owner_id=user.id,
        action="export",
        target_type=source_type,
        target_id=source_id,
        subresource="dataset",
        status="finished",
        progress=1,
        message=(
            translate(
                "dataset.exported",
                frames=result.image_count,
                shapes=result.shape_count,
            )
            + (
                translate("dataset.exported_skipped", count=result.skipped_shapes)
                if result.skipped_shapes
                else ""
            )
        ),
        output_path=str(result.zip_path),
        download_name=result.name,
        started_at=started,
        ended_at=now,
    )
    db.add(rq)
    await db.flush()
    dataset.request_id=rq.id
    await db.commit()
    await db.refresh(rq)
    await db.refresh(dataset)

    return {
        "rq_id": str(rq.id),
        "dataset_id": dataset.id,
        "name": result.name,
        "images": result.image_count,
        "boxes": result.shape_count,
        "classes": result.classes,
    }


@router.post("/tasks/{task_id}/dataset/export", status_code=status.HTTP_202_ACCEPTED)
async def export_task_dataset(
    task_id: int,
    db: DbSession,
    user: CurrentUser,
    format: str | None = None,  # noqa: A002  CVAT 用的就是 format 这个参数名
    save_images: bool = False,
    filename: str | None = None,
) -> dict:
    return await _export(db, user, "task", task_id, format, save_images, filename)


@router.post("/jobs/{job_id}/dataset/export", status_code=status.HTTP_202_ACCEPTED)
async def export_job_dataset(
    job_id: int,
    db: DbSession,
    user: CurrentUser,
    format: str | None = None,  # noqa: A002
    save_images: bool = False,
    filename: str | None = None,
) -> dict:
    return await _export(db, user, "job", job_id, format, save_images, filename)


@router.post("/projects/{project_id}/dataset/export", status_code=status.HTTP_202_ACCEPTED)
async def export_project_dataset(
    project_id: int,
    db: DbSession,
    user: CurrentUser,
    format: str | None = None,  # noqa: A002
    save_images: bool = False,
    filename: str | None = None,
) -> dict:
    return await _export(db, user, "project", project_id, format, save_images, filename)


@router.post("/tasks/{task_id}/annotations", status_code=status.HTTP_202_ACCEPTED)
async def import_task_annotations(
    task_id: int,
    request: Request,
    db: DbSession,
    user: CurrentUser,
) -> dict:
    task = await get_visible_task(task_id, db, user)
    return await _import_annotations(request, db, user, task, None)


@router.post("/jobs/{job_id}/annotations", status_code=status.HTTP_202_ACCEPTED)
async def import_job_annotations(
    job_id: int,
    request: Request,
    db: DbSession,
    user: CurrentUser,
) -> dict:
    job = await require_job(await db.get(Job, job_id), user, db)
    task = await get_visible_task(job.task_id, db, user)
    return await _import_annotations(request, db, user, task, job.id)


async def _import_annotations(
    request: Request,
    db: DbSession,
    user: CurrentUser,
    task,
    job_id: int | None,
) -> dict:
    """把 YOLO txt 覆盖到已有帧（「导入标注」，不新建任务）。"""
    spec = _check_format(request.query_params.get("format"))

    filename = request.query_params.get("filename") or "annotations.zip"
    tmp_zip = _tmp_zip(user, f"annot_{task.id}_{job_id or 0}")
    data, filename, should_import = await _receive_zip(
        request, tmp_zip, filename, "dataset.no_annotation_upload"
    )
    if not should_import:
        return {"status": "ok"}

    started = datetime.now(UTC)
    try:
        result = await yolo.import_annotations_zip(
            db, task=task, job_id=job_id, filename=filename, data=data, scheme=spec.scheme
        )
    except yolo.DatasetError as exc:
        await asyncio.to_thread(tmp_zip.unlink,missing_ok=True)
        _failed_request(
            db, user, "task", task.id, str(exc), started, action="import", subresource="annotations"
        )
        await db.commit()
        raise api_error_from(status.HTTP_400_BAD_REQUEST, exc) from exc

    now = datetime.now(UTC)
    rq = LongTask(
        owner_id=user.id,
        action="import",
        target_type="task",
        target_id=task.id,
        subresource="annotations",
        status="finished",
        progress=1,
        message=(
            translate(
                "dataset.imported_annotations",
                shapes=result.shapes,
                frames=result.matched_frames,
            )
            + (
                translate("dataset.imported_unmatched", count=result.unmatched_files)
                if result.unmatched_files
                else ""
            )
        ),
        started_at=started,
        ended_at=now,
    )
    db.add(rq)
    await db.commit()
    await db.refresh(rq)

    return {
        "rq_id": str(rq.id),
        "shapes": result.shapes,
        "frames": result.matched_frames,
        "unmatched": result.unmatched_files,
    }


def _tmp_zip(user: CurrentUser, key: str) -> Path:
    """上传暂存文件；key 区分用途，避免项目导入与标注导入互相覆盖。"""
    return IMPORT_TMP / f"user{user.id}_{key}.zip"


async def _receive_zip(
    request: Request,
    tmp_zip: Path,
    default_name: str,
    missing_key: str,
) -> tuple[bytes, str, bool]:
    """按 CVAT 三段式收下压缩包，返回 (字节, 文件名, 是否需要解析)。

    分段语义（前端 server-proxy.phasedUpload 就是这么发的）：
      Upload-Start     → 清空占位，本段不解析
      Upload-Multiple  → 只把文件落到暂存，**不解析**；解析留给 Upload-Finish
      Upload-Finish    → 读暂存并解析
      无任何分段头      → 单请求直传（curl / 脚本），立即解析

    早期版本在 Upload-Multiple 段就解析，Finish 段又解析一次，导致一次导入
    生成两个任务，这里统一收敛到一处判定。
    """
    await asyncio.to_thread(IMPORT_TMP.mkdir,parents=True,exist_ok=True)
    is_start = bool(request.headers.get("Upload-Start"))
    is_finish = bool(request.headers.get("Upload-Finish"))
    is_multiple = bool(request.headers.get("Upload-Multiple"))
    filename = request.query_params.get("filename") or default_name

    if is_start and not is_finish:
        await asyncio.to_thread(tmp_zip.unlink,missing_ok=True)
        return b"", filename, False

    if is_finish and not is_start:
        if not await asyncio.to_thread(tmp_zip.exists):
            raise api_error(status.HTTP_400_BAD_REQUEST, missing_key)
        data = await asyncio.to_thread(tmp_zip.read_bytes)
        await asyncio.to_thread(tmp_zip.unlink,missing_ok=True)
        return data, filename, True

    form = await request.form()
    files = [
        value for _, value in form.multi_items() if isinstance(value, StarletteUploadFile)
    ]
    if not files:
        raise api_error(status.HTTP_400_BAD_REQUEST, "dataset.no_file")
    upload = files[0]
    data = await upload.read()
    filename = request.query_params.get("filename") or upload.filename or default_name
    await asyncio.to_thread(tmp_zip.write_bytes,data)
    return data, filename, not is_multiple


@router.post("/projects/{project_id}/dataset", status_code=status.HTTP_202_ACCEPTED)
async def import_project_dataset(
    project_id: int,
    request: Request,
    db: DbSession,
    user: CurrentUser,
) -> dict:
    """项目级 YOLO 数据集导入。

    三段式与图片上传一致：
      1. Upload-Start    建临时文件占位
      2. Upload-Multiple 收到压缩包（当前一次发完）
      3. Upload-Finish   解析压缩包 → 新任务
    """
    project = await get_visible_project(project_id, db, user)
    spec = _check_format(request.query_params.get("format"))

    tmp_zip = _tmp_zip(user, f"project{project_id}")
    data, filename, should_import = await _receive_zip(
        request, tmp_zip, "dataset.zip", "dataset.no_file_upload"
    )
    if not should_import:
        return {"status": "ok"}

    started = datetime.now(UTC)
    try:
        async with db.begin_nested():
            result = await yolo.import_dataset_zip(
                db,
                scheme=spec.scheme,
                project=project,
                filename=filename or "dataset.zip",
                data=data,
                owner=user,
            )
    except yolo.DatasetError as exc:
        _failed_request(db, user, "project", project_id, str(exc), started, action="import")
        await db.commit()
        raise api_error_from(status.HTTP_400_BAD_REQUEST, exc) from exc
    finally:
        await asyncio.to_thread(tmp_zip.unlink,missing_ok=True)

    message = translate(
        "dataset.imported_dataset",
        frames=result.size,
        shapes=result.shapes,
        labels=len(result.labels),
    )
    if result.skipped:
        message += translate(
            "dataset.skipped_images", count=len(result.skipped), example=result.skipped[0]
        )
    now = datetime.now(UTC)
    rq = LongTask(
        owner_id=user.id,
        action="import",
        target_type="project",
        target_id=project_id,
        subresource="dataset",
        status="finished",
        progress=1,
        message=message[:1000],
        started_at=started,
        ended_at=now,
    )
    db.add(rq)
    await db.commit()
    await db.refresh(rq)

    return {
        "rq_id": str(rq.id),
        "task_id": result.task_id,
        "task_name": result.task_name,
        "size": result.size,
        "shapes": result.shapes,
        "labels": result.labels,
        "skipped": result.skipped[:20],
    }
