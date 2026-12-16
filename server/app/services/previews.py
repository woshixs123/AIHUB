"""预览图缩略图生成与磁盘缓存。

对齐 CVAT 的做法（``cvat/apps/engine/cache.py::prepare_preview_image``，最长边
256×256；预览缓存交给 ``MediaCache`` 保留数天）：列表页只需要小封面，直接返回
首帧原图（单张可达数 MB）会让列表图片加载慢且反复传输。这里把缩略图落到
``{data_root}/previews/{sha[:2]}/{sha}_256.jpg``，后续请求直接命中缓存文件。

缓存键取图片的内容 sha256（``assets.sha256``，内容寻址）；没有 sha 的旧记录退回
源文件路径的哈希。生成过程先写临时文件再原子 replace，避免并发请求读到半个文件。
"""

from __future__ import annotations

import hashlib
import logging
import os
import tempfile
from pathlib import Path

from PIL import Image, ImageOps

from app.core.config import settings

logger = logging.getLogger(__name__)

# CVAT prepare_preview_image 的 PREVIEW_SIZE
THUMBNAIL_SIZE = (256, 256)
THUMBNAIL_QUALITY = 82
# 响应头：登录后才可访问，且 URL 固定（无版本号）。用 no-cache 要求浏览器每次
# 使用前按 ETag / Last-Modified 向服务端校验：内容没变返回 304，首帧变化立刻拿新图。
CACHE_CONTROL = "private, no-cache"
PREVIEWS_SUBDIR = "previews"
THUMBNAIL_SUFFIX = "_256.jpg"


def _cache_key(source: Path, sha256: str | None) -> str:
    key = (sha256 or "").strip().lower()
    if len(key) == 64 and all(ch in "0123456789abcdef" for ch in key):
        return key
    return hashlib.sha256(str(source.resolve()).encode("utf-8")).hexdigest()


def thumbnail_path(source: Path, sha256: str | None = None) -> Path:
    key = _cache_key(source, sha256)
    return Path(settings.data_root) / PREVIEWS_SUBDIR / key[:2] / f"{key}{THUMBNAIL_SUFFIX}"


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


def ensure_thumbnail(source: Path, sha256: str | None = None) -> Path:
    """返回源图对应的缩略图路径；不存在时生成并缓存。同步阻塞，调用方放线程池。"""
    target = thumbnail_path(source, sha256)
    if target.is_file() and target.stat().st_size > 0:
        return target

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
