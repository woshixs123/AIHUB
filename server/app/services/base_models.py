"""训练基座权重目录：下拉框里可选的所有 YOLO 预训练权重。

为什么要自己维护一份目录：
- 镜像可能没装 train extra（`INSTALL_TRAIN=0`），那里不能 import ultralytics，
  所以目录必须是静态表，不能运行时问 ultralytics 要。
- 训练时需要绝对路径。以前 `config["base_model"]` 存的是裸文件名 `yolo11n.pt`，
  `YOLO("yolo11n.pt")` 在 `models_root` 里找不到就**下载到进程 cwd**（= 仓库根的
  `server/` 目录），于是每次训练都可能往源码目录里丢一个几十 MB 的权重文件，
  而且 `data/models/` 里已有的权重永远不被复用。现在统一解析到 `models_root`。

「内置」的定义：YOLO11 全家（detect + segment 共 10 个）随本系统收录，
**烘在镜像里**（`builtin_models_root`，见 services/model_paths.py），运行期不需要
网络；其余版本（YOLO26 / 12 / v10 / v9 / v8 / v5）只列出目录，用户在下拉框里点
蓝色下载按钮才真正下载，落到用户数据根 `models_root`。
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from pathlib import Path

from app.core.i18n import LocalizedError
from app.services import model_paths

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
    """**用户数据根**下的同名路径：导入权重、按需下载都写这里。

    内置权重不再走这个函数：它们在 `model_paths.builtin_weights()`（镜像层），
    运行期任何写操作都不得落到那里。
    """
    return model_paths.user_weights(name)


def is_available(name: str) -> bool:
    """内置优先、再看用户数据根。"""
    return model_paths.resolve_weights(name) is not None


def resolve(name: str) -> Path:
    """把 catalog 名解析成绝对路径；文件不在就报错（提示先下载）。"""
    item = BY_NAME.get(name)
    if item is None:
        raise BaseModelError("training.base_unknown", name=name)
    found = model_paths.resolve_weights(name)
    if found is None:
        raise BaseModelError("training.base_missing", name=name)
    return found.resolve()


def _fetch(name: str, target: Path) -> None:
    """真正去下载。单独一个函数是为了测试能整体替换掉（用例不联网）。

    直接给绝对路径：`attempt_download_asset` 会把它原样交给 `safe_download`，
    于是权重落在目标目录而不是进程 cwd。`progress=False` 关掉控制台进度条，
    否则下载几十 MB 会往服务日志里刷上百行。
    """
    from ultralytics.utils.downloads import attempt_download_asset

    attempt_download_asset(str(target), progress=False)


def _lock_for(name: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(name, threading.Lock())


def download(name: str) -> Path:
    """下载（或复用）一个基座权重，返回绝对路径。阻塞调用，调用方放线程池。

    复用范围含内置模型：内置的已随镜像到位，这里直接返回它的路径，**不会**再往
    用户数据目录拷一份。非内置的才真正下载到 `models_root`。
    """
    if name not in BY_NAME:
        raise BaseModelError("training.base_unknown", name=name)
    found = model_paths.resolve_weights(name)
    if found is not None:
        return found.resolve()

    target = weights_path(name)
    with _lock_for(name):
        found = model_paths.resolve_weights(name)
        if found is not None:
            return found.resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            _fetch(name, target)
        except ImportError as exc:  # 镜像没装 AI 依赖
            raise BaseModelError("training.deps_missing") from exc
        except Exception as exc:  # noqa: BLE001 网络/校验/写盘失败都归成一类
            logger.warning("下载基座权重失败 %s：%s", name, exc)
            raise BaseModelError("training.download_failed", name=name) from exc
        if not (target.is_file() and target.stat().st_size > 0):
            raise BaseModelError("training.download_failed", name=name)
        return target.resolve()


def catalog_json() -> list[dict]:
    """给下拉框用：目录 + 本地是否已存在 + 文件大小（内置的也算已存在）。"""
    rows = []
    for item in CATALOG:
        found = model_paths.resolve_weights(item.name)
        rows.append(
            {
                "name": item.name,
                "label": item.label,
                "family": item.family,
                "scale": item.scale,
                "task": item.task,
                "trainable": True,
                "unavailable_reason": None,
                "builtin": item.builtin,
                "available": found is not None,
                "size_bytes": found.stat().st_size if found is not None else None,
            }
        )
    return rows


def builtin_names() -> list[str]:
    """内置基座权重名（= manifest.txt 里除 SAM 之外的十项）。"""
    return [item.name for item in CATALOG if item.builtin]


def check_builtin() -> list[str]:
    """启动体检：内置权重应当随镜像到位，缺了只告警，**不在运行期下载**。

    改造前这里会往 data/models 补下载十个权重：装到一半、断网、或宿主目录被清掉
    就会「系统模型变用户数据」，所以现在把补齐动作前移到镜像构建期
    （Dockerfile.server + `aihub fetch-builtin`），运行期只做只读检查。
    """
    missing = [name for name in builtin_names() if not is_available(name)]
    if model_paths.builtin_root().resolve() == model_paths.user_root().resolve():
        # 配置写错时两者会重新混在一起，等于绕过了这次拆分，必须吵一声
        logger.warning(
            "内置模型目录与用户模型目录被配成同一个：%s（应分别指向镜像层与数据卷）",
            model_paths.builtin_root(),
        )
    if missing:
        logger.warning(
            "镜像缺少 %d 个内置基座权重：%s（执行 aihub fetch-builtin 补齐，见 README）",
            len(missing),
            "、".join(missing),
        )
    return missing


def fetch_builtin(force: bool = False) -> list[str]:
    """补齐内置权重到镜像层目录（本机开发用；镜像里由构建期执行）。

    清单以 `builtin_models/manifest.txt` 为真源（含 SAM2，它不在训练目录表里），
    下载实现与 Dockerfile 共用 services/builtin_fetch.py。
    """
    from app.services.builtin_fetch import fetch, read_manifest

    manifest = model_paths.builtin_manifest()
    if not manifest.is_file():
        raise BaseModelError("builtin.manifest_missing", path=str(manifest))
    return fetch(
        read_manifest(manifest),
        model_paths.builtin_root(),
        force=force,
        log=logger.info,
    )
