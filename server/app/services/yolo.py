"""YOLO 数据集导出 / 导入（第 3 步）。

导出（task / project / job）
---------------------------
    <datasets_root>/yolo_<source>_<id>_<ts>/
        data.yaml                 # 可直接喂给 ultralytics（path/train/val/names）
        classes.txt               # 类别名，一行一个
        manifest.json             # 帧 ↔ 图片 ↔ 标签 ↔ 划分 的完整对照
        images/<split>/xxx.jpg    # 硬链接（字节不复制），跨盘时退化为复制
        labels/<split>/xxx.txt    # YOLO 检测格式：cls cx cy w h（归一化）
    <datasets_root>/<name>.zip    # 供前端下载；save_images 决定是否把图片打进包

图片走硬链接而不是复制：既满足「本地图片只存一份」，又让 data.yaml 里的
images/labels 目录能被训练进程直接读。

导入（project）
--------------
YOLO txt 压缩包（images/ + labels/ + classes.txt 或 data.yaml）→ 新建任务，
图片入内容寻址存储、类别补进项目标签树、框写进 labeled_shapes。
"""

from __future__ import annotations

import json
import logging
import math
import os
import random
import re
import shutil
import tempfile
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import yaml
from PIL import Image
from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.i18n import LocalizedError, translate
from app.models import (
    AnnotationSnapshot,
    Asset,
    Job,
    Label,
    LabeledShape,
    LabeledTag,
    Project,
    Task,
    User,
)
from app.services import overlap, storage, stratify
from app.services.workers import exports, image_locks, lock, offload

logger = logging.getLogger(__name__)

FORMAT_EXT = "zip"


@dataclass(frozen=True)
class DatasetFormat:
    """一个导出格式 = 一个标签写法（scheme）。

    名字对齐 CVAT 的 `Ultralytics YOLO *` 系列（见
    `cvat-src/cvat/apps/dataset_manager/formats/yolo.py`），前端下拉直接用 name。

    分类使用 Tag，姿态使用 Skeleton 及其关键点。
    """

    name: str  # 接口 format 参数的值，也是界面上的格式名
    scheme: str  # detect | segment | obb
    display_name: str
    description_key: str


FORMATS: tuple[DatasetFormat, ...] = (
    DatasetFormat(
        "Ultralytics YOLO Detection 1.0", "detect", "Detection",
        "dataset.format_detection",
    ),
    DatasetFormat(
        "Ultralytics YOLO Segmentation 1.0", "segment", "Segmentation",
        "dataset.format_segmentation",
    ),
    DatasetFormat(
        "Ultralytics YOLO Oriented Bounding Boxes 1.0", "obb", "Oriented boxes",
        "dataset.format_obb",
    ),
    DatasetFormat("Ultralytics YOLO Pose 1.0", "pose", "Pose", "dataset.format_pose"),
    DatasetFormat("Ultralytics YOLO Classification 1.0", "classify", "Classification", "dataset.format_classify"),
)

# 历史格式名：接口仍接受（旧前端、旧脚本、旧请求记录都可能是它），但不再列进下拉框。
LEGACY_FORMAT = "YOLO 1.1"

BY_NAME: dict[str, DatasetFormat] = {item.name: item for item in FORMATS}
DEFAULT_FORMAT = FORMATS[0]


def resolve_format(name: str | None) -> DatasetFormat:
    """格式名 → 格式；空值给默认（检测），认不出就报 400 并列出可选项。"""
    if not name or not name.strip():
        return DEFAULT_FORMAT
    if name == LEGACY_FORMAT:
        return DEFAULT_FORMAT
    found = BY_NAME.get(name)
    if found is None:
        raise DatasetError(
            "dataset.format_unsupported",
            format=name,
            available=", ".join(item.name for item in FORMATS),
        )
    return found

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff"}
# 验证集默认占比。旧版是「每 5 帧取 1 帧」（≈20%），但等距抽帧会让验证集与训练集
# 高度相关（视频相邻帧几乎一样），且稀有类可能一帧都没进验证集。现在默认仍取 20%，
# 分配方式换成多标签分层（见 services/stratify.py），样本太少的项目自动不出验证集。
DEFAULT_VAL_RATIO = 0.2

# 类别配色（CVAT 默认色板，按类别序号循环）
_PALETTE = [
    "#fa3253", "#34d1bf", "#ffa500", "#6a5acd", "#2ecc71",
    "#e74c3c", "#3498db", "#9b59b6", "#f1c40f", "#1abc9c",
]

_UNSAFE = re.compile(r"[^\w.\-]+", re.UNICODE)


class DatasetError(LocalizedError):
    """数据集导出/导入的可预期失败（映射成 400）。"""


@dataclass
class ExportResult:
    name: str
    export_dir: Path
    zip_path: Path | None
    classes: list[str]
    image_count: int
    shape_count: int
    skipped_shapes: int
    split: dict[str, int] = field(default_factory=dict)
    storage_stats: dict = field(default_factory=dict)


@dataclass
class ImportResult:
    task_id: int
    task_name: str
    size: int
    labels: list[str]
    shapes: int
    skipped: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# 公共小工具
# ---------------------------------------------------------------------------


def _safe_name(name: str, fallback: str = "dataset") -> str:
    stem = Path(name or "").name  # 去掉任何路径成分，防目录穿越
    stem = _UNSAFE.sub("_", stem).strip("._")
    return stem or fallback


@dataclass
class _LinkStats:
    """一次导出里「硬链接退化为复制」的统计。

    为什么要统计而不是逐条 warning：导出几千帧时，跨盘会让每一张都走复制分支，
    逐条打印会把日志刷爆，运维反而看不到重点。这里只在**首次回退**打一条带
    src/dst/errno 的明细，导出结束再打一条汇总。
    """

    copied_files: int = 0
    copied_bytes: int = 0
    first_error: str = ""
    warned: bool = False
    on_copy: object = None
    logical_bytes: int = 0

    def note(self, src: Path, dst: Path, exc: OSError) -> None:
        self.copied_files += 1
        try:
            self.copied_bytes += dst.stat().st_size
        except OSError:
            pass
        if self.warned:
            return
        self.warned = True
        self.first_error = f"{type(exc).__name__} errno={exc.errno}（{exc}）"
        logger.warning(
            "硬链接失败，改为复制：%s -> %s [%s]。同一轮导出后续同类不再逐条告警",
            src,
            dst,
            self.first_error,
        )


def _link_or_copy(src: Path, dst: Path, stats: _LinkStats | None = None) -> bool:
    """优先硬链接（同一份字节、两个名字），失败则复制。

    跨文件系统时 ``os.link`` 会抛 ``OSError``（Linux 是 EXDEV，Windows 是
    类似「不支持跨卷」的错误），此时退化为 ``copy2``：行为正确，但每训练一次
    就多占一份图片空间。``stats`` 用来把这件「静默退化」变得可见。
    """
    dst.parent.mkdir(parents=True, exist_ok=True)
    if stats is not None:
        stats.logical_bytes += src.stat().st_size
    try:
        os.link(src, dst)
        return True
    except OSError as exc:
        try:
            if stats is not None and not stats.warned and stats.on_copy:
                stats.on_copy()
            size = src.stat().st_size
            free = shutil.disk_usage(dst.parent).free
            if free < size:
                raise DatasetError("dataset.space", free=free, size=size)
            shutil.copy2(src, dst)
            if stats is not None:
                stats.note(src, dst, exc)
            return True
        except OSError:
            return False


