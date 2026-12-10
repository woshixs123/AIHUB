"""标注指南与指南图片（对齐 CVAT engine 的 guides / assets 契约）。

契约来源：``cvat/apps/engine/views.py::AnnotationGuidesViewSet`` 与
``::AssetsViewSet``，以及 ``cvat-core/src/guide.ts`` / ``server-proxy.ts``。

- ``GET/POST /api/guides``、``GET/PATCH/DELETE /api/guides/{id}``
- ``POST /api/assets``（multipart：file + guide_id）、``GET /api/assets/{uuid}``、
  ``DELETE /api/assets/{uuid}``

权限：能看见该项目/任务的用户可读写（与本项目 projects/tasks 的可见性一致，
即 owner / assignee / 超管）；图片下载同样要过鉴权。
"""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, File, Form, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from app.api.deps import CurrentUser, DbSession
from app.core.config import settings
from app.core.i18n import api_error
from app.models import AnnotationGuide, GuideAsset, Project, Task, User
from app.schemas.guide import AssetOut, GuideCreate, GuideOut, GuideUpdate
from app.services import guides as guide_storage

logger = logging.getLogger(__name__)

router = APIRouter(tags=["guides"])


async def _resolve_target(
    db: DbSession, project_id: int | None, task_id: int | None
) -> tuple[Project | None, Task | None]:
    """取并校验 project / task 归属（上游要求恰有其一）。"""
    if (project_id is None) == (task_id is None):
        raise api_error(status.HTTP_400_BAD_REQUEST, "guide.target_required")

    project = None
    task = None
    if project_id is not None:
        project = await db.get(Project, project_id)
        if project is None:
            raise api_error(status.HTTP_400_BAD_REQUEST, "project.not_found")
    if task_id is not None:
        task = await db.get(Task, task_id)
        if task is None:
            raise api_error(status.HTTP_400_BAD_REQUEST, "task.not_found")
        if task.project_id is not None:
            project = await db.get(Project, task.project_id)
    return project, task


def _can_access(user: User, project: Project | None, task: Task | None) -> bool:
    """与 projects/tasks 的可见性判定保持一致：超管、owner、assignee。"""
    if user.role == "superuser":
        return True
    if task is not None and user.id in (task.owner_id, task.assignee_id):
        return True
    if project is not None and user.id in (project.owner_id, project.assignee_id):
        return True
    return False


async def _get_guide_for_user(guide_id: int, db: DbSession, user: CurrentUser) -> AnnotationGuide:
    guide = await db.get(AnnotationGuide, guide_id)
    if guide is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "guide.not_found")
    project, task = await _resolve_target(db, guide.project_id, guide.task_id)
    if not _can_access(user, project, task):
        # 与 projects/tasks 一致：无权限时按「不存在」处理，避免枚举
        raise api_error(status.HTTP_404_NOT_FOUND, "guide.not_found")
    return guide


@router.get("/guides/{guide_id}", response_model=GuideOut)
async def get_guide(guide_id: int, db: DbSession, user: CurrentUser) -> AnnotationGuide:
    return await _get_guide_for_user(guide_id, db, user)


@router.post("/guides", response_model=GuideOut, status_code=status.HTTP_201_CREATED)
async def create_guide(payload: GuideCreate, db: DbSession, user: CurrentUser) -> AnnotationGuide:
    project, task = await _resolve_target(db, payload.project_id, payload.task_id)
    if not _can_access(user, project, task):
        raise api_error(status.HTTP_404_NOT_FOUND, "guide.not_found")

    guide = AnnotationGuide(
        project_id=payload.project_id,
        task_id=payload.task_id,
        markdown=payload.markdown,
    )
    db.add(guide)
    try:
        await db.commit()
    except IntegrityError as exc:  # 上游 project/task 上是一对一
        await db.rollback()
        raise api_error(status.HTTP_400_BAD_REQUEST, "guide.already_exists") from exc
    await db.refresh(guide)
    return guide


@router.patch("/guides/{guide_id}", response_model=GuideOut)
async def update_guide(
    guide_id: int, payload: GuideUpdate, db: DbSession, user: CurrentUser
) -> AnnotationGuide:
    guide = await _get_guide_for_user(guide_id, db, user)
    guide.markdown = payload.markdown
    await db.commit()
    await db.refresh(guide)
    return guide


