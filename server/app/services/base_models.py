"""训练基座权重目录：下拉框里可选的所有 YOLO 预训练权重。

为什么要自己维护一份目录：
- 镜像可能没装 train extra（`INSTALL_TRAIN=0`），那里不能 import ultralytics，
  所以目录必须是静态表，不能运行时问 ultralytics 要。
- 训练时需要绝对路径。以前 `config["base_model"]` 存的是裸文件名 `yolo11n.pt`，
  `YOLO("yolo11n.pt")` 在 `models_root` 里找不到就**下载到进程 cwd**（= 仓库根的
  `server/` 目录），于是每次训练都可能往源码目录里丢一个几十 MB 的权重文件，
  而且 `data/models/` 里已有的权重永远不被复用。现在统一解析到 `models_root`。

「内置」的定义：YOLO11 全家（detect + segment 共 10 个）随本系统收录，
部署时预热到 `models_root`；其余版本（YOLO26 / 12 / v10 / v9 / v8 / v5）只列出目录，
用户在下拉框里点蓝色下载按钮才真正下载。
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from pathlib import Path

from app.core.config import settings
from app.core.i18n import LocalizedError

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class BaseModel:
    """目录项。`name` 同时是权重文件名（如 yolo11n-seg.pt）。"""

    name: str
    family: str  # 展示用族名，如 YOLO11
    scale: str  # n / s / m / l / x ...（v9 还有 t / c / e，v10 有 b）
    task: str  # detect | segment
    builtin: bool = False

    @property
    def label(self) -> str:
        suffix = "-seg" if self.task == "segment" else ""
        scale = self.scale.upper() if self.family == "YOLOv5" else self.scale
        return f"{self.family}{scale}{suffix}"


def _build() -> tuple[BaseModel, ...]:
    """按族生成目录。族人手写，比例尺与是否支持分割按上游资产实际情况给：

    - YOLO11 / 12 / 26 / v8：n s m l x，且都有 -seg
    - YOLO12 只有检测（上游没有发布 yolo12*-seg 权重）
    - YOLOv10：n s m b l x，只有检测
    - YOLOv9：t s m c e，其中只有 c/e 有 -seg
    - YOLOv5：n s m l x，文件名带 u 后缀（Ultralytics 的 v5u 系列），只有检测
    """
    items: list[BaseModel] = []
    plan = (
        # (族名, 比例尺, 支持分割的比例尺, 文件名模板, 是否内置)
        ("YOLO11", ("n", "s", "m", "l", "x"), ("n", "s", "m", "l", "x"), "yolo11{scale}", True),
        ("YOLO26", ("n", "s", "m", "l", "x"), ("n", "s", "m", "l", "x"), "yolo26{scale}", False),
        ("YOLO12", ("n", "s", "m", "l", "x"), (), "yolo12{scale}", False),
        ("YOLOv10", ("n", "s", "m", "b", "l", "x"), (), "yolov10{scale}", False),
        ("YOLOv9", ("t", "s", "m", "c", "e"), ("c", "e"), "yolov9{scale}", False),
        ("YOLOv8", ("n", "s", "m", "l", "x"), ("n", "s", "m", "l", "x"), "yolov8{scale}", False),
        ("YOLOv5", ("n", "s", "m", "l", "x"), (), "yolov5{scale}u", False),
    )
    for family, scales, seg_scales, pattern, builtin in plan:
        for scale in scales:
            items.append(
                BaseModel(f"{pattern.format(scale=scale)}.pt", family, scale, "detect", builtin)
            )
        for scale in seg_scales:
            items.append(
                BaseModel(f"{pattern.format(scale=scale)}-seg.pt", family, scale, "segment", builtin)
            )
    return tuple(items)


CATALOG: tuple[BaseModel, ...] = _build()
BY_NAME: dict[str, BaseModel] = {item.name: item for item in CATALOG}

# 同一权重的并发展开：连点下载按钮时只真正下一次，其余的等锁后看到文件已存在直接返回。
_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


class BaseModelError(LocalizedError):
    """基座权重相关的业务错误，接口层转 400。"""


def weights_path(name: str) -> Path:
    return Path(settings.models_root) / name


def is_available(name: str) -> bool:
    path = weights_path(name)
    return path.is_file() and path.stat().st_size > 0


def resolve(name: str) -> Path:
    """把 catalog 名解析成绝对路径；文件不在就报错（提示先下载）。"""
    item = BY_NAME.get(name)
    if item is None:
        raise BaseModelError("training.base_unknown", name=name)
    path = weights_path(name)
    if not (path.is_file() and path.stat().st_size > 0):
        raise BaseModelError("training.base_missing", name=name)
    return path.resolve()


def _fetch(name: str, target: Path) -> None:
    """真正去下载。单独一个函数是为了测试能整体替换掉（用例不联网）。

    直接给绝对路径：`attempt_download_asset` 会把它原样交给 `safe_download`，
    于是权重落在 `models_root` 而不是进程 cwd。`progress=False` 关掉控制台进度条，
    否则下载几十 MB 会往服务日志里刷上百行。
    """
    from ultralytics.utils.downloads import attempt_download_asset

    attempt_download_asset(str(target), progress=False)


def _lock_for(name: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(name, threading.Lock())


def download(name: str) -> Path:
    """下载（或复用）一个基座权重，返回绝对路径。阻塞调用，调用方放线程池。"""
    if name not in BY_NAME:
        raise BaseModelError("training.base_unknown", name=name)
    target = weights_path(name)
    if target.is_file() and target.stat().st_size > 0:
        return target.resolve()

    with _lock_for(name):
        if target.is_file() and target.stat().st_size > 0:
            return target.resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            _fetch(name, target)
        except ImportError as exc:  # 镜像没装 train extra
            raise BaseModelError("training.deps_missing") from exc
        except Exception as exc:  # noqa: BLE001 网络/校验/写盘失败都归成一类
            logger.warning("下载基座权重失败 %s：%s", name, exc)
            raise BaseModelError("training.download_failed", name=name) from exc
        if not (target.is_file() and target.stat().st_size > 0):
            raise BaseModelError("training.download_failed", name=name)
        return target.resolve()


def catalog_json() -> list[dict]:
    """给下拉框用：目录 + 本地是否已存在 + 文件大小。"""
    rows = []
    for item in CATALOG:
        path = weights_path(item.name)
        exists = path.is_file() and path.stat().st_size > 0
        rows.append(
            {
                "name": item.name,
                "label": item.label,
                "family": item.family,
                "scale": item.scale,
                "task": item.task,
                "builtin": item.builtin,
                "available": exists,
                "size_bytes": path.stat().st_size if exists else None,
            }
        )
    return rows


def warm_builtin() -> None:
    """把内置权重预热到 models_root（部署后第一次启动自动补齐）。

    没有网络时只是逐项失败并记日志，不影响启动；已经存在的直接跳过。
    顺序下载（而不是并发）是刻意的：几十 MB 的权重并发拉容易触发限流。
    """
    if not CATALOG:
        return
    for item in CATALOG:
        if not item.builtin or is_available(item.name):
            continue
        try:
            download(item.name)
            logger.info("已预热内置基座权重 %s", item.name)
        except BaseModelError as exc:
            logger.warning("预热内置基座权重失败 %s：%s", item.name, exc.key)
            return  # 一条失败通常意味着整个网络不通，后面的不再白试