def _write_yaml(path: Path, lines: list[str]) -> None:
    # newline="\n"：避免 Windows 下写成 CRLF，YOLO/ultralytics 与 diff 都更省事
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def _write_lines(path: Path, lines: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8", newline="\n")


def _yaml_str(value: str) -> str:
    # JSON 字符串是合法的 YAML 双引号标量，避免中文/冒号导致的语法问题
    return json.dumps(value, ensure_ascii=False)


# ---------------------------------------------------------------------------
# 导出
# ---------------------------------------------------------------------------


async def _resolve_scope(
    db: AsyncSession, source_type: str, source_id: int
) -> tuple[list[Task], list[Job], str]:
    """把 project/task/job 归一成「任务列表 + 参与导出的作业列表 + 数据集名」。"""
    if source_type == "job":
        job = await db.get(Job, source_id)
        if job is None:
            raise DatasetError("job.not_found")
        task = await db.get(Task, job.task_id)
        if task is None:
            raise DatasetError("task.not_found")
        return [task], [job], task.name
    if source_type == "task":
        task = await db.get(Task, source_id)
        if task is None:
            raise DatasetError("task.not_found")
        jobs = list(
            await db.scalars(select(Job).where(Job.task_id == task.id).order_by(Job.start_frame))
        )
        return [task], jobs, task.name
    if source_type == "project":
        project = await db.get(Project, source_id)
        if project is None:
            raise DatasetError("project.not_found")
        tasks = list(
            await db.scalars(select(Task).where(Task.project_id == project.id).order_by(Task.id))
        )
        if not tasks:
            raise DatasetError("dataset.no_tasks")
        jobs = list(
            await db.scalars(
                select(Job)
                .where(Job.task_id.in_([t.id for t in tasks]))
                .order_by(Job.task_id, Job.start_frame)
            )
        )
        return tasks, jobs, project.name
    raise DatasetError("dataset.source_unsupported", type=source_type)


async def _frame_rows(
    db: AsyncSession, tasks: list[Task], jobs: list[Job]
) -> list[dict]:
    """逐帧整理成 {task_id, frame, asset, job_id, shapes} 的中间结构。"""
    task_ids = [t.id for t in tasks]
    job_ids = [j.id for j in jobs]

    assets = list(
        await db.scalars(
            select(Asset).where(Asset.task_id.in_(task_ids)).order_by(Asset.task_id, Asset.frame)
        )
    )
    shapes = list(
        await db.scalars(select(LabeledShape).where(LabeledShape.job_id.in_(job_ids)))
        if job_ids
        else []
    )

    tags = list(await db.scalars(select(LabeledTag).where(LabeledTag.job_id.in_(job_ids)))) if job_ids else []
    tags_by_frame = {}
    for tag in tags:
        tags_by_frame.setdefault((tag.job_id, tag.frame), set()).add(tag.label_id)
    children = {}
    for point in shapes:
        if point.parent_id is not None:
            children.setdefault(point.parent_id, []).append(point)
    shapes_by_job_frame: dict[tuple[int, int], list[LabeledShape]] = {}
    for s in shapes:
        if s.parent_id is not None:
            continue
        s.keypoints = children.get(s.id, [])
        shapes_by_job_frame.setdefault((s.job_id, s.frame), []).append(s)

    jobs_by_task: dict[int, list[Job]] = {}
    for j in sorted(jobs, key=lambda job: (job.start_frame, job.id)):
        jobs_by_task.setdefault(j.task_id, []).append(j)

    # 删除帧只隐藏、不删原始图片（对齐 CVAT dataset_manager/bindings.py 导出时按
    # task.data.deleted_frames 过滤），这里在取帧阶段就跳过，避免导出/推理用到隐藏帧。
    deleted_by_task = {t.id: set(t.deleted_frames or []) for t in tasks}

    rows: list[dict] = []
    for asset in assets:
        if asset.frame in deleted_by_task.get(asset.task_id, ()):
            continue
        matching = [j for j in jobs_by_task.get(asset.task_id, [])
                    if j.start_frame <= asset.frame <= j.stop_frame]
        if not matching:
            continue
        owner_job = matching[0]
        merged = []
        for job in matching:
            merged = overlap.merge(merged, shapes_by_job_frame.get((job.id, asset.frame), []))
        rows.append(
            {
                "task_id": asset.task_id,
                "frame": asset.frame,
                "asset": asset,
                "job_id": owner_job.id,
                "job_ids": [j.id for j in matching],
                "shapes": merged,
                "tags": set().union(*(tags_by_frame.get((j.id, asset.frame), set()) for j in matching)),
            }
        )
    return rows


async def _labels_for(db: AsyncSession, tasks: list[Task]) -> list[Label]:
    task_ids = [t.id for t in tasks]
    project_ids = {t.project_id for t in tasks if t.project_id}
    condition = Label.task_id.in_(task_ids)
    if project_ids:
        condition = or_(condition, Label.project_id.in_(project_ids))
    return list(await db.scalars(select(Label).where(condition, Label.parent_id.is_(None)).order_by(Label.id)))


def _box_from_shape(shape: LabeledShape) -> tuple[float, float, float, float] | None:
    if shape.type == "mask":
        return None  # RLE is decoded by _mask_lines, never treat counts as vertices.
    pts = shape.points or []
    if len(pts) < 4:
        return None
    if shape.type in ("rectangle", "ellipse") or len(pts) == 4:
        x1, y1, x2, y2 = (float(pts[0]), float(pts[1]), float(pts[2]), float(pts[3]))
    else:
        xs = [float(v) for v in pts[0::2]]
        ys = [float(v) for v in pts[1::2]]
        if not xs or not ys:
            return None
        x1, x2 = min(xs), max(xs)
        y1, y2 = min(ys), max(ys)
    if x2 < x1:
        x1, x2 = x2, x1
    if y2 < y1:
        y1, y2 = y2, y1
    return x1, y1, x2, y2


def _yolo_line(box: tuple[float, float, float, float], cls: int, w: int, h: int) -> str | None:
    x1, y1, x2, y2 = box
    x1, y1 = max(0.0, x1), max(0.0, y1)
    x2, y2 = min(float(w), x2), min(float(h), y2)
    bw, bh = x2 - x1, y2 - y1
    if bw <= 0 or bh <= 0 or w <= 0 or h <= 0:
        return None
    cx, cy = (x1 + x2) / 2 / w, (y1 + y2) / 2 / h
    return f"{cls} {cx:.6f} {cy:.6f} {bw / w:.6f} {bh / h:.6f}"


def _shape_polygon(shape: LabeledShape) -> list[tuple[float, float]] | None:
    """取一个 shape 的多边形顶点（像素坐标）。

    只有 polygon 保留原始顶点；rectangle / ellipse 用外接矩形四角近似。
    其余类型（points / polyline / cuboid / skeleton）没有可填充的面积，分割训练
    里直接跳过——拿它们的 bbox 当遮罩只会训出错误结果。
    """
    pts = [float(v) for v in (shape.points or [])]
    if shape.type == "polygon":
        if len(pts) < 6:  # 少于 3 个点没有面积
            return None
        return list(zip(pts[0::2], pts[1::2], strict=False))
    if shape.type not in ("rectangle", "ellipse"):
        return None
    box = _box_from_shape(shape)
    if box is None:
        return None
    x1, y1, x2, y2 = box
    return [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]


def _yolo_seg_line(shape: LabeledShape, cls: int, w: int, h: int) -> str | None:
    """YOLO 分割标签：`cls x1 y1 x2 y2 ...`，坐标按图像宽高归一化。"""
    polygon = _shape_polygon(shape)
    if not polygon or len(polygon) < 3 or w <= 0 or h <= 0:
        return None
    coords = []
    for x, y in polygon:
        x = min(max(x, 0.0), float(w))
        y = min(max(y, 0.0), float(h))
        coords.append(f"{x / w:.6f} {y / h:.6f}")
    return f"{cls} " + " ".join(coords)


def _signed_area(points: list[tuple[float, float]]) -> float:
    """鞋带公式；画面 y 向下时正数 = 顺时针。"""
    total = 0.0
    for i, (x1, y1) in enumerate(points):
        x2, y2 = points[(i + 1) % len(points)]
        total += x1 * y2 - x2 * y1
    return total / 2


def _convex_hull(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """单调链凸包（逆时针，数学坐标系意义上）。"""
    pts = sorted(set(points))
    if len(pts) <= 2:
        return pts

    def cross(o: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower: list[tuple[float, float]] = []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    upper: list[tuple[float, float]] = []
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def _min_area_rect(points: list[tuple[float, float]]) -> list[tuple[float, float]] | None:
    """旋转卡壳求最小面积外接矩形，返回四个角点（像素坐标）。

    逐条凸包边做基底、取该基底下的轴对齐外接框，选面积最小的那个。
    对凸多边形这是最优解；采样点不多时开销可以忽略（一个 shape 几十个点）。
    """
    hull = _convex_hull(points)
    if len(hull) < 3:
        return None
    best: tuple[float, float, float, float, float, float, float, float, float] | None = None
    for i, (x0, y0) in enumerate(hull):
        x1, y1 = hull[(i + 1) % len(hull)]
        dx, dy = x1 - x0, y1 - y0
        length = math.hypot(dx, dy)
        if length <= 0:
            continue
        ux, uy = dx / length, dy / length
        vx, vy = -uy, ux
        us = [px * ux + py * uy for px, py in hull]
        vs = [px * vx + py * vy for px, py in hull]
        umin, umax, vmin, vmax = min(us), max(us), min(vs), max(vs)
        area = (umax - umin) * (vmax - vmin)
        if area <= 0:
            continue
        if best is None or area < best[0]:
            best = (area, ux, uy, vx, vy, umin, umax, vmin, vmax)
    if best is None:
        return None
    _, ux, uy, vx, vy, umin, umax, vmin, vmax = best
    corners = [
        (u * ux + v * vx, u * uy + v * vy)
        for u, v in ((umin, vmin), (umax, vmin), (umax, vmax), (umin, vmax))
    ]
    # 统一成「画面 y 向下」的顺时针，与 rectangle 分支的角点顺序一致
    if _signed_area(corners) < 0:
        corners.reverse()
    return corners


def _rotated_corners(shape: LabeledShape) -> list[tuple[float, float]] | None:
    """shape → 四个角点的像素坐标（OBB 用）。

    - `rectangle`：框 + `rotation`（度）精确旋转。CVAT 的 `rotation` 以框中心为原点、
      画面 y 轴向下，正角度在屏幕上是顺时针；坐标系本身也是 y 向下的，所以直接用
      标准旋转公式，不需要翻符号。
    - `polygon` / `ellipse`：取最小面积外接矩形。CVAT 的 OBB 标注是「矩形 + rotation」，
      而本项目的标注来自 SAM 2 的多边形，只认矩形的话真实数据会导出成空的；
      多边形拟合旋转框和 detect 分支用多边形外接框是同一个道理，不是编数据。
    - 其余类型（points / polyline / cuboid / skeleton）没有面积，返回 None。
    """
    if shape.type == "rectangle":
        box = _box_from_shape(shape)
        if box is None:
            return None
        x1, y1, x2, y2 = box
        angle = float(getattr(shape, "rotation", 0) or 0)
        corners = [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]
        if not angle:
            return corners
        rad = math.radians(angle)
        cos, sin = math.cos(rad), math.sin(rad)
        cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
        return [
            ((x - cx) * cos - (y - cy) * sin + cx, (x - cx) * sin + (y - cy) * cos + cy)
            for x, y in corners
        ]

    polygon = _shape_polygon(shape)
    if polygon is None:
        return None
    return _min_area_rect(polygon)


def _yolo_obb_line(shape: LabeledShape, cls: int, w: int, h: int) -> str | None:
    """YOLO 旋转框标签：`cls x1 y1 x2 y2 x3 y3 x4 y4`（归一化，顺序即角点顺序）。"""
    corners = _rotated_corners(shape)
    if not corners or w <= 0 or h <= 0:
        return None
    coords = []
    for x, y in corners:
        x = min(max(x, 0.0), float(w))
        y = min(max(y, 0.0), float(h))
        coords.append(f"{x / w:.6f} {y / h:.6f}")
    return f"{cls} " + " ".join(coords)


def _detect_line(shape: LabeledShape, cls: int, w: int, h: int) -> str | None:
    box = _box_from_shape(shape)
    return _yolo_line(box, cls, w, h) if box is not None else None


# scheme → 单个 shape 的标签行生成器。新增格式只动这里 + FORMATS。
_SCHEMES = {
    "detect": _detect_line,
    "segment": _yolo_seg_line,
    "obb": _yolo_obb_line,
    "classify": None,
    "pose": None,
}


def _mask_lines(points, cls, w, h, scheme, stats):
    """CVAT Mask uses alternating row-major runs and an inclusive bounding box.

    Like CVAT dataset_manager/formats/yolo.py, convert only at the export boundary.
    """
    import cv2
    import numpy as np

    if not points or len(points) < 5 or any(
        type(v) not in (int, float) or not 0 <= v <= 2**31 - 1 or int(v) != v for v in points
    ):
        raise ValueError("RLE")
    *runs, left, top, right, bottom = map(int, points)
    if not (0 <= left <= right < w and 0 <= top <= bottom < h):
        raise ValueError("bbox")
    width, height = right - left + 1, bottom - top + 1
    size = width * height
    if size > 100_000_000:
        raise ValueError("mask > 100 MP")
    if runs == [0] and not any((left, top, right, bottom)):
        return [], "empty_mask"
    if sum(runs) != size or 0 in runs[1:-1]:
        raise ValueError("RLE length")
    mask = np.repeat(np.arange(len(runs), dtype=np.uint8) % 2, runs).reshape(height, width)
    x, y, bw, bh = cv2.boundingRect(mask)
    if not bw:
        return [], "empty_mask"
    if scheme == "detect":
        x, y = x + left, y + top
        return [_yolo_line((x, y, x + bw, y + bh), cls, w, h)], None

    contours, hierarchy = cv2.findContours(
        mask, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE, offset=(left, top)
    )
    valid = []
    for contour, parent in zip(contours, hierarchy[0, :, 3], strict=True):
        if parent >= 0:
            if scheme == "segment":
                stats["holes_lost"] += 1
        elif len(contour) < 3 or not cv2.contourArea(contour):
            stats["degenerate_contours"] += 1
        else:
            valid.append(contour)
    if not valid:
        return [], "degenerate_mask"
    if scheme == "obb":
        rect = cv2.minAreaRect(np.concatenate(valid))
        valid = [cv2.boxPoints(rect)]
    else:
        stats["extra_contours"] += len(valid) - 1
    lines = []
    for contour in valid:
        vertices = contour.reshape(-1, 2).astype(float)
        coords = np.clip(vertices / [w, h], 0, 1).ravel()
        lines.append(f"{cls} " + " ".join(f"{n:.6f}" for n in coords))
    return lines, None


def _pick_val_indices(frame_classes: list[set[int]], val_ratio: float) -> set[int]:
    """先分配有标注的帧，再独立按比例抽背景，避免只有背景的验证集。"""
    labeled = [i for i, labels in enumerate(frame_classes) if labels]
    target = stratify.val_count_for(len(labeled), val_ratio)
    if not target:
        return set()
    flags = stratify.multilabel_split([frame_classes[i] for i in labeled], target)
    selected = {i for i, flag in zip(labeled, flags, strict=True) if flag}
    if selected:
        empty = [i for i, labels in enumerate(frame_classes) if not labels]
        count = stratify.val_count_for(len(empty), val_ratio)
        selected.update(random.Random(0).sample(empty, count))
    return selected


def _classification_split(prepared, classes, ratio, training):
    import hashlib
    import random
    groups = {}
    owners = {}
    for index, (row, path, _, _, lines) in enumerate(prepared):
        digest = getattr(row["asset"], "sha256", None)
        if not digest:
            with path.open("rb") as source:
                digest = hashlib.file_digest(source, "sha256").hexdigest()
        cls = int(lines[0])
        if owners.setdefault(digest, cls) != cls:
            raise DatasetError("dataset.cls_conflict", task=row["task_id"], frame=row["frame"])
        groups.setdefault(cls, {}).setdefault(digest, []).append(index)
    validation = set()
    for cls, samples in groups.items():
        if training and len(samples) < 2:
            raise DatasetError("dataset.cls_samples", name=classes[cls])
        ids = sorted(samples)
        random.Random(42).shuffle(ids)
        count = min(len(ids) - 1, max(1, round(len(ids) * ratio))) if training or ratio else 0
        for digest in ids[:count]:
            validation.update(samples[digest])
    return validation


async def export_dataset(
    db: AsyncSession,
    *,
    source_type: str,
    source_id: int,
    save_images: bool,
    scheme: str = "detect",
    format_name: str | None = None,
    filename: str | None = None,
    val_ratio: float = DEFAULT_VAL_RATIO,
    include_empty: bool = True,
    build_archive: bool = True,
    training_dir: Path | None = None,
    stop=None,
    on_copy=None,
) -> ExportResult:
    """导出数据集。

    `scheme` 决定标签怎么写（detect / segment / obb），`format_name` 只记进
    manifest 给用户看。两者分开是因为训练链路只知道任务类型，而接口知道用户
    点了哪个格式名。

    `val_ratio` 是验证集占比（0 表示不要验证集，data.yaml 的 val 会指向 train），
    分配方式是多标签分层抽样，见 services/stratify.py。
    """
    if scheme not in _SCHEMES:
        raise DatasetError(
            "dataset.format_unsupported",
            format=scheme,
            available=", ".join(sorted(_SCHEMES)),
        )

    await lock(db,"export-writers",shared=True,wait=True)
    tasks, jobs, source_name = await _resolve_scope(db, source_type, source_id)
    rows = await _frame_rows(db, tasks, jobs)
    if not rows:
        raise DatasetError("dataset.no_exportable_frames")

    labels = await _labels_for(db, tasks)
    pose = None
    if scheme == "pose":
        from app.services.skeleton import pose_schema
        labels = [lb for lb in labels if lb.type == "skeleton"]
        pose = await pose_schema(db, labels)
    if scheme == "classify":
        used = set().union(*(r["tags"] for r in rows))
        labels = [lb for lb in labels if lb.id in used and lb.type in ("any", "tag")]
        if not labels:
            raise DatasetError("training.no_annotations")
    if scheme not in ("pose","classify"):
        labels = [lb for lb in labels if lb.type not in ("skeleton","tag")]
    classes = [lb.name for lb in labels]
    label_index = {lb.id: idx for idx, lb in enumerate(labels)}

    def snapshot(obj):
        return SimpleNamespace(**{k:v for k,v in vars(obj).items() if not k.startswith("_")})
    for row in rows:
        row["asset"]=snapshot(row["asset"])
        row["shapes"]=[snapshot(x) for x in row["shapes"] if (x.type == "skeleton") == (scheme == "pose")]
        for shape in row["shapes"]:
            shape.keypoints = [snapshot(pt) for pt in getattr(shape, "keypoints", [])]
    return await offload(exports,_write_export,rows,classes,label_index,source_type,source_id,
                         source_name,scheme,format_name,filename,val_ratio,include_empty,save_images,build_archive,training_dir,stop,on_copy,pose)


def _write_export(rows,classes,label_index,source_type,source_id,source_name,scheme,format_name,
                  filename,val_ratio,include_empty,save_images,build_archive,training_dir=None,stop=None,on_copy=None,pose=None):
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    slug = f"yolo_{source_type}_{source_id}_{stamp}"
    import hashlib
    export_dir = training_dir or Path(settings.datasets_root) / slug

    def check_stop(index):
        if stop is not None and index % 32 == 0 and stop.is_set():
            raise InterruptedError("Export cancelled")

    multi_task = source_type == "project" and len({r["task_id"] for r in rows}) > 1
    # 多任务项目必须把 task{id} 放进文件名而不是子目录：ultralytics 只会按 data.yaml
    # 的 images/train、images/val 找图，写成 images/task{id}/... 会直接报 images not found。
    used_paths: set[tuple[str, str]] = set()
    link_stats = _LinkStats(on_copy=on_copy)
    classification = scheme == "classify"
    folders = [f"{i:06d}" for i in range(len(classes))]
    annotation_bytes = 0
    manifest_frames: list[dict] = []
    shape_count = 0
    skipped_shapes = 0
    conversion = dict(instances=0, converted=0, extra_contours=0, holes_lost=0,
                      degenerate_contours=0, skipped_by_reason={})
    split_count = {"train": 0, "val": 0}
    written: list[Path] = []

    # 以实际写出的标签为准，避免无效标注占用某个类别的验证名额。
    prepared = []
    frame_classes: list[set[int]] = []
    line_for = _SCHEMES[scheme]
    for index, row in enumerate(rows):
        check_stop(index)
        asset: Asset = row["asset"]
        src = storage.resolve_path(asset.rel_path)
        if classification and not row.get("tags"):
            skipped_shapes += 1
            continue
        if not src.is_file():
            raise DatasetError("dataset.image_failed", task=row["task_id"], frame=row["frame"])
        if training_dir:
            try:
                with Image.open(src) as image:
                    image.load()
                if src.suffix.lower() in (".jpg", ".jpeg"):
                    with src.open("rb") as stream:
                        stream.seek(-2, 2)
                        if stream.read() != bytes((255, 217)):
                            raise OSError("Incomplete JPEG")
            except (OSError, ValueError) as exc:
                raise DatasetError("dataset.image_failed", task=row["task_id"], frame=row["frame"]) from exc
        w, h = asset.width, asset.height
        if not (w and h):
            try:
                with Image.open(src) as im:
                    w, h = im.size
            except OSError:
                continue
        lines = []
        present: set[int] = set()
        if classification:
            present = {label_index[x] for x in row.get("tags", ()) if x in label_index}
            if not present:
                skipped_shapes += 1
                continue
            if len(present) > 1:
                raise DatasetError("dataset.cls_conflict", task=row["task_id"], frame=row["frame"])
            lines = [str(next(iter(present)))]
            conversion["instances"] += 1
            conversion["converted"] += 1
        for shape in ([] if classification else row["shapes"]):
            conversion["instances"] += 1
            cls = label_index.get(shape.label_id)
            if cls is None or shape.outside:
                output, reason = [], "outside" if shape.outside else "unknown_label"
            elif scheme == "pose":
                from app.services.skeleton import pose_line
                output = [pose_line(shape, cls, w, h, pose, row)]
                reason = ""
            elif shape.type == "mask":
                try:
                    output, reason = _mask_lines(shape.points, cls, w, h, scheme, conversion)
                except ValueError as exc:
                    raise DatasetError("dataset.invalid_mask", task=row["task_id"], frame=row["frame"],
                                       shape=getattr(shape, "id", "?"), reason=str(exc)) from exc
            else:
                line = line_for(shape, cls, w, h)
                output, reason = ([line] if line else []), "unsupported_or_degenerate"
            if not output:
                skipped_shapes += 1
                reasons = conversion["skipped_by_reason"]
                reasons[reason] = reasons.get(reason, 0) + 1
                continue
            conversion["converted"] += 1
            lines.extend(output)
            present.add(cls)
        if not lines and any(not shape.outside for shape in row["shapes"]):
            raise DatasetError("dataset.conversion_failed", task=row["task_id"], frame=row["frame"], scheme=scheme)
        if lines or include_empty:
            prepared.append((row, src, w, h, lines))
            frame_classes.append(present)

    if not prepared:
        raise DatasetError("dataset.exported_nothing" if include_empty else "training.no_annotations")
    export_dir.mkdir(parents=True, exist_ok=True)
    if not classification:
        (export_dir / "images").mkdir(exist_ok=True)
        (export_dir / "labels").mkdir(exist_ok=True)
    class_counts = [{"train": 0, "val": 0} for _ in classes]
    val_indices = (_classification_split(prepared, classes, val_ratio, bool(training_dir))
                   if classification else _pick_val_indices(frame_classes, val_ratio))
    for idx, (row, src, w, h, lines) in enumerate(prepared):
        check_stop(idx)
        asset = row["asset"]
        split = "val" if idx in val_indices else "train"
        base = _safe_name(asset.name, f"frame_{asset.frame:06d}")
        stem = Path(base).stem
        ext = Path(base).suffix or ".jpg"
        prefix = f"task{row['task_id']}_" if multi_task else ""
        rel_name = f"{prefix}{stem}{ext}"
        key = (split, Path(rel_name).stem.casefold())
        suffix = 0
        while key in used_paths:
            suffix += 1
            rel_name = f"{prefix}{row['frame']:06d}_{suffix}_{stem}{ext}"
            key = (split, Path(rel_name).stem.casefold())
        used_paths.add(key)

        img_rel = (Path(split) / folders[int(lines[0])] / rel_name if classification else Path(split) / rel_name)
        lbl_rel = Path(split) / f"{Path(rel_name).stem}.txt"
        img_dst = (export_dir if classification else export_dir / "images") / img_rel
        lbl_dst = export_dir / "labels" / lbl_rel
        try:
            if not _link_or_copy(src, img_dst, link_stats):
                raise OSError("copy failed")
        except OSError as exc:
            raise DatasetError("dataset.image_failed", task=row["task_id"], frame=row["frame"]) from exc
        written.append(img_dst)

        shape_count += len(lines)

        if not classification:
            _write_lines(lbl_dst, lines)
            annotation_bytes += lbl_dst.stat().st_size
        split_count[split] += 1
        for cls in frame_classes[idx]:
            class_counts[cls][split] += 1

        manifest_frames.append(
            {
                "task_id": row["task_id"],
                "job_id": row["job_id"],
                "frame": row["frame"],
                "original_name": asset.name,
                "image": str(img_rel).replace("\\", "/"),
                "label": classes[int(lines[0])] if classification else lbl_rel.as_posix(),
                "split": split,
                "width": w,
                "height": h,
                "boxes": len(lines),
                "sha256": getattr(asset, "sha256", None),
                "annotation_sha256": hashlib.sha256(lines[0].encode() if classification else lbl_dst.read_bytes()).hexdigest(),
            }
        )

    if not manifest_frames:
        raise DatasetError("dataset.exported_nothing")

    image_count = len(manifest_frames)
    # 没有可独立验证的正样本时，兼容 Ultralytics 对 val 路径的要求。
    val_split = "images/val" if split_count["val"] else "images/train"

    if classification:
        mapping = dict(zip(folders, classes, strict=True))
        (export_dir / "labels.json").write_text(json.dumps(mapping, ensure_ascii=False), "utf8")
        # Ultralytics check_cls_dataset uses this mapping to restore original class names.
        (export_dir / ".ndjson.yaml").write_text(yaml.safe_dump({"names": dict(enumerate(classes))}, allow_unicode=True), "utf8")
        for subset, count in split_count.items():
            if count:
                (export_dir / subset / "labels.json").write_text(json.dumps({
                    x["image"].split("/", 1)[1]: {"id": x["original_name"], "label": x["label"]}
                    for x in manifest_frames if x["split"] == subset}, ensure_ascii=False), "utf8")
    else:
        _write_yaml(
            export_dir / "data.yaml",
            [
                # 不写 path：ultralytics 会以 data.yaml 所在目录为根，
                # 这样压缩包换台机器解压也能直接训练（绝对路径只会指向本机）。
                f"train: {_yaml_str('images/train')}",
                f"val: {_yaml_str(val_split)}",
                f"nc: {len(classes)}",
                "names:",
                *[f"  {i}: {_yaml_str(name)}" for i, name in enumerate(classes)],
            ],
        )
        (export_dir / "classes.txt").write_text(
            "\n".join(classes) + ("\n" if classes else ""), encoding="utf-8", newline="\n"
        )
        # 包里只有 txt 时，用户最容易卡在「图片在哪」。放一份短说明，比在几百行
        # README 里找他该用哪个 data 参数靠谱。
        (export_dir / "README.txt").write_text(
            "\n".join(
                [
                    "AIHUB dataset export",
                    "",
                    f"Format: {format_name or DEFAULT_FORMAT.name}",
                    f"Images: {image_count}  Labels: {shape_count}"
                    + (f"  Skipped: {skipped_shapes}" if skipped_shapes else ""),
                    "",
                    "This archive contains annotations only (data.yaml / classes.txt /",
                    "labels/** / manifest.json). The images are not packed: they stay in",
                    "AIHUB's content-addressed store, hard-linked from the dataset folder",
                    "on the server that produced it.",
                    "",
                    "Note: a *training* run re-exports this same layout and deletes the",
                    "folder as soon as the run reaches a final state (weights and logs stay",
                    "in runs/run_<id>/). Manual export folders expire with their downloads. Before",
                    "expiry you can train from the folder directly:",
                    "",
                    "  yolo train data=<absolute path of this folder>/data.yaml",
                    "",
                    "data.yaml uses relative paths (train: images/train), so it also works",
                    "if you unpack this archive next to an images/ folder.",
                    "",
                ]
            ),
            encoding="utf-8",
            newline="\n",
        )

        if pose:
            with (export_dir / "data.yaml").open("a", encoding="utf8") as f:
                yaml.safe_dump(pose["yaml"], f, allow_unicode=True)
    stats = dict(image_count=image_count, linked_images=image_count-link_stats.copied_files,
                 copied_images=link_stats.copied_files, logical_image_bytes=link_stats.logical_bytes,
                 copied_image_bytes=link_stats.copied_bytes, annotation_bytes=annotation_bytes,
                 metadata_bytes=0)
    manifest = {
        "format": format_name or next(item.name for item in FORMATS if item.scheme == scheme),
        "scheme": scheme,
        "source": {"type": source_type, "id": source_id, "name": source_name},
        "exported_at": datetime.now(UTC).isoformat(),
        "save_images": save_images,
        "classes": classes,
        "stats": {
            "images": image_count,
            "boxes": shape_count,
            "skipped_shapes": skipped_shapes,
            "conversion": {**conversion, "output_lines": shape_count,
                           "output_contours": shape_count if scheme == "segment" else 0},
            "split": split_count,
            # 验证集占比与抽样方式，出问题时能一眼看出这份数据集是怎么分出来的
            "val_ratio": val_ratio,
            "include_empty": include_empty,
            "validation_uses_train": not split_count["val"],
            "class_image_counts": class_counts,
        },
        "warnings": (
            [translate("dataset.export_warning_shapes")]
            if skipped_shapes or conversion["degenerate_contours"]
            else []
        ) + ([translate("dataset.mask_holes", count=conversion["holes_lost"])] if conversion["holes_lost"] else []),
        "frames": manifest_frames,
    }
    manifest["stats"]["storage"] = stats
    overhead = sum(path.stat().st_size for path in export_dir.glob("*") if path.is_file())
    if classification:
        stats["annotation_bytes"] = sum(path.stat().st_size for path in export_dir.glob("*/labels.json"))
    for _ in range(5):
        raw = json.dumps(manifest, ensure_ascii=False, indent=2).encode()
        if stats["metadata_bytes"] == overhead + len(raw):
            break
        stats["metadata_bytes"] = overhead + len(raw)
    (export_dir / "manifest.json").write_bytes(raw)

    zip_name = _safe_name(filename or f"{slug}.zip", f"{slug}.zip")
    if not zip_name.lower().endswith(".zip"):
        zip_name += ".zip"
    zip_path = None
    if build_archive:
        zip_path = Path(settings.datasets_root) / f"{uuid4().hex}.zip"
        with zipfile.ZipFile(zip_path, "w", allowZip64=True) as zf:
            for file in sorted(export_dir.rglob("*")):
                if not file.is_file():
                    continue
                rel = file.relative_to(export_dir)
                if not save_images and (rel.parts[0] == "images" or file.suffix.lower() in IMAGE_EXTS):
                    continue
                compress = zipfile.ZIP_STORED if file.suffix.lower() in IMAGE_EXTS else zipfile.ZIP_DEFLATED
                zf.write(file, rel.as_posix(), compress_type=compress)

    if link_stats.copied_files:
        # 汇总一条：跨盘时每张图都退化，逐条告警没意义，运维只需要知道规模与根因
        logger.warning(
            "导出 %s：%d/%d 张图片是复制而非硬链接，约 %.1f MB；"
            "空间会随训练次数线性增长。首次失败原因：%s",
            slug,
            link_stats.copied_files,
            image_count,
            link_stats.copied_bytes / 1048576,
            link_stats.first_error,
        )

    return ExportResult(
        name=zip_name,
        export_dir=export_dir,
        zip_path=zip_path,
        classes=classes,
        image_count=image_count,
        shape_count=shape_count,
        skipped_shapes=skipped_shapes,
        split=split_count,
        storage_stats=stats,
    )


# ---------------------------------------------------------------------------
# 导入
# ---------------------------------------------------------------------------


def _safe_extract(zf: zipfile.ZipFile, target: Path) -> None:
    """防 zip slip：拒绝绝对路径与 .. 片段。"""
    root = target.resolve()
    for info in zf.infolist():
        name = info.filename
        if name.startswith("/") or ".." in Path(name).parts:
            raise DatasetError("dataset.illegal_path", name=name)
        if not (root / name).resolve().is_relative_to(root):
            raise DatasetError("dataset.illegal_path", name=name)
    zf.extractall(root)


def _label_files(root: Path) -> list[Path]:
    """CVAT 的 train.txt、val.txt 是图片清单，不能当作同名帧的标注。"""
    files = sorted(p for p in root.rglob("*.txt") if p.is_file())
    labels = [p for p in files if "labels" in p.relative_to(root).parts[:-1]]
    if labels or any(p.is_dir() for p in root.rglob("labels")):
        return labels
    metadata = {"classes.txt", "train.txt", "val.txt", "test.txt", "README.txt"}
    return [p for p in files if p.name not in metadata or p.parent != root]


def _class_names(root: Path) -> dict[int, str]:
    for path in sorted(root.rglob("data.yaml")) + sorted(root.rglob("*.yml")):
        try:
            names = yaml.safe_load(path.read_text(encoding="utf-8-sig"))["names"]
            if isinstance(names, list):
                names = dict(enumerate(names))
            if not isinstance(names, dict) or not names:
                raise ValueError
            result = {int(k): str(v) for k, v in names.items() if v is not None}
            if min(result) < 0 or len(result) != len(names) or not all(result.values()):
                raise ValueError
            return dict(sorted(result.items()))
        except (KeyError, TypeError, ValueError, yaml.YAMLError) as exc:
            raise DatasetError("dataset.invalid_names", name=path.name) from exc

    for path in sorted(root.rglob("classes.txt")) + sorted(root.rglob("obj.names")):
        names = [s.strip() for s in path.read_text(encoding="utf-8-sig").splitlines() if s.strip()]
        if names:
            return dict(enumerate(names))
    return {}


def _obb_geometry(points: list[float]) -> tuple[list[float], float]:
    # 用原始四点的起点恢复矩形方向，避免往返后角度跳变 90°。
    corners = list(zip(points[::2], points[1::2], strict=True))
    rect = _min_area_rect(corners)
    if rect is None:
        raise ValueError
    shift = min(range(4), key=lambda i: sum(
        math.dist(corner, rect[(i + j) % 4]) for j, corner in enumerate(corners)
    ))
    a, b, c = (rect[(shift + i) % 4] for i in range(3))
    cx, cy = (a[0] + c[0]) / 2, (a[1] + c[1]) / 2
    half_w, half_h = math.dist(a, b) / 2, math.dist(b, c) / 2
    rotation = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])) % 360
    return [cx - half_w, cy - half_h, cx + half_w, cy + half_h], rotation