@router.delete("/guides/{guide_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_guide(guide_id: int, db: DbSession, user: CurrentUser) -> None:
    guide = await _get_guide_for_user(guide_id, db, user)
    await guide_storage.remove_guides_files(db, [guide.id])
    await db.delete(guide)
    await db.commit()


async def _get_asset_for_user(
    asset_id: str, db: DbSession, user: CurrentUser
) -> GuideAsset:
    """取资源并校验其所属指南的可见性。"""
    asset = await db.scalar(
        select(GuideAsset)
        .options(selectinload(GuideAsset.guide))
        .where(GuideAsset.id == asset_id)
    )
    if asset is None or asset.guide is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "asset.not_found")
    guide = asset.guide
    project, task = await _resolve_target(db, guide.project_id, guide.task_id)
    if not _can_access(user, project, task):
        raise api_error(status.HTTP_404_NOT_FOUND, "asset.not_found")
    return asset


@router.post("/assets", response_model=AssetOut, status_code=status.HTTP_201_CREATED)
async def create_asset(
    db: DbSession,
    user: CurrentUser,
    guide_id: Annotated[int, Form()],
    file: Annotated[UploadFile, File()],
) -> GuideAsset:
    guide = await _get_guide_for_user(guide_id, db, user)

    # 数量上限（上游 ASSET_MAX_COUNT_PER_GUIDE）
    total = await db.scalar(
        select(func.count()).select_from(GuideAsset).where(GuideAsset.guide_id == guide.id)
    )
    if (total or 0) >= settings.asset_max_count_per_guide:
        raise api_error(status.HTTP_400_BAD_REQUEST, "asset.max_count")

    declared = (file.content_type or "").split(";")[0].strip().lower()
    allowed = settings.asset_allowed_mimes
    content = await file.read()
    limit_bytes = settings.asset_max_size_mb * 1024 * 1024
    if len(content) > limit_bytes:
        raise api_error(status.HTTP_400_BAD_REQUEST, "asset.too_large", limit=settings.asset_max_size_mb)

    # 不信 Content-Type：按文件头做魔数校验（上游只查 content_type + 扩展名）
    sniffed = guide_storage.sniff_mime(content[:16])
    if sniffed is None or sniffed not in allowed:
        raise api_error(
            status.HTTP_400_BAD_REQUEST,
            "asset.unsupported_type",
            types=", ".join(sorted(allowed)),
        )
    if declared and declared in allowed and declared != sniffed:
        # 声明与内容不符（例如把 png 改名成 jpg）：以内容为准，但拒绝明显伪造
        raise api_error(
            status.HTTP_400_BAD_REQUEST,
            "asset.unsupported_type",
            types=", ".join(sorted(allowed)),
        )

    asset_id = guide_storage.new_asset_id()
    filename = guide_storage.safe_filename(file.filename)
    guide_storage.store_asset(asset_id, filename, content)

    asset = GuideAsset(
        id=asset_id,
        guide_id=guide.id,
        filename=filename,
        mime=sniffed,
        size=len(content),
        owner_id=user.id,
    )
    db.add(asset)
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        guide_storage.remove_asset_file(asset_id, filename)
        raise
    await db.refresh(asset, attribute_names=["owner"])
    return asset


@router.get("/assets/{asset_id}")
async def get_asset(asset_id: str, db: DbSession, user: CurrentUser) -> FileResponse:
    asset = await _get_asset_for_user(asset_id, db, user)
    path = guide_storage.asset_path(asset.id, asset.filename)
    if not path.exists():
        raise api_error(status.HTTP_404_NOT_FOUND, "asset.not_found")
    # Content-Type 用上传时按文件头检测出来的类型（见 create_asset），不看扩展名：
    # 文件名只是展示用的，存盘用的是 asset_id 目录 + 基名，改后缀不影响安全性。
    media_type = asset.mime
    if not media_type:
        # 历史数据兜底：mime 为空时现场嗅探文件头，绝不让 Starlette 按后缀猜。
        with path.open("rb") as fh:
            media_type = guide_storage.sniff_mime(fh.read(16)) or "application/octet-stream"
    response = FileResponse(path, media_type=media_type)
    # 上游同样加这条：万一允许的图片格式被塞进恶意内容，浏览器也不执行
    response.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
    # 禁止浏览器按内容猜类型（nginx 全局也加了，但直连 8091 时只有这里能保证）
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@router.delete("/assets/{asset_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_asset(asset_id: str, db: DbSession, user: CurrentUser) -> None:
    asset = await _get_asset_for_user(asset_id, db, user)
    guide_storage.remove_asset_file(asset.id, asset.filename)
    await db.delete(asset)
    await db.commit()
