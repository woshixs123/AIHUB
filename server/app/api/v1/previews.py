"""预览图端点：任务 / 作业 / 项目的缩略图。

CVAT 的列表页会对每个对象请求 `/{type}s/{id}/preview` 用作缩略图。
AIHUB 的图片本身就在本地条目里，直接返回该对象首帧图片即可，
缺失时按 CVAT 语义返回 404，前端会退回占位图。
"""

from __future__ import annotations

from fastapi import APIRouter, status
from fastapi.responses import FileResponse
from sqlalchemy import select

from app.api.deps import CurrentUser, DbSession
from app.core.i18n import api_error
from app.models import Asset, Job, Task
from app.services import storage
from app.services.access import get_visible_project, get_visible_task, require_job

router = APIRouter(tags=["previews"])


def _preview_response(asset: Asset | None) -> FileResponse:
    if asset is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "preview.empty")
    path = storage.resolve_path(asset.rel_path)
    if not path.exists():
        raise api_error(status.HTTP_404_NOT_FOUND, "preview.empty")
    return FileResponse(path, media_type=asset.mime or "image/jpeg")


async def _first_asset(task_id: int, db: DbSession, start: int = 0) -> Asset | None:
    return await db.scalar(
        select(Asset)
        .where(Asset.task_id == task_id, Asset.frame >= start)
        .order_by(Asset.frame)
        .limit(1)
    )


@router.get("/tasks/{task_id}/preview")
async def task_preview(task_id: int, db: DbSession, user: CurrentUser) -> FileResponse:
    # 预览图就是首帧原图，必须与标注/数据接口同一套可见性判定，否则猜 id 就能
    # 把别人数据集的封面拉走（data.py 的 _get_job 有同样的注释与做法）。
    task = await get_visible_task(task_id, db, user)
    return _preview_response(await _first_asset(task.id, db))


@router.get("/jobs/{job_id}/preview")
async def job_preview(job_id: int, db: DbSession, user: CurrentUser) -> FileResponse:
    job = await require_job(await db.get(Job, job_id), user, db)
    return _preview_response(await _first_asset(job.task_id, db, job.start_frame))


@router.get("/projects/{project_id}/preview")
async def project_preview(project_id: int, db: DbSession, user: CurrentUser) -> FileResponse:
    await get_visible_project(project_id, db, user)
    # 项目没有自己的图片，取项目下第一个任务的图片；没有任务就 404
    task_id = await db.scalar(
        select(Task.id).where(Task.project_id == project_id).order_by(Task.id).limit(1)
    )
    if task_id is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "preview.empty")
    return _preview_response(await _first_asset(task_id, db))