def _parsed_shapes(*args):
    return list(_read_shapes(*args))


def _read_shapes(
    path: Path, scheme: str, label_ids: dict[int, int], width: int, height: int, pose=None
):
    """四点分割与 OBB 字段数相同，必须按所选格式解释。"""
    for number, line in enumerate(path.read_bytes().splitlines(), 1):
        fields = line.split()
        if not fields:
            continue
        try:
            label_id = label_ids[int(fields[0].removeprefix(b"\xef\xbb\xbf"))]
            if scheme=="pose":
                yield _pose_record(label_id,fields[1:],width,height,pose)
                continue
            # CVAT 允许行末有整数轨迹 ID。图片标注仅保存单帧几何。
            if len(fields) % 2 == 0:
                int(fields.pop())
            points = [float(v) * (height if i % 2 else width) for i, v in enumerate(fields[1:])]
            if not all(math.isfinite(v) for v in points) or not width or not height:
                raise ValueError
            rotation = 0.0
            if scheme == "detect" and len(points) == 4:
                cx, cy, w, h = points
                if w <= 0 or h <= 0:
                    raise ValueError
                points = [cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2]
            elif scheme == "obb" and len(points) == 8:
                points, rotation = _obb_geometry(points)
            elif scheme != "segment" or len(points) < 6:
                raise ValueError
            if not all(math.isfinite(v) for v in points):
                raise ValueError
        except (ValueError, KeyError, OverflowError) as exc:
            raise DatasetError(
                "dataset.invalid_label", name=path.name, line=number, format=scheme
            ) from exc
        yield {
            "type": "polygon" if scheme == "segment" else "rectangle",
            "points": points, "rotation": rotation, "label_id": label_id, "source": "file",
        }


