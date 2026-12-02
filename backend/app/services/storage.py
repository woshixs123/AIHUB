"""本地图片存储：内容寻址去重（图片单份）。

物理布局：{DATA_ROOT}/images/{sha256[:2]}/{sha256}.{ext}
相同 sha256 的图片只落盘一次，跨任务/项目复用。
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from app.core.config import settings


def compute_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def rel_path_for(sha256: str, ext: str) -> str:
    """相对 DATA_ROOT 的存储路径。"""
    ext = ext.lstrip(".").lower() or "bin"
    return f"images/{sha256[:2]}/{sha256}.{ext}"


def save_image(data: bytes, ext: str) -> tuple[str, str]:
    """内容寻址落盘，返回 (rel_path, sha256)；已存在则跳过写盘。"""
    sha256 = compute_sha256(data)
    rel_path = rel_path_for(sha256, ext)
    target = Path(settings.data_root) / rel_path
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return rel_path, sha256


def resolve_path(rel_path: str) -> Path:
    return Path(settings.data_root) / rel_path
