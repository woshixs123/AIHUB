"""局域网共享目录（对齐 CVAT 的 SHARE_ROOT）。

场景：标注机和数据盘在同一个局域网里，图片已经躺在共享盘 / NAS / 服务器目录上。
CVAT 的做法是建任务时填 `server_files`（相对 SHARE_ROOT 的路径），服务端直接读，
不必先经浏览器上传一遍。这里把同样的入口搬到 AIHUB：

    GET  /api/server/share?directory=/&search=   → 浏览目录（前端「共享目录」页签）
    POST /api/tasks/{id}/data (Upload-Finish)     → body 里带 server_files，服务端读盘入库

与 CVAT 的差异：CVAT 默认只登记路径（storage=SHARE），文件仍留在共享盘上。
AIHUB 直接把字节复制进本地内容寻址存储（`storage.save_image`，sha256 去重），
等价于 CVAT 的 `copy_data=true`：这样 chunk 打包、SAM 取帧、数据集导出全都不用
关心文件到底在哪，也不会因为共享盘掉线而整任务不可用。

安全约束：所有路径先 resolve，再校验落在 share_root 之内（防 `../` 与符号链接穿越）。
"""

from __future__ import annotations

import mimetypes
import zipfile
from collections.abc import Iterator
from pathlib import Path

from app.core.config import settings
from app.core.i18n import LocalizedError

# 与 data.py 的上传白名单保持一致：只要 PIL 能解的常见位图
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff"}
# CVAT 的 server_files 允许压缩包，解出来的图片按成员顺序追加
ARCHIVE_EXTENSIONS = {".zip"}


class ShareError(LocalizedError):
    """共享目录相关错误（路径越界、目录不存在等），由调用方转成 400。"""


def root() -> Path:
    return Path(settings.share_root)


def _resolve(relative: str) -> Path:
    """把前端传来的相对路径解析成绝对路径，并限制在 share_root 之内。"""
    base = root().resolve()
    cleaned = (relative or "").strip().replace("\\", "/").lstrip("/")
    target = (base / cleaned).resolve() if cleaned else base
    if target != base and base not in target.parents:
        raise ShareError("share.path_out_of_range")
    return target


def list_entries(directory: str = "/", search: str = "") -> list[dict]:
    """列一层目录，结构与 CVAT ServerViewSet.share 一致。

    `type` 取 DIR / REG，`mime_type` 对目录也是 DIR（上游就是这么填的），
    前端 RemoteBrowser 依赖这三个字段渲染树。
    """
    try:
        target = _resolve(directory)
    except ShareError:
        return []
    if not target.is_dir():
        return []

    entries: list[dict] = []
    for entry in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
        if search and not entry.name.startswith(search):
            continue
        if entry.is_dir():
            entries.append({"name": entry.name, "type": "DIR", "mime_type": "DIR"})
        elif entry.is_file():
            guessed = mimetypes.guess_type(entry.name)[0] or "application/octet-stream"
            if entry.suffix.lower() in ARCHIVE_EXTENSIONS:
                guessed = "archive"  # 与上游一致：压缩包单独标一类，前端会显示成可选目录
            entries.append({"name": entry.name, "type": "REG", "mime_type": guessed})
    return entries


def _dir_images(directory: Path) -> list[Path]:
    return sorted(
        (p for p in directory.rglob("*") if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS),
        key=lambda p: p.as_posix(),
    )


def archive_images(archive: zipfile.ZipFile) -> Iterator[tuple[str, bytes]]:
    for item in archive.infolist():
        name = item.filename.replace(chr(92), "/")
        if item.is_dir() or Path(name).suffix.lower() not in IMAGE_EXTENSIONS:
            continue
        if name.startswith("/") or ".." in name.split("/") or ":" in name:
            raise ShareError("share.unsupported_type", name=name)
        yield name, archive.read(item)


def iter_images(server_files: list[str]) -> Iterator[tuple[str, bytes]]:
    """把 server_files 展开成 (显示名, 字节) 的序列。

    - 文件：直接读，名字用相对 share_root 的路径（保留子目录信息，与上游一致）
    - 目录：递归收集图片，按路径排序
    - zip ：按成员顺序解出图片，成员相对路径作名字

    显式路径指向非图片时抛 ShareError，避免用户选了文件却"什么都没发生"。
    """
    base = root().resolve()
    for raw in server_files:
        path = _resolve(raw)
        if not path.exists():
            raise ShareError("share.not_found_in_dir", path=raw)
        if path.is_file() and path.suffix.lower() in ARCHIVE_EXTENSIONS:
            with zipfile.ZipFile(path) as archive:
                yield from archive_images(archive)
        elif path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS:
            yield path.relative_to(base).as_posix(), path.read_bytes()
        elif path.is_dir():
            for image in _dir_images(path):
                yield image.relative_to(base).as_posix(), image.read_bytes()
        else:
            raise ShareError("share.unsupported_type", name=path.name)