_SPLIT_TOKENS = {"images", "labels", "train", "val", "valid", "test", "data"}


def _frame_order_key(path: Path, root: Path) -> tuple:
    """帧序还原：忽略 images/labels/train/val 这类目录，按文件名自然排序。

    否则导入时 `images/train/*` 会排在 `images/val/*` 前面，验证集帧被挪到末尾，
    帧号与原始任务对不上（标注看起来"错位"）。
    """
    parts = [p for p in path.relative_to(root).parts if p.lower() not in _SPLIT_TOKENS]
    joined = "/".join(parts).lower()
    chunks = re.split(r"(\d+)", joined)
    return tuple((0, int(c)) if c.isdigit() else (1, c) for c in chunks if c)


def _label_for_image(
    image: Path, root: Path, txt_index: dict[str, list[Path]]
) -> Path | None:
    candidates = [
        image.with_suffix(".txt"),
        root / "labels" / image.relative_to(root).with_suffix(".txt"),
    ]
    parts = list(image.relative_to(root).parts)
    if "images" in parts:
        idx = parts.index("images")
        candidates.append(root.joinpath(*parts[:idx], "labels", *parts[idx + 1:]).with_suffix(".txt"))
    for cand in candidates:
        if cand.exists():
            return cand
    # CVAT 省略负样本的 TXT。同名的另一个子集即使只有一份标注也不能借用。
    if "images" in parts and any("labels" in p.relative_to(root).parts for p in txt_index.get(image.stem, [])):
        return None
    matches = txt_index.get(image.stem, [])
    if len(matches) > 1:
        raise DatasetError("dataset.ambiguous", name=image.name)
    return matches[0] if matches else None


