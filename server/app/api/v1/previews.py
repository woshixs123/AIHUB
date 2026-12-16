"""预览图端点：任务 / 作业 / 项目的缩略图。

CVAT 的列表页会对每个对象请求 `/{type}s/{id}/preview` 用作缩略图。
AIHUB 的图片本身就在本地条目里，取该对象首帧图片生成 256×256 缩略图并缓存
（对齐 CVAT `prepare_preview_image` + `MediaCache`），缺失时按 CVAT 语义返回 404，
前端会退回占位图。缩略图生成失败（坏图等）退回原图，不让列表接口整体报错。
"""

from __future__ import annotations

import logging
import os
from datetime import datetime
from email.utils import parsedate
from pathlib import Path

from fastapi import APIRouter, Request, status
from fastapi.responses import FileResponse, Response
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers

from app.api.deps import CurrentUser, DbSession
from app.core.i18n import api_error
from app.models import Asset, Job, Task
from app.services import previews, storage
from app.services.access import get_visible_project, get_visible_task, require_job

logger = logging.getLogger(__name__)

router = APIRouter(tags=["previews"])

_PREVIEW_HEADERS = {"Cache-Control": previews.CACHE_CONTROL}
# 304 只回与缓存/校验相关的头（与 Starlette StaticFiles.NotModifiedResponse 同口径）
_NOT_MODIFIED_HEADERS = ("cache-control", "etag", "last-modified")


def _is_not_modified(response_headers: Headers, request_headers: Headers) -> bool:
    """条件请求判定，照 Starlette ``StaticFiles.is_not_modified`` 的规则。

    Starlette 1.10 的 ``FileResponse`` 会自动生成 ETag / Last-Modified，但只有
    ``StaticFiles`` 包装器处理 If-None-Match / If-Modified-Since；直接返回
    ``FileResponse`` 不会自动回 304，所以这里补上同样的判断。
    """
    if if_none_match := request_headers.get("if-none-match"):
        if if_none_match.strip() == "*":
            return True
        etag = response_headers["etag"]
        return etag in [tag.strip().removeprefix("W/") for tag in if_none_match.split(",")]

    try:
        if_modified_since = parsedate(request_headers["if-modified-since"])
        last_modified = parsedate(response_headers["last-modified"])
        if (
            if_modified_since is not None
            and last_modified is not None
            and if_modified_since >= last_modified
        ):
            return True
    except KeyError:
        pass

    return False


async def _file_response(request: Request, path: Path, media_type: str) -> Response:
    """构造预览响应；条件头命中时不传文件体，直接返回 304。"""
    stat_result = await run_in_threadpool(os.stat, path)
    response = FileResponse(
        path,
        media_type=media_type,
        headers=_PREVIEW_HEADERS,
        stat_result=stat_result,
    )
    if _is_not_modified(response.headers, Headers(scope=request.scope)):
        return Response(
            status_code=status.HTTP_304_NOT_MODIFIED,
            headers={name: response.headers[name] for name in _NOT_MODIFIED_HEADERS},
        )
    return response


async def _preview_response(
    request: Request,
    asset: Asset | None,
    kind: str,
    object_id: int,
    created_at: datetime | None = None,
) -> Response:
    if asset is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "preview.empty")
    path = storage.resolve_path(asset.rel_path)
    if not path.exists():
        raise api_error(status.HTTP_404_NOT_FOUND, "preview.empty")
    try:
        thumbnail = await run_in_threadpool(
            previews.ensure_thumbnail, path, kind, object_id, created_at
        )
    except Exception:  # noqa: BLE001 - 坏图/解码失败时退回原图，不能把预览打成 500
        logger.warning("生成预览缩略图失败，退回原图：%s", path, exc_info=True)
        return await _file_response(request, path, asset.mime or "image/jpeg")
    return await _file_response(request, thumbnail, "image/jpeg")


async def _first_asset(
    task_id: int, db: DbSession, start: int = 0, stop: int | None = None
) -> Asset | None:
    conditions = [Asset.task_id == task_id, Asset.frame >= start]
    if stop is not None:
        conditions.append(Asset.frame <= stop)
    return await db.scalar(
        select(Asset).where(*conditions).order_by(Asset.frame).limit(1)
    )


@router.get("/tasks/{task_id}/preview")
async def task_preview(
    request: Request, task_id: int, db: DbSession, user: CurrentUser
) -> Response:
    # 预览图就是首帧原图，必须与标注/数据接口同一套可见性判定，否则猜 id 就能
    # 把别人数据集的封面拉走（data.py 的 _get_job 有同样的注释与做法）。
    task = await get_visible_task(task_id, db, user)
    return await _preview_response(
        request, await _first_asset(task.id, db), "task", task.id, task.created_at
    )


@router.get("/jobs/{job_id}/preview")
async def job_preview(
    request: Request, job_id: int, db: DbSession, user: CurrentUser
) -> Response:
    job = await require_job(await db.get(Job, job_id), user, db)
    return await _preview_response(
        request,
        await _first_asset(job.task_id, db, job.start_frame, job.stop_frame),
        "job",
        job.id,
        job.created_at,
    )


@router.get("/projects/{project_id}/preview")
async def project_preview(
    request: Request, project_id: int, db: DbSession, user: CurrentUser
) -> Response:
    project = await get_visible_project(project_id, db, user)
    # 项目没有自己的图片，取项目下第一个任务的图片；没有任务就 404
    task_id = await db.scalar(
        select(Task.id).where(Task.project_id == project_id).order_by(Task.id).limit(1)
    )
    if task_id is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "preview.empty")
    return await _preview_response(
        request, await _first_asset(task_id, db), "project", project.id, project.created_at
    )
