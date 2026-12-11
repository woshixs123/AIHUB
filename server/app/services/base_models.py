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
    task: str  # detect | segment | pose | obb | classify
    builtin: bool = False

    @property
    def label(self) -> str:
        suffix = f"-{_TASK_SUFFIX[self.task]}" if self.task in _TASK_SUFFIX else ""
        scale = self.scale.upper() if self.family == "YOLOv5" else self.scale
        return f"{self.family}{scale}{suffix}"


# 任务 → 权重文件名后缀（detect 无后缀）
_TASK_SUFFIX = {
    "segment": "seg",
    "pose": "pose",
    "obb": "obb",
    "classify": "cls",
}

# 四类任务：检测 / 分割 / 姿态 / 旋转框 / 分类。顺序即下拉框里的展示顺序。
_ALL_TASKS = ("detect", "segment", "pose", "obb", "classify")

# 每个家族在上游 v8.4.0 的 release 资产里真实发布过的组合。凭空造的组合（比如
# yolo12n-seg、yolov10n-seg）会让用户点出一个 404，所以宁可目录小一点。
_PLAN = (
    # (族名, 文件名模板, 比例尺, 任务, 是否内置)
    ("YOLO11", "yolo11{scale}", ("n", "s", "m", "l", "x"), _ALL_TASKS, True),
    ("YOLO26", "yolo26{scale}", ("n", "s", "m", "l", "x"), _ALL_TASKS, False),
    ("YOLO12", "yolo12{scale}", ("n", "s", "m", "l", "x"), ("detect",), False),
    ("YOLOv10", "yolov10{scale}", ("n", "s", "m", "b", "l", "x"), ("detect",), False),
    ("YOLOv9", "yolov9{scale}", ("t", "s", "m", "c", "e"), ("detect", "segment"), False),
    ("YOLOv8", "yolov8{scale}", ("n", "s", "m", "l", "x"), _ALL_TASKS, False),
    ("YOLOv5", "yolov5{scale}u", ("n", "s", "m", "l", "x"), ("detect",), False),
)

# 分割只发布了这几个比例尺的家族（v9 只有 c/e）
_SEG_SCALES = {"YOLOv9": ("c", "e")}

# 内置 = 随系统预热、开箱即绿勾的权重。只给 YOLO11 的检测 + 分割十个，
# 其余（含同为 YOLO11 的 pose/obb/cls）都走按需下载。
_BUILTIN_TASKS = {"YOLO11": ("detect", "segment")}


def _build() -> tuple[BaseModel, ...]:
    """按族 × 比例尺 × 任务生成目录，与上游 release 资产一一对应。

    规模：YOLO11 25 + YOLO26 25 + YOLOv8 25 + YOLOv9 7 + YOLOv10 6 + YOLO12 5 +
    YOLOv5 5 = 98 项（本机 `GITHUB_ASSETS_STEMS` 里属于这四类任务的就是这些；
    剩下的 yoloe / world / depth / sem / text / reid / objv1 / nas / v3 不是这四类，
    不进目录）。

    刻意不收 yolov5*6u（P6 变体）：文件名与普通版只差一个 6，label 无法区分，
    而它只是给超大输入分辨率用的同族权重，选它不会带来训练上的差别。
    """
    items: list[BaseModel] = []
    for family, pattern, scales, tasks, builtin_family in _PLAN:
        builtin_tasks = _BUILTIN_TASKS.get(family, ()) if builtin_family else ()
        for scale in scales:
            for task in tasks:
                seg_scales = _SEG_SCALES.get(family)
                if task == "segment" and seg_scales and scale not in seg_scales:
                    continue
                suffix = f"-{_TASK_SUFFIX[task]}" if task in _TASK_SUFFIX else ""
                name = f"{pattern.format(scale=scale)}{suffix}.pt"
                items.append(
                    BaseModel(name, family, scale, task, builtin=task in builtin_tasks)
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