def _cls_info(work, images):
    try:
        meta = work / "labels.json"
        mapping = json.loads(meta.read_text("utf8")) if meta.exists() else {}
        directories = sorted({img.parent.name for img in images})
        names = {i:mapping.get(name,name) for i,name in enumerate(directories)}
        if len(set(names.values()))!=len(names) or any(not isinstance(x,str) or not 0<len(x)<=64 for x in names.values()):
            raise ValueError
        return names,{name:i for i,name in enumerate(directories)}
    except (TypeError,ValueError,AttributeError) as exc:
        raise DatasetError("dataset.invalid_names",name="labels.json") from exc


async def _pose_info(db,work,names,label_ids,new_ids):
    from app.services import skeleton
    try:
        path = next(work.rglob("data.yaml"))
        meta = yaml.safe_load(path.read_text("utf8"))
        n,d=meta["kpt_shape"]
        if type(n) is not int or not 0<n<=512 or d not in (2,3):
            raise ValueError
        info={}
        for i,lid in label_ids.items():
            label=await db.get(Label,lid)
            custom=meta.get("aihub_skeletons",{}).get(i,{})
            kpts=meta.get("kpt_names",{}).get(i)
            if not kpts:
                kpts=skeleton.COCO if n==17 and names.get(i)=="person" and meta.get("flip_idx")==skeleton.FLIP else [f"point_{j+1}" for j in range(n)]
            if lid in new_ids:
                await skeleton.define(db,label,{"sublabels":[{"name":x} for x in kpts],
                    "flip_idx":meta.get("flip_idx"), **custom})
            else:
                await skeleton.hydrate(db,[label])
            if label.type!="skeleton" or len(label.sublabels)!=n or [x.name for x in label.sublabels]!=kpts:
                raise DatasetError("dataset.pose",name=label.name)
            info[lid]=([x.id for x in label.sublabels],d)
        return info
    except (StopIteration,KeyError,AttributeError,TypeError,ValueError,yaml.YAMLError) as exc:
        raise DatasetError("dataset.pose",name="data.yaml") from exc


