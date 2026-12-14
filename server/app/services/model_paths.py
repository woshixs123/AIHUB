"""模型权重的两个物理根：镜像内置 vs 用户数据。

为什么要分开（对齐上游 CVAT 的模型放置方式）：

- CVAT 的内置模型是 serverless 函数，权重在**函数镜像构建期**就下到镜像里
  （`cvat-src/serverless/pytorch/facebookresearch/sam/nuclio/function.yaml:51-56`
  用 curl 拉 `sam_vit_h_4b8939.pth`，运行时读 `/opt/nuclio/sam/...`）。数据卷里
  只有用户上传/训练产物。本项目把 serverless 合并进主后端，等价做法就是给内置
  权重一个镜像层里的独立目录 `settings.builtin_models_root`（容器内 /app/
  builtin_models，只读语义），用户导入与按需下载仍写 `settings.models_root`
  （= /app/data/models，随 AIHUB_DATA_DIR 映射到宿主机）。

- 混在一起的代价（改造前就是）：`docker compose down -v`、换机器、清宿主 data/
  都会让「系统自带模型」凭空消失；开发机上系统权重和正在测的模型同一个文件夹，
  分不清哪些能删。

解析顺序固定为**内置优先**：目录名与内置权重同名时不能用用户那份顶替，否则
「内置模型」的语义就漂了。用户导入的文件带时间戳前缀，正常流程不会同名。
"""

from __future__ import annotations

from pathlib import Path

from app.core.config import settings

# 内置权重的清单文件名（构建期下载器与本模块共用）：一行一个文件名，
# 与 `base_models.CATALOG` 里 builtin=True 的项 + SAM 权重保持一致（有单测守着）。
BUILTIN_MANIFEST_NAME = "manifest.txt"


def builtin_root() -> Path:
    """内置模型根目录（镜像层；本机开发是 server/builtin_models）。"""
    return Path(settings.builtin_models_root)


def builtin_manifest() -> Path:
    return builtin_root() / BUILTIN_MANIFEST_NAME


def builtin_covers_root() -> Path:
    """内置模型封面目录（`builtin_models_root` 的子目录，跟权重一起由镜像提供）。"""
    return Path(settings.builtin_covers_root)


def user_root() -> Path:
    """用户数据根（镜像内 /app/data/models，随 AIHUB_DATA_DIR 映射到宿主机）。"""
    return Path(settings.models_root)


def builtin_weights(name: str) -> Path:
    return builtin_root() / name


def user_weights(name: str) -> Path:
    """用户可写根下的同名路径（导入权重、按需下载的基座权重都落这里）。"""
    return user_root() / name


def resolve_weights(name: str) -> Path | None:
    """按「内置 → 用户」找权重；都不存在返回 None。"""
    for path in (builtin_weights(name), user_weights(name)):
        if path.is_file() and path.stat().st_size > 0:
            return path
    return None


def cover_dirs() -> tuple[Path, Path]:
    """封面查找顺序：用户数据优先，内置封面兜底。

    用户那份在前是为了保留既有约定「换封面 = 换 data/covers 里的文件」（管理后台
    上传也写这里）；镜像里那份是出厂默认，删不掉也改不了。
    """
    return Path(settings.covers_root), builtin_covers_root()


def find_cover(filename: str) -> Path | None:
    """按封面文件名找实际文件；文件名里的目录部分一律丢弃（防目录穿越）。"""
    if not filename:
        return None
    name = Path(filename).name
    for root in cover_dirs():
        path = root / name
        if path.is_file():
            return path
    return None
