"""本地图片存储：内容寻址去重（图片单份）。

物理布局：{DATA_ROOT}/images/{sha256[:2]}/{sha256}.{ext}
相同 sha256 的图片只落盘一次，跨任务/项目复用。
"""

from __future__ import annotations

import hashlib
import logging
import os
from pathlib import Path

from app.core.config import settings

logger = logging.getLogger(__name__)


def compute_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def rel_path_for(sha256: str, ext: str) -> str:
    """相对 DATA_ROOT 的存储路径。"""
    ext = ext.lstrip(".").lower() or "bin"
    return f"images/{sha256[:2]}/{sha256}.{ext}"


def save_image(data: bytes, ext: str) -> tuple[str, str]:
    """内容寻址落盘，返回 (rel_path, sha256)；已存在则跳过写盘。

    去重命中时**必须刷新 mtime**：图片 GC（``services/reclaim.py``）按「mtime 超过
    宽限期且 assets 里没有 sha 引用」判定孤儿。老文件被重新上传/复用时，新的
    assets 行要等请求结尾才提交，这段窗口里文件若还带着几周前的 mtime，GC 可能
    在行落库前把它删掉，随后接口写进库的 rel_path 就指向不存在的文件。
    刷新 mtime 让宽限期对「老文件被重新引用」同样生效。
    """
    sha256 = compute_sha256(data)
    rel_path = rel_path_for(sha256, ext)
    target = Path(settings.data_root) / rel_path
    if target.exists():
        try:
            os.utime(target, None)
        except OSError as exc:  # 只影响宽限期判断，不值得让上传失败
            logger.warning("刷新图片 mtime 失败（可能被 GC 提前回收）：%s（%s）", target, exc)
        return rel_path, sha256
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return rel_path, sha256


def resolve_path(rel_path: str) -> Path:
    return Path(settings.data_root) / rel_path
