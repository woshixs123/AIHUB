"""标注指南的磁盘存储辅助（对齐 CVAT ASSETS_ROOT 的目录布局）。

布局：``{guides_root}/{asset_uuid}/{safe_filename}``
- 目录名由服务端生成（uuid4），用户文件名只作为目录内的文件名，且经过清洗，
  因此不存在目录穿越。
- 删除项目 / 任务 / 指南时，数据库行由 FK ON DELETE CASCADE 清掉，磁盘文件在这里清。
"""

from __future__ import annotations

import logging
import shutil
from pathlib import Path
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.guide import GuideAsset

logger = logging.getLogger(__name__)

# 常见图片魔数（上游只按 Content-Type + 扩展名判断，这里额外按内容校验）
_MAGIC_PREFIXES: tuple[tuple[bytes, str], ...] = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
)


def sniff_mime(head: bytes) -> str | None:
    """按文件头判断图片类型；无法识别返回 None。"""
    for prefix, mime in _MAGIC_PREFIXES:
        if head.startswith(prefix):
            return mime
    # WEBP: RIFF....WEBP
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    return None


def safe_filename(raw: str | None) -> str:
    """只保留基名，去掉控制字符与路径分隔符，限制长度。"""
    name = Path(raw or "").name
    name = "".join(ch for ch in name if ch.isprintable() and ch not in "\\/\x00")
    name = name.strip().strip(".") or "image"
    return name[:120]


def asset_path(asset_id: str, filename: str) -> Path:
    """资源在磁盘上的绝对路径；文件名只有基名，故不会被穿越到上级目录。"""
    root = settings.assets_root
    return root / asset_id / Path(filename).name


def store_asset(asset_id: str, filename: str, content: bytes) -> Path:
    """落盘并返回路径。失败时清理半成品目录。"""
    directory = settings.assets_root / asset_id
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / filename
    try:
        path.write_bytes(content)
    except Exception:
        shutil.rmtree(directory, ignore_errors=True)
        raise
    return path


def remove_asset_file(asset_id: str, filename: str) -> None:
    """删掉单个资源的目录（含文件）；失败只记日志，不影响数据库事务。"""
    directory = settings.assets_root / asset_id
    try:
        if directory.exists():
            shutil.rmtree(directory, ignore_errors=False)
        elif filename:
            asset_path(asset_id, filename).unlink(missing_ok=True)
    except Exception:  # noqa: BLE001 - 清理失败不应阻断删除流程
        logger.warning("failed to remove guide asset files: %s", directory, exc_info=True)


async def remove_guides_files(db: AsyncSession, guide_ids: list[int]) -> None:
    """删除一批指南下的所有资源文件（数据库行由调用方 / FK 负责）。"""
    if not guide_ids:
        return
    rows = await db.execute(
        select(GuideAsset.id, GuideAsset.filename).where(GuideAsset.guide_id.in_(guide_ids))
    )
    for asset_id, filename in rows:
        remove_asset_file(asset_id, filename)


def new_asset_id() -> str:
    return str(uuid4())