def _pose_record(lid, fields, width, height, info):
    ids,d=info[lid]
    vals=list(map(float,fields))
    if len(vals)!=4+d*len(ids) or not all(0<=v<=1 for v in vals[:4]) or min(vals[2:4])<=0:
        raise ValueError
    elements=[]
    for i,point_id in enumerate(ids):
        offset=4+i*d
        x,y=vals[offset:offset+2]
        v=vals[offset+2] if d==3 else 2
        if v not in (0,1,2) or not(0<=x<=1 and 0<=y<=1):
            raise ValueError
        elements.append(dict(label_id=point_id,type="points",points=[x*width,y*height] if v else [0,0],
                             outside=v==0,occluded=v==1,source="file"))
    if all(pt["outside"] for pt in elements):
        raise ValueError
    return dict(type="skeleton",label_id=lid,points=[],source="file",elements=elements)


def _import_shape(job_id,frame,shape):
    row=LabeledShape(job_id=job_id,frame=frame,**{k:v for k,v in shape.items() if k!="elements"})
    row.pending_points=shape.get("elements",[])
    return row


async def _insert_annotation(db,row):
    db.add(row)
    if getattr(row,"pending_points",None):
        await db.flush()
        for pt in row.pending_points:
            db.add(LabeledShape(job_id=row.job_id,frame=row.frame,parent_id=row.id,**pt))


