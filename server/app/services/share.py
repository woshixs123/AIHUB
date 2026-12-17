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

import json
import mimetypes
import stat
import unicodedata
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from app.core.config import settings
from app.core.i18n import LocalizedError, api_error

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


# Adapted from CVAT 2.84.1 media_extractors.py (MIT, CVAT.ai Corporation).
@dataclass
class Report:
    skipped: int = 0
    nested: int = 0
    manifest: list[str] | None = None


def normalized(raw):
    path = unicodedata.normalize("NFC", raw.replace("\\", "/"))
    parts = path.split("/")
    if path.startswith("/") or ".." in parts or ":" in path or "\0" in path or len(path) > 1024:
        raise ShareError("upload.invalid", name=raw)
    return "/".join(p for p in parts if p not in ("", "."))


def should_ignore_path(name):
    parts = name.split("/")
    return (
        any(part in ("__MSOSX", "__MACOSX") for part in parts)
        or parts[-1].startswith("._")
        or parts[-1].lower() in {".ds_store", "thumbs.db", "desktop.ini"}
    )


def image_name(name):
    mime = mimetypes.guess_type(name)[0] or ""
    return Path(name).suffix.lower() in IMAGE_EXTENSIONS and (
        not mime or mime == "application/octet-stream" or mime.startswith("image/")
    )


def read_manifest(stream, report):
    if report.manifest is not None:
        raise ShareError("upload.order", name="manifest.jsonl")
    names = []
    try:
        for raw in stream:
            if not raw.strip():
                continue
            row = json.loads(raw.decode("utf-8-sig"))
            if not isinstance(row, dict):
                raise ValueError
            if "version" in row or row.get("type") == "images":
                continue
            names.append(normalized(row["name"] + row["extension"]))
            if len(names) > settings.upload_zip_members:
                raise ValueError
        if not names or len(names) != len(set(names)):
            raise ValueError
    except (KeyError, ValueError, TypeError, AttributeError) as exc:
        raise ShareError("upload.order", name="manifest.jsonl") from exc
    report.manifest = names


def _skip(name, report):
    if not should_ignore_path(name) and image_name(name):
        return False
    report.skipped += 1
    if Path(name).suffix.lower() in {".zip", ".tar", ".rar", ".7z", ".gz"}:
        report.nested += 1
    return True


def archive_images(archive: zipfile.ZipFile, report=None) -> Iterator[tuple[str, bytes]]:
    report = report or Report()
    items = archive.infolist()
    if (
        len(items) > settings.upload_zip_members
        or sum(i.file_size for i in items) > settings.upload_zip_bytes
    ):
        raise api_error(413, "upload.limit", name="ZIP")
    seen = set()
    remaining = settings.upload_zip_bytes
    for item in items:
        name = normalized(item.filename)
        kind = stat.S_IFMT(item.external_attr >> 16)
        if kind not in (0, stat.S_IFREG, stat.S_IFDIR):
            raise ShareError("upload.invalid", name=name)
        if item.is_dir():
            continue
        if item.flag_bits & 1:
            raise ShareError("upload.encrypted", name=name)
        if name in seen:
            raise ShareError("upload.duplicate", name=name)
        seen.add(name)
        manifest = name == "manifest.jsonl"
        if not manifest and _skip(name, report):
            continue
        limit = min(settings.upload_image_bytes, remaining)
        if item.file_size > limit:
            raise api_error(413, "upload.limit", name=name)
        with archive.open(item) as stream:
            if manifest:
                read_manifest(stream, report)
                remaining -= item.file_size
                continue
            data = stream.read(limit + 1)
        if len(data) != item.file_size or len(data) > limit:
            raise ShareError("upload.invalid", name=name)
        remaining -= len(data)
        yield name, data


def file_images(path, name, report):
    suffix = Path(name).suffix.lower()
    size = path.stat().st_size
    if suffix == ".zip":
        if size > settings.upload_max_bytes:
            raise api_error(413, "upload.limit", name=name)
        with zipfile.ZipFile(path) as archive:
            yield from archive_images(archive, report)
    elif size > settings.upload_image_bytes:
        raise api_error(413, "upload.limit", name=name)
    elif suffix == ".jsonl":
        with path.open("rb") as stream:
            read_manifest(stream, report)
    elif should_ignore_path(name):
        report.skipped += 1
    elif image_name(name):
        with path.open("rb") as stream:
            data = stream.read(settings.upload_image_bytes + 1)
        if len(data) > settings.upload_image_bytes:
            raise api_error(413, "upload.limit", name=name)
        yield name, data
    else:
        raise ShareError("share.unsupported_type", name=name)


def iter_images(server_files: list[str], report=None) -> Iterator[tuple[str, bytes]]:
    report = report or Report()
    base = root().resolve()
    for raw in server_files:
        path = _resolve(raw)
        if not path.exists():
            raise ShareError("share.not_found_in_dir", path=raw)
        if path.is_dir():
            for child in sorted(path.rglob("*"), key=lambda p: p.as_posix()):
                if not child.is_file():
                    continue
                name = normalized(child.relative_to(base).as_posix())
                if child.is_symlink() or not child.resolve().is_relative_to(base):
                    raise ShareError("share.path_out_of_range")
                if not _skip(name, report):
                    yield from file_images(child, name, report)
        else:
            yield from file_images(path, normalized(path.relative_to(base).as_posix()), report)
