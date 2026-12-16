"""预览图缩略图生成与按对象存储。

对齐 CVAT 的做法（``cvat/apps/engine/cache.py::prepare_preview_image``，最长边
256×256）：列表页只需要小封面，直接返回首帧原图（单张可达数 MB）会让列表图片
加载慢且反复传输。

本项目的缩略图**按对象编号**各存一份，不再按图片内容哈希跨对象共享：

    {data_root}/previews/project/{project_id}.jpg
    {data_root}/previews/task/{task_id}.jpg
    {data_root}/previews/job/{job_id}.jpg

首次请求时用当前首帧生成并原子落盘，之后一律直接返回已保存的文件（不再刷新），
随项目/任务/作业删除而删除。生成过程先写临时文件再 ``os.replace``，并发首次请求
也不会读到半个文件。
"""

from __future__ import annotations

import logging
import os
import tempfile
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path

from PIL import Image, ImageOps
from starlette.concurrency import run_in_threadpool

from app.core.config import settings
from app.services.reclaim import resolve_inside

logger = logging.getLogger(__name__)

# CVAT prepare_preview_image 的 PREVIEW_SIZE
THUMBNAIL_SIZE = (256, 256)
THUMBNAIL_QUALITY = 82
# 响应头：登录后才可访问，且 URL 固定（无版本号）。用 no-cache 要求浏览器每次
# 使用前按 ETag / Last-Modified 向服务端校验：内容没变返回 304，首帧变化立刻拿新图。
CACHE_CONTROL = "private, no-cache"
PREVIEWS_SUBDIR = "previews"
THUMBNAIL_SUFFIX = ".jpg"
PREVIEW_KINDS = frozenset({"project", "task", "job"})


def preview_root() -> Path:
    return Path(settings.data_root) / PREVIEWS_SUBDIR


def thumbnail_path(kind: str, object_id: int) -> Path:
    """按对象类型/编号生成缩略图路径，并校验不越界、不是符号链接。"""
    if kind not in PREVIEW_KINDS:
        raise ValueError(f"未知的预览对象类型：{kind!r}")
    if isinstance(object_id, bool) or not isinstance(object_id, int) or object_id <= 0:
        raise ValueError(f"非法的预览对象编号：{object_id!r}")
    candidate = preview_root() / kind / f"{object_id}{THUMBNAIL_SUFFIX}"
    resolved = resolve_inside(candidate, preview_root())
    if resolved is None:
        raise ValueError(f"预览缩略图路径越界或为符号链接：{candidate}")
    return resolved


def _render(source: Path) -> Image.Image:
    with Image.open(source) as img:
        img.load()
        rotated = ImageOps.exif_transpose(img)
        if rotated.mode in ("RGBA", "LA") or (
            rotated.mode == "P" and "transparency" in rotated.info
        ):
            # JPEG 不支持透明通道：铺白底再合成，避免透明区域变黑
            rgba = rotated.convert("RGBA")
            background = Image.new("RGB", rgba.size, (255, 255, 255))
            background.paste(rgba, mask=rgba.getchannel("A"))
            rendered = background
        elif rotated.mode != "RGB":
            rendered = rotated.convert("RGB")
        else:
            rendered = rotated.copy()
    rendered.thumbnail(THUMBNAIL_SIZE)
    return rendered


def _is_stale(target: Path, created_at: datetime | None) -> bool:
    """缩略图早于对象创建时间：可能是删除后复用了同一自增 id 的旧文件。"""
    if created_at is None:
        return False
    created = created_at if created_at.tzinfo is not None else created_at.replace(tzinfo=UTC)
    try:
        return target.stat().st_mtime < created.timestamp()
    except OSError:
        return False


def ensure_thumbnail(
    source: Path,
    kind: str,
    object_id: int,
    created_at: datetime | None = None,
) -> Path:
    """返回对象的缩略图路径；不存在时用当前首帧生成并落盘。同步阻塞，放线程池跑。

    已存在且不早于对象创建时间时一律直接返回，**不再刷新**（即使源图/首帧已变化）。
    """
    target = thumbnail_path(kind, object_id)
    if target.is_file() and target.stat().st_size > 0:
        if not _is_stale(target, created_at):
            return target
        try:
            target.unlink()
        except OSError:
            logger.warning("删除过期缩略图失败，将直接覆盖：%s", target, exc_info=True)

    target.parent.mkdir(parents=True, exist_ok=True)
    rendered = _render(source)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target.stem}.", suffix=".tmp", dir=target.parent
    )
    try:
        with os.fdopen(fd, "wb") as handle:
            rendered.save(handle, format="JPEG", quality=THUMBNAIL_QUALITY, optimize=True)
        os.replace(tmp_name, target)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return target


def _remove_objects(kind: str, object_ids: Iterable[int]) -> None:
    if kind not in PREVIEW_KINDS:
        logger.warning("跳过未知预览对象类型的删除：%r", kind)
        return
    seen: set[int] = set()
    for object_id in object_ids:
        if object_id in seen:
            continue
        seen.add(object_id)
        try:
            target = thumbnail_path(kind, object_id)
            target.unlink(missing_ok=True)
        except Exception:  # noqa: BLE001 - 清理是尽力而为，失败只记日志
            logger.warning(
                "删除预览缩略图失败：%s/%s%s", kind, object_id, THUMBNAIL_SUFFIX, exc_info=True
            )


async def remove_preview(kind: str, object_id: int) -> None:
    """删除单个对象的缩略图（线程池执行，异常只记日志，不抛给调用方）。"""
    await run_in_threadpool(_remove_objects, kind, [object_id])


async def remove_previews(kind: str, object_ids: Iterable[int]) -> None:
    """批量删除某类对象的缩略图（线程池执行，异常只记日志，不抛给调用方）。"""
    ids = list(object_ids)
    if not ids:
        return
    await run_in_threadpool(_remove_objects, kind, ids)