async def import_dataset_zip(
    db: AsyncSession,
    *,
    project: Project,
    filename: str,
    data: bytes,
    owner: User | None,
    scheme: str = "detect",
) -> ImportResult:
    if not data:
        raise DatasetError("dataset.upload_empty")

    tmp_root = Path(await offload(exports,tempfile.mkdtemp,prefix="aihub-yolo-"))
    try:
        def unpack():
            zip_path = tmp_root / "dataset.zip"
            zip_path.write_bytes(data)
            work = tmp_root / "unpacked"
            work.mkdir()
            try:
                with zipfile.ZipFile(zip_path) as zf:
                    _safe_extract(zf, work)
            except zipfile.BadZipFile as exc:
                raise DatasetError("dataset.invalid_zip") from exc

            images = sorted(
                (p for p in work.rglob("*") if p.is_file() and p.suffix.lower() in IMAGE_EXTS),
                key=lambda p: _frame_order_key(p, work),
            )
            name_counts = Counter(image.stem.casefold() for image in images)
            label_files = _label_files(work)
            if not images:
                raise DatasetError("dataset.no_images")

            txt_index: dict[str, list[Path]] = {}
            for txt in label_files:
                txt_index.setdefault(txt.stem, []).append(txt)

            names = _cls_info(work,images)[0] if scheme=="classify" else _class_names(work)
            if not names:
                ids = {int(parts[0]) for path in label_files for line in path.read_bytes().splitlines()
                       if (parts := line.split()) and parts[0].isdigit()}
                names = {i: f"class{i}" for i in sorted(ids)}
            classes = list(names.values())

            return work, images, name_counts, txt_index, names, classes
        work,images,name_counts,txt_index,names,classes=await offload(exports,unpack)
        existing = list(
            await db.scalars(select(Label).where(Label.project_id == project.id, Label.parent_id.is_(None)))
        )
        by_name = {lb.name: lb for lb in existing}
        label_ids: dict[int, int] = {}
        created_labels: list[str] = []
        for idx, name in names.items():
            hit = by_name.get(name)
            if hit is not None:
                if scheme=="classify" and hit.type not in ("any","tag"):
                    raise DatasetError("dataset.invalid_names",name=name)
                label_ids[idx] = hit.id
                continue
            label = Label(
                project_id=project.id,
                name=name[:64],
                color=_PALETTE[idx % len(_PALETTE)],
                type={"pose":"skeleton","classify":"tag"}.get(scheme,"any"),
            )
            db.add(label)
            await db.flush()
            label_ids[idx] = label.id
            by_name[name] = label
            created_labels.append(name)

        pose=await _pose_info(db,work,names,label_ids,{by_name[x].id for x in created_labels}) if scheme=="pose" else None
        folders=_cls_info(work,images)[1] if scheme=="classify" else {}
        task_name = _safe_name(Path(filename).stem, "imported-dataset")[:256]
        task = Task(
            project_id=project.id,
            name=task_name,
            owner_id=owner.id if owner else None,
            assignee_id=owner.id if owner else None,
            size=0,
            start_frame=0,
            stop_frame=0,
            image_quality=70,
            status="annotation",
        )
        db.add(task)
        await db.flush()

        job = Job(
            task_id=task.id,
            start_frame=0,
            stop_frame=0,
            assignee_id=owner.id if owner else None,
            stage="annotation",
            state="new",
            type="annotation",
        )
        db.add(job)
        await db.flush()

        skipped: list[str] = []
        frame = 0
        shape_total = 0
        await lock(db,"image-writers",shared=True,wait=True)
        image_shas=[]
        for image_path in images:
            try:
                def decode(file=image_path):
                    raw = file.read_bytes()
                    with Image.open(BytesIO(raw)) as im:
                        im.load()
                        width, height = im.size
                        fmt = (im.format or file.suffix.lstrip(".")).lower()
                    return raw,width,height,fmt
                raw,width,height,fmt=await offload(exports,decode)
            except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
                name = image_path.relative_to(work).as_posix()
                skipped.append(translate("dataset.image_unreadable", name=name))
                continue

            rel_path, sha256 = await offload(exports,storage.save_image,raw, fmt)
            image_shas.append(sha256)
            db.add(
                Asset(
                    task_id=task.id,
                    frame=frame,
                    name=(
                        image_path.relative_to(work).as_posix()
                        if name_counts[image_path.stem.casefold()] > 1 else image_path.name
                    ),
                    rel_path=rel_path,
                    sha256=sha256,
                    size=len(raw),
                    width=width,
                    height=height,
                    mime=f"image/{fmt}",
                )
            )

            if scheme=="classify":
                db.add(LabeledTag(job_id=job.id,frame=frame,label_id=label_ids[folders[image_path.parent.name]],source="file"))
                shape_total+=1
                frame+=1
                continue
            lbl_file = await offload(exports,_label_for_image,image_path, work, txt_index)
            if lbl_file is not None:
                for shape in await offload(exports,_parsed_shapes,lbl_file,scheme,label_ids,width,height,pose):
                    await _insert_annotation(db,_import_shape(job.id,frame,shape))
                    shape_total += 1
            frame += 1

        await image_locks(db,image_shas)
        if frame == 0:
            raise DatasetError("dataset.unreadable_images", example=skipped[0])

        if frame:
            from app.services.task_media import chunk_size
            await db.flush()
            first = await db.scalar(select(Asset).where(Asset.task_id == task.id, Asset.frame == 0))
            task.data_chunk_size = chunk_size(first.width, first.height)
        task.size = frame
        task.stop_frame = frame - 1
        job.stop_frame = frame - 1

        await db.flush()
        return ImportResult(
            task_id=task.id,
            task_name=task.name,
            size=frame,
            labels=classes,
            shapes=shape_total,
            skipped=skipped,
        )
    finally:
        await offload(exports,shutil.rmtree,tmp_root,ignore_errors=True)


async def count_project_tasks(db: AsyncSession, project_id: int) -> int:
    return await db.scalar(select(func.count()).select_from(Task).where(Task.project_id == project_id)) or 0


# ---------------------------------------------------------------------------
# 导入标注（把 YOLO txt 覆盖到已存在的任务/作业，不新建任务）
# ---------------------------------------------------------------------------


@dataclass
class ImportAnnotationsResult:
    shapes: int
    matched_frames: int
    unmatched_files: int


def _annotation_pairs(work, assets, label_files, task_id):
    """CVAT bindings.match_frame / match_frame_fuzzy with unique suffixes only."""
    def parts(name):
        path = Path(name.replace("\\", "/")).with_suffix("")
        return tuple(p.casefold() for p in path.parts)

    def relative(key):
        for i, part in enumerate(key):
            if part in ("images", "labels"):
                return key[i + 1:]
        return key

    exact, suffix, by_frame = {}, {}, {}
    for asset in assets:
        by_frame[asset.frame] = asset
        key = parts(asset.name)
        exact.setdefault(key, set()).add(asset.frame)
        for i in range(len(key)):
            suffix.setdefault(key[i:], set()).add(asset.frame)

    exported = {}
    manifest = work / "manifest.json"
    if manifest.is_file():
        try:
            body = json.loads(manifest.read_text(encoding="utf8"))
            for row in body.get("frames", []):
                if row.get("task_id") != task_id:
                    continue
                asset = by_frame[row["frame"]]
                if row.get("original_name", asset.name) != asset.name:
                    raise ValueError
                exported.setdefault(parts(row["label"]), set()).add(asset.frame)
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise DatasetError("dataset.ambiguous", name="manifest.json") from exc

    assigned = set()
    for txt in label_files:
        path = txt.relative_to(work).as_posix()
        key = parts(path)
        tail = relative(key)
        image_key = tuple("images" if part == "labels" else part for part in key)
        matches = exported.get(tail) or exact.get(key) or exact.get(image_key) or exact.get(("images", *tail))
        if not matches:
            for i in range(len(tail)):
                matches = suffix.get(tail[i:])
                if matches:
                    break
        if not matches:
            yield txt, None
            continue
        if len(matches) != 1 or assigned.intersection(matches):
            raise DatasetError("dataset.ambiguous", name=path)
        assigned.update(matches)
        yield txt, next(iter(matches))


async def import_annotations_zip(
    db: AsyncSession,
    *,
    task: Task,
    job_id: int | None,
    filename: str,
    data: bytes,
    scheme: str = "detect",
) -> ImportAnnotationsResult:
    """解析 YOLO 压缩包，按文件名匹配已有帧，替换这些帧上的框。

    与数据集导入的区别：帧和标签已经存在，这里只写标注，不碰图片存储。
    """
    if not data:
        raise DatasetError("dataset.upload_empty")

    tmp_root = Path(await offload(exports,tempfile.mkdtemp,prefix="aihub-yolo-ann-"))
    try:
        def unpack():
            zip_path = tmp_root / "annotations.zip"
            zip_path.write_bytes(data)
            work = tmp_root / "unpacked"
            work.mkdir()
            try:
                with zipfile.ZipFile(zip_path) as zf:
                    _safe_extract(zf, work)
            except zipfile.BadZipFile as exc:
                raise DatasetError("dataset.invalid_zip") from exc

            label_files = _label_files(work)
            if not label_files and scheme!="classify":
                raise DatasetError("dataset.no_label_files")
            names = _class_names(work)

            return work,label_files,names
        work,label_files,names=await offload(exports,unpack)
        condition = Label.task_id == task.id
        if task.project_id is not None:
            condition = or_(condition, Label.project_id == task.project_id)
        labels = list(await db.scalars(select(Label).where(condition, Label.parent_id.is_(None)).order_by(Label.id)))
        by_name = {lb.name: lb.id for lb in labels}
        if names:
            label_ids = {i: by_name[name] for i, name in names.items() if name in by_name}
        else:
            label_ids = {i: lb.id for i, lb in enumerate(labels)}

        assets = list(await db.scalars(select(Asset).where(Asset.task_id == task.id)))
        jobs = list(await db.scalars(select(Job).where(Job.task_id == task.id)))
        if job_id is not None:
            jobs = [j for j in jobs if j.id == job_id]

        matched: dict[int, list[LabeledShape]] = {}
        unmatched = 0
        assets_by_frame = {a.frame: a for a in assets}
        snapshots=[SimpleNamespace(**{k:v for k,v in vars(a).items() if not k.startswith("_")}) for a in assets]
        task_id=task.id
        pose=await _pose_info(db,work,names,label_ids,set()) if scheme=="pose" else None
        if scheme=="classify":
            try:
                frames=json.loads((work/"manifest.json").read_text("utf8"))["frames"]
                pairs=[(item["label"],item["frame"]) for item in frames if item["task_id"]==task_id and
                    item["frame"] in assets_by_frame and item["original_name"]==assets_by_frame[item["frame"]].name]
            except (OSError,ValueError,TypeError,KeyError) as exc:
                raise DatasetError("dataset.no_frame_match") from exc
        else:
            pairs=await offload(exports,lambda:list(_annotation_pairs(work,snapshots,label_files,task_id)))
        for txt,frame in pairs:
            if frame is None:
                unmatched += 1
                continue
            covering = [j for j in jobs if j.start_frame <= frame <= j.stop_frame]
            if not covering:
                unmatched += 1
                continue
            asset = assets_by_frame[frame]
            if scheme=="classify":
                if txt not in {lb.name for lb in labels if lb.type in ("any","tag")}:
                    raise DatasetError("dataset.invalid_names",name=txt)
                for job in covering:
                    matched.setdefault(job.id,[]).append(LabeledTag(job_id=job.id,frame=frame,label_id=by_name[txt],source="file"))
                continue
            for shape in await offload(exports,_parsed_shapes,txt, scheme, label_ids, asset.width, asset.height,pose):
                for job in covering:
                    matched.setdefault(job.id, []).append(
                        _import_shape(job.id,frame,shape)
                    )

        if not matched:
            raise DatasetError("dataset.no_frame_match")

        total = 0
        touched_frames: set[int] = set()
        for target_job_id, shapes in matched.items():
            frames = sorted({s.frame for s in shapes})
            touched_frames.update(frames)
            table=LabeledTag if scheme=="classify" else LabeledShape
            criteria=[table.job_id==target_job_id,table.frame.in_(frames)]
            if scheme=="pose":
                criteria.append(table.type=="skeleton")
            await db.execute(delete(table).where(*criteria))
            for shape in shapes:
                await _insert_annotation(db,shape)
            total += len(shapes)

            snapshot = await db.scalar(
                select(AnnotationSnapshot).where(AnnotationSnapshot.job_id == target_job_id)
            )
            if snapshot is None:
                db.add(AnnotationSnapshot(job_id=target_job_id, version=1, payload={}))
            else:
                snapshot.version += 1

        await db.commit()
        return ImportAnnotationsResult(
            shapes=total,
            matched_frames=len(touched_frames),
            unmatched_files=unmatched,
        )
    finally:
        await offload(exports,shutil.rmtree,tmp_root,ignore_errors=True)
