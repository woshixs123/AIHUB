"""任务 / 项目的备份与还原。

移植自 ``cvat/apps/engine/backup.py`` 与 ``cvat/apps/engine/mixins.py::BackupMixin``，
对照关系如下：

===============================  ===========================================
上游                             本项目
===============================  ===========================================
``Version.V1 = "1.0"``           ``BACKUP_VERSION``
``_TaskBackupBase`` 的四个文件名  ``TASK_MANIFEST_FILENAME`` 等常量
``TaskExporter.export_to``       ``export_task()``
``ProjectExporter.export_to``    ``export_project()``
``TaskImporter.import_task``     ``import_task()``
``ProjectImporter.import_project``  ``import_project()``
``ExportCacheManager.make_backup_file_path``  ``backup_file_path()``
``BackupMixin.initiate_backup_export``  ``app/api/v1/backup.py`` 的 POST 端点
``BackupMixin.download_backup``  ``app/api/v1/backup.py`` 的 GET 端点
===============================  ===========================================

备份包内部结构（与上游一致）::

    task 备份:        task.json + annotations.json + data/<帧文件>
    project 备份:     project.json + task_0/ (内含 task.json/annotations.json/data)

与上游的三处适配（都源于本项目数据模型更小，没有新增业务逻辑）：

1. **没有 Segment 表**。上游把 ``SegmentSerializer`` 的字段合并进每个 job 再写进
   ``task.json``；本项目 ``Job`` 自带 ``start_frame`` / ``stop_frame``，
   因此直接写这两个字段，效果等价。
2. **引用方式改成名字 / 序号**。上游 annotations 的 key 是 job 的主键、shape 用
   ``label_id`` + 属性 ``spec_id`` 引用；本项目统一写成 job 序号、label 名字、
   属性名字，使备份包脱离原数据库自解释（导入到另一套库不会撞 id）。
3. **lightweight 参数照收但不改变产物**。上游只在 ``storage=CLOUD_STORAGE`` 时
   才用 lightweight 省略媒体；本项目只有本地存储，等价于上游的 LOCAL 分支。
4. **备份格式按上游契约实现**。``task.json`` / ``data`` / ``job`` 的字段白名单直接
   照搬 ``_prepare_task_meta`` / ``_prepare_data_meta`` / ``_prepare_job_meta``
   （``_TASK_META_FIELDS`` 等常量），``segment_size`` 缺失时用上游
   ``_calculate_segment_size`` 从 jobs 反推，custom segments 用
   ``_parse_segment_frames``。因此 CVAT v2.59.1 起的项目/任务备份（``Version.V1``
   同样是 ``"1.0"``）可以直接导入，导入顺序也与 ``_ImporterBase._import_task`` 一致。

   唯一无法照搬的是媒体：上游把 ``data/`` 原样拷回 ``raw/`` 后**重跑一遍上传流程**
   （chunk 生成、manifest 索引），本项目没有 chunk 存储，改为按 ``data/manifest.jsonl``
   的顺序直接落成 ``Asset``（``_collect_media`` / ``_plan_media`` / ``_land_media``）。
   manifest 是上游帧序的唯一真源：它在上传时就按 ``frame_filter`` 采样生成，删除帧
   只写 ``deleted_frames``、不改 manifest 也不删原图，所以「按 manifest 顺序顺排」
   就是正确帧号，不需要为删除帧做折帧。
"""

from __future__ import annotations

import io
import json
import re
import tarfile
import zipfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from typing import Any

from PIL import Image
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.constants import CHUNK_SIZE, CHUNK_TYPE
from app.core.i18n import LocalizedError
from app.models import (
    Asset,
    AttributeSpec,
    Job,
    Label,
    LabeledShape,
    LabeledTag,
    Project,
    Task,
)
from app.models import Request as LongTask  # noqa: F401  仅供类型提示阅读
from app.services import skeleton, storage
from app.services.labels import normalize_attribute_values
from app.services.workers import exports, image_locks, lock, offload

# ``Version.V1``
BACKUP_VERSION = "1.0"

# ``_TaskBackupBase`` / ``_ProjectBackupBase`` 的文件名常量
TASK_MANIFEST_FILENAME = "task.json"
PROJECT_MANIFEST_FILENAME = "project.json"
ANNOTATIONS_FILENAME = "annotations.json"
DATA_DIRNAME = "data"
TASK_DIRNAME_TEMPLATE = "task_{}"

# ``_ProjectBackupBase.ANNOTATION_GUIDE_FILENAME``（本项目没有对应表，只用于提示）
ANNOTATION_GUIDE_FILENAME = "annotation_guide.md"

# ``_TaskBackupBase.MEDIA_MANIFEST_FILENAME``：上游帧序的真源
MEDIA_MANIFEST_FILENAME = "manifest.jsonl"

# 项目备份里任务子目录，例如 "task_0/"
_TASK_SUBDIR_RE = re.compile(r"^task_(\d+)/")


class BackupError(LocalizedError):
    """备份 / 还原失败（调用方转 400）。"""


@dataclass
class BackupResult:
    zip_path: Path
    name: str
    frames: int
    shapes: int
    labels: list[str] = field(default_factory=list)


@dataclass
class ImportResult:
    target_type: str  # project / task
    target_id: int
    name: str
    frames: int
    shapes: int
    labels: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# 上游格式契约：字段白名单、分段推算、媒体清单
#
# 这几段是从 ``cvat/apps/engine/backup.py``（v2.84.1）原样搬过来的纯逻辑，
# 作用只有一个：让「什么样的备份算合法」由上游定义，而不是由本项目的数据模型定义。
# ---------------------------------------------------------------------------

# ``_TaskBackupBase._prepare_task_meta`` 的 allowed_fields
_TASK_META_FIELDS = frozenset({"name", "bug_tracker", "status", "subset", "labels"})

# ``_TaskBackupBase._prepare_data_meta`` 的 allowed_fields
_DATA_META_FIELDS = frozenset(
    {
        "use_cache",
        "chunk_size",
        "image_quality",
        "start_frame",
        "stop_frame",
        "frame_filter",
        "chunk_type",
        "storage_method",
        "storage",
        "sorting_method",
        "deleted_frames",
        "custom_segments",
        "job_file_mapping",
        "validation_layout",
    }
)

# ``_TaskBackupBase._prepare_job_meta`` 的 allowed_fields
_JOB_META_FIELDS = frozenset({"status", "type"})

_IMAGE_SUFFIXES = frozenset({".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp"})
_ARCHIVE_SUFFIXES = (".tar.gz", ".tar.bz2", ".tar.xz", ".tgz", ".tbz2", ".zip", ".tar")

# 上游能把它们当媒体，本项目的数据模型表达不了：明确拒收，别静默导成空任务
_UNSUPPORTED_SUFFIXES = frozenset(
    {".mp4", ".avi", ".mkv", ".mov", ".webm", ".m4v", ".mp3", ".wav", ".pcd", ".rar", ".7z", ".pdf"}
)

# 需要子标签（skeleton）或三维（cuboid）才能表达的标签类型
_UNSUPPORTED_LABEL_TYPES = frozenset({"cuboid"})

_VIDEO_SUFFIXES = frozenset({".mp4", ".avi", ".mkv", ".mov", ".webm", ".m4v"})


def _prepare_meta(allowed_fields: frozenset[str], meta: dict) -> dict:
    """上游 ``_BackupBase._prepare_meta``：裁掉白名单之外的字段。

    上游是「DRF serializer 整流 → 按白名单裁剪」；本项目没有 serializer，入参就是 zip
    里的原始 dict，所以直接按 key 裁剪，效果等价。就地修改并返回同一个 dict。
    """
    for key in list(meta.keys()):
        if key not in allowed_fields:
            meta.pop(key)
    return meta


def _calculate_segment_size(jobs: list[dict]) -> tuple[int, int]:
    """上游 ``_ImporterBase._calculate_segment_size``。

    上游把 ``segment_size`` / ``overlap`` 从 ``task.json`` 里裁掉了（不在
    ``_prepare_task_meta`` 白名单内），导入时靠第一个标注作业的区间反推。
    """
    annotation_jobs = [job for job in jobs if job.get("type", "annotation") == "annotation"]
    if not annotation_jobs:
        raise BackupError("backup.jobs_without_annotation_job")

    first = annotation_jobs[0]
    segment_size = int(first["stop_frame"]) - int(first["start_frame"]) + 1
    overlap = (
        0
        if len(annotation_jobs) == 1
        else int(first["stop_frame"]) - int(annotation_jobs[1]["start_frame"]) + 1
    )
    return max(segment_size, 0), max(overlap, 0)


def _parse_segment_frames(jobs: list[dict]) -> list[list[str]]:
    """上游 ``_ImporterBase._parse_segment_frames``：custom segments 的 job → files。"""
    segments: list[list[str]] = []
    for index, segment in enumerate(jobs):
        start = int(segment["start_frame"])
        stop = int(segment["stop_frame"])
        size = stop - start + 1
        frames = segment.get("frames") or []
        if frames:
            if not set(frames).issubset(range(start, stop + 1)):
                raise BackupError("backup.job_frames_out_of_range", index=index + 1)
            size = len(set(frames))
        files = segment.get("files")
        if not files:
            raise BackupError(
                "backup.custom_segments_without_files"
            )
        if len(files) != size:
            raise BackupError("backup.job_files_mismatch", index=index + 1)
        segments.append([str(name) for name in files])
    return segments


def _suffix_of(name: str) -> str:
    lower = name.lower()
    for suffix in _ARCHIVE_SUFFIXES:
        if lower.endswith(suffix):
            return suffix
    return PurePosixPath(lower).suffix


def _manifest_entries(zf: zipfile.ZipFile, subdir: str) -> list[dict]:
    """读 ``data/manifest.jsonl``，按上游 ``ImageManifestManager`` 的格式。

    文件是 JSON Lines：前两行是 ``{"version": "1.1"}`` / ``{"type": "images"}``
    （``BASE_INFORMATION = {"version": 1, "type": 2}``），之后每行一帧，
    ``full_name = name + extension``。这里按「有没有 name/extension」判定数据行，
    比按行数跳过更稳（上游自己也有过滤后的 manifest）。
    """
    path = f"{subdir}{DATA_DIRNAME}/{MEDIA_MANIFEST_FILENAME}"
    try:
        raw = zf.read(path)
    except KeyError:
        return []

    entries: list[dict] = []
    for line in raw.decode("utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except ValueError as exc:
            raise BackupError("backup.invalid_jsonl", path=path) from exc
        if not isinstance(item, dict) or "name" not in item or "extension" not in item:
            continue
        entries.append(item)
    return entries


def _extract_archive(raw: bytes, suffix: str) -> dict[str, bytes]:
    """把内嵌压缩包里的图片解到内存（上游支持 zip/rar/7z/pdf，这里只有 zip/tar）。"""
    members: dict[str, bytes] = {}
    try:
        if suffix == ".zip":
            with zipfile.ZipFile(io.BytesIO(raw)) as inner:
                for info in inner.infolist():
                    if info.is_dir():
                        continue
                    members[info.filename.replace("\\", "/")] = inner.read(info)
        else:
            with tarfile.open(fileobj=io.BytesIO(raw), mode="r:*") as inner:
                for member in inner.getmembers():
                    if not member.isfile():
                        continue
                    handle = inner.extractfile(member)
                    if handle is not None:
                        members[member.name.replace("\\", "/")] = handle.read()
    except Exception:  # noqa: BLE001 包坏了就当没有，交给 manifest 报缺失
        return {}
    return {name: data for name, data in members.items() if _suffix_of(name) in _IMAGE_SUFFIXES}


def _collect_media(zf: zipfile.ZipFile, subdir: str) -> tuple[dict[str, bytes], list[str]]:
    """把 ``data/`` 里的图片收进内存池，key 是相对 ``data/`` 的路径。

    上游 LOCAL 备份的 ``data/`` 是 ``raw/`` 的镜像，三种可能都有：散图（最常见）、
    当初上传的压缩包（``images.zip``）、以及 ``related_images/``。散图直取，压缩包
    就地解开（内层 key 记成 ``包名!/成员``），关联图/说明文件忽略。
    """
    prefix = f"{subdir}{DATA_DIRNAME}/"
    pool: dict[str, bytes] = {}
    ignored: list[str] = []

    for name in zf.namelist():
        if name.endswith("/") or not name.startswith(prefix):
            continue
        rel = name[len(prefix) :].lstrip("/")
        if rel == MEDIA_MANIFEST_FILENAME or "/related_images/" in f"/{rel}":
            continue

        suffix = _suffix_of(rel)
        if suffix in _IMAGE_SUFFIXES:
            pool[rel] = zf.read(name)
        elif suffix in _ARCHIVE_SUFFIXES:
            for member, data in _extract_archive(zf.read(name), suffix).items():
                pool[f"{rel}!/{member}"] = data
        elif suffix in _UNSUPPORTED_SUFFIXES:
            ignored.append(f"{rel}（{suffix} 暂不支持）")
        else:
            ignored.append(f"{rel}（非图片）")

    return pool, ignored


def _plan_media(
    entries: list[dict],
    pool: dict[str, bytes],
    fallback_order: list[str],
) -> tuple[list[tuple[str, bytes]], list[str]]:
    """给出「按什么顺序落帧」：有 manifest 就按 manifest，否则按 job files / 自然序。

    这是导入正确性的关键：上游的帧号是 manifest 顺序（上传时按 ``sorting_method``
    排好、按 ``frame_filter`` 采样），文件名本身不一定有序，自然序会错位。
    """
    plan: list[tuple[str, bytes]] = []
    missing: list[str] = []

    if entries:
        by_basename: dict[str, str] = {}
        for key in pool:
            by_basename.setdefault(PurePosixPath(key.split("!/")[-1]).name, key)

        for entry in entries:
            full = f"{entry.get('name', '')}{entry.get('extension', '')}".lstrip("/")
            key = full if full in pool else by_basename.get(PurePosixPath(full).name)
            data = pool.pop(key, None) if key else None
            if data is None:
                missing.append(full or "（manifest 条目缺少 name）")
                continue
            plan.append((PurePosixPath(full).name or key, data))
        return plan, missing

    ordered = [name for name in fallback_order if name in pool]
    ordered += sorted((name for name in pool if name not in ordered), key=_natural_key)
    for name in ordered:
        data = pool.pop(name, None)
        if data is not None:
            plan.append((PurePosixPath(name).name, data))
    return plan, missing


def _land_media(
    landed, task_id, plan: list[tuple[str, bytes]]
) -> tuple[int, list[str]]:
    """按计划顺序把图片落进内容寻址存储并登记 ``Asset``，帧号从 0 连续编号。"""
    frame = 0
    skipped: list[str] = []
    used: set[str] = set()

    for name, data in plan:
        try:
            image = Image.open(io.BytesIO(data))
            width, height = image.size
            if image.getexif().get(274) in (5, 6, 7, 8):
                width, height = height, width
            ext = (image.format or "jpeg").lower()
        except Exception:  # noqa: BLE001 损坏文件跳过，不让整包失败
            skipped.append(f"{name}（不是可解码的图片）")
            continue

        rel_path, sha256 = storage.save_image(data, ext)

        asset_name = name or f"frame_{frame:06d}.jpg"
        if asset_name in used:
            # 同任务内重名：加帧号前缀保证唯一（上游 Image.path 也是按帧唯一）
            stem, dot, suffix = asset_name.rpartition(".")
            asset_name = f"{frame:06d}_{stem}.{suffix}" if dot else f"{frame:06d}_{asset_name}"
        used.add(asset_name)

        landed.append(
            Asset(
                task_id=task_id,
                frame=frame,
                name=asset_name[:1024],
                rel_path=rel_path,
                sha256=sha256,
                size=len(data),
                width=width,
                height=height,
                mime=f"image/{ext}",
            )
        )
        frame += 1

    return frame, skipped


# ---------------------------------------------------------------------------
# 路径：``ExportCacheManager.make_backup_file_path``
# ---------------------------------------------------------------------------


def backup_file_path(
    *, instance_type: str, instance_id: int, instance_timestamp: float, lightweight: bool = False
) -> Path:
    """与上游同构的文件名：``<type>_<id>_backup_instance<ts>[_lightweight].zip``。

    放在 ``settings.datasets_root`` 下，与数据集导出共用 CVAT 的「导出缓存」语义：
    ``cache_cleanup.ExportCacheDirectoryCleaner`` 按 mtime + export_cache_ttl 清 ``*.zip``。
    """
    name = (
        f"{instance_type}_{instance_id}_backup_instance{instance_timestamp}"
        f"{'_lightweight' if lightweight else ''}.zip"
    )
    root = Path(settings.datasets_root)
    root.mkdir(parents=True, exist_ok=True)
    from uuid import uuid4
    return root / f"{uuid4().hex}_{name}"


# ---------------------------------------------------------------------------
# 序列化（对应 _BackupBase / _prepare_*_meta）
# ---------------------------------------------------------------------------


def _label_payload(label: Label, attributes: list[AttributeSpec]) -> dict:
    """``_prepare_label_meta`` + ``_prepare_attribute_meta`` 的白名单字段。"""
    return {
        "name": label.name,
        "color": label.color,
        "type": label.type,
        **({"sublabels":[_label_payload(x,x.attributes) for x in label.sublabels],
            "svg":skeleton.safe_svg(label.svg,label.sublabels,True),"flip_idx":label.flip_idx}
            if label.type=="skeleton" else {}),
        "attributes": [
            {
                "name": attr.name,
                "mutable": attr.mutable,
                "input_type": attr.input_type,
                "default_value": attr.default_value,
                "values": attr.values,
            }
            for attr in attributes
        ],
    }


async def _labels_payload(
    db: AsyncSession, *, project_id: int | None = None, task_id: int | None = None
) -> list[dict]:
    cond = Label.project_id == project_id if project_id is not None else Label.task_id == task_id
    labels = list(await db.scalars(select(Label).where(cond, Label.parent_id.is_(None)).order_by(Label.id)))
    if not labels:
        return []

    attrs = list(
        await db.scalars(
            select(AttributeSpec)
            .where(AttributeSpec.label_id.in_([label.id for label in labels]))
            .order_by(AttributeSpec.id)
        )
    )
    grouped: dict[int, list[AttributeSpec]] = {}
    for attr in attrs:
        grouped.setdefault(attr.label_id, []).append(attr)

    await skeleton.hydrate(db,labels)
    return [_label_payload(label, grouped.get(label.id, [])) for label in labels]


async def _task_labels(db: AsyncSession, task: Task) -> list[dict]:
    """任务可用的标签：``db_task.get_labels()`` 的等价物。

    上游任务的标签来自「项目标签 + 任务自己的标签」，本项目也允许任务在所属
    项目之外再挂标签，所以两处都取并按名字去重。
    """
    labels = await _labels_payload(db, task_id=task.id)
    if task.project_id:
        project_labels = await _labels_payload(db, project_id=task.project_id)
        seen = {item["name"] for item in labels}
        labels = project_labels + [item for item in labels if item["name"] not in seen]
    return labels


def _shape_payload(shape: LabeledShape, label_names: dict[int, str]) -> dict:
    """对应上游 ``_prepare_shapes`` 输出的字段集合。"""
    return {
        "type": shape.type,
        **({"elements":[_shape_payload(pt,label_names) for pt in shape.keypoints]} if shape.type=="skeleton" else {}),
        "occluded": shape.occluded,
        "outside": shape.outside,
        "z_order": shape.z_order,
        "rotation": shape.rotation,
        "points": list(shape.points or []),
        "label": label_names.get(shape.label_id, ""),
        "frame": shape.frame,
        "group": shape.group_id if shape.group_id is not None else 0,
        "source": shape.source,
        "attributes": [
            {"name": key, "value": value} for key, value in (shape.attributes or {}).items()
        ] if isinstance(shape.attributes, dict) else shape.attributes,
        "score": shape.score,
    }


def _tag_payload(tag: LabeledTag, label_names: dict[int, str]) -> dict:
    return {
        "label": label_names.get(tag.label_id, ""),
        "frame": tag.frame,
        "group": tag.group_id if tag.group_id is not None else 0,
        "source": tag.source,
        "attributes": [
            {"name": key, "value": value} for key, value in (tag.attributes or {}).items()
        ] if isinstance(tag.attributes,dict) else tag.attributes,
    }


# ---------------------------------------------------------------------------
# 导出
# ---------------------------------------------------------------------------


async def _task_archive_payload(db: AsyncSession, task: Task) -> tuple[dict, dict, list[Asset]]:
    """收集一个任务写进备份包的全部内容：(task.json, annotations.json, 媒体列表)。"""
    jobs = list(await db.scalars(select(Job).where(Job.task_id == task.id).order_by(Job.id)))
    assets = list(
        await db.scalars(select(Asset).where(Asset.task_id == task.id).order_by(Asset.frame))
    )
    labels = await _task_labels(db, task)

    label_cond = Label.task_id == task.id
    if task.project_id:
        label_cond = label_cond | (Label.project_id == task.project_id)
    label_names = {label.id: label.name for label in await db.scalars(select(Label).where(label_cond))}

    # 上游 ``serialize_segment_file_names``：只在检查 custom_segments 时给 job 补 files
    job_files: dict[int, list[str]] = {
        job.id: [asset.name for asset in assets if job.start_frame <= asset.frame <= job.stop_frame]
        for job in jobs
    }

    manifest = {
        "version": BACKUP_VERSION,
        # ``_prepare_task_meta`` 的白名单字段
        "name": task.name,
        "segment_size": task.segment_size,
        "overlap": task.overlap,
        "bug_tracker": task.bug_tracker,
        "status": task.status,
        "subset": task.subset,
        "labels": labels,
        # ``_prepare_data_meta`` 的白名单字段
        "data": {
            "chunk_size": task.data_chunk_size,
            "frame_filter": task.frame_filter,
            "use_cache": task.use_cache,
            "image_quality": task.image_quality,
            "start_frame": task.start_frame,
            "stop_frame": task.stop_frame,
            "sorting_method": task.sorting_method,
            "chunk_type": CHUNK_TYPE,
            "storage": "local",
            "deleted_frames": list(task.deleted_frames or []),
            "custom_segments": task.segment_size == 0,
        },
        "jobs": [
            {
                "start_frame": job.start_frame,
                "stop_frame": job.stop_frame,
                "stage": job.stage,
                # 上游 job 的 ``status`` 是派生字段（annotation/validation/completed），
                # 本项目 Job 只有一个 state（new/in progress/completed/rejected），
                # 两者都写，导入时优先用 state。
                "state": job.state,
                "status": job.state,
                "type": job.type,
                "files": job_files[job.id],
            }
            for job in jobs
        ],
    }

    annotations: dict[str, dict] = {}
    for index, job in enumerate(jobs):
        shapes = list(
            await db.scalars(
                select(LabeledShape)
                .where(LabeledShape.job_id == job.id)
                .order_by(LabeledShape.id)
            )
        )
        tags = list(
            await db.scalars(
                select(LabeledTag).where(LabeledTag.job_id == job.id).order_by(LabeledTag.id)
            )
        )
        annotations[str(index)] = {
            "version": 0,
            "tags": [_tag_payload(tag, label_names) for tag in tags],
            "shapes": [_shape_payload(shape, label_names) for shape in skeleton.grouped(shapes)],
        }

    return manifest, annotations, assets


def _write_task_archive(
    zf: zipfile.ZipFile,
    *,
    subdir: str,
    manifest: dict,
    annotations: dict,
    assets: list[Asset],
) -> int:
    """把任务写进 zip，返回实际写入的媒体文件数。"""
    frame_entries = [{"version": "1.1"}, {"type": "images"}]
    used: set[str] = set()
    written = 0
    for asset in assets:
        source = storage.resolve_path(asset.rel_path)
        if not source.is_file():
            continue  # 源图被人工清理过，跳过（与数据集导出一致）

        name = asset.name or f"frame_{asset.frame:06d}.jpg"
        if name in used:
            # 同任务内重名（极少见）：加帧号前缀保证 zip 内唯一，并把新名字回写进
            # manifest 的 files，导入时才不会张冠李戴。
            stem, dot, ext = name.rpartition(".")
            name = f"{asset.frame:06d}_{stem}.{ext}" if dot else f"{asset.frame:06d}_{name}"
            for job in manifest["jobs"]:
                job["files"] = [
                    name if (f == asset.name and job["start_frame"] <= asset.frame <= job["stop_frame"])
                    else f
                    for f in job["files"]
                ]
        used.add(name)
        suffix = PurePosixPath(name).suffix
        frame_entries.append({"name": name.removesuffix(suffix), "extension": suffix,
                              "width": asset.width, "height": asset.height})
        zf.write(source, arcname=f"{subdir}{DATA_DIRNAME}/{name}")
        written += 1

    zf.writestr(
        f"{subdir}{TASK_MANIFEST_FILENAME}",
        json.dumps(manifest, ensure_ascii=False, indent=2),
    )
    zf.writestr(
        f"{subdir}{ANNOTATIONS_FILENAME}",
        json.dumps(annotations, ensure_ascii=False, indent=2),
    )

    zf.writestr(f"{subdir}{DATA_DIRNAME}/{MEDIA_MANIFEST_FILENAME}",
                "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in frame_entries))
    return written


async def export_task(db: AsyncSession, task: Task, *, lightweight: bool = False) -> BackupResult:
    manifest, annotations, assets = await _task_archive_payload(db, task)
    assets=[SimpleNamespace(rel_path=a.rel_path,name=a.name,frame=a.frame,width=a.width,height=a.height) for a in assets]
    path = await offload(exports,backup_file_path,
        instance_type="task",
        instance_id=task.id,
        instance_timestamp=(task.updated_at or datetime.now(UTC)).timestamp(),
        lightweight=lightweight,
    )
    def pack():
        frames=0
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
            frames = _write_task_archive(
                zf, subdir="", manifest=manifest, annotations=annotations, assets=assets
            )

        return frames
    frames=await offload(exports,pack)

    return BackupResult(
        zip_path=path,
        name=path.name,
        frames=frames,
        shapes=sum(len(item["shapes"]) for item in annotations.values()),
        labels=[label["name"] for label in manifest["labels"]],
    )


async def export_project(
    db: AsyncSession, project: Project, *, lightweight: bool = False
) -> BackupResult:
    """``ProjectExporter.export_to``：项目元数据 + 每个任务一个 ``task_<idx>/`` 子目录。"""
    tasks = list(
        await db.scalars(select(Task).where(Task.project_id == project.id).order_by(Task.id))
    )

    project_manifest = {
        "version": BACKUP_VERSION,
        # ``_prepare_project_meta`` 的白名单字段
        "name": project.name,
        "bug_tracker": project.bug_tracker,
        "status": project.status,
        "labels": await _labels_payload(db, project_id=project.id),
    }

    path = await offload(exports,backup_file_path,
        instance_type="project",
        instance_id=project.id,
        instance_timestamp=(project.updated_at or datetime.now(UTC)).timestamp(),
        lightweight=lightweight,
    )

    frames = 0
    shapes = 0
    payloads = []
    for task in tasks:
        manifest, annotations, assets = await _task_archive_payload(db, task)
        payloads.append((manifest,annotations,[SimpleNamespace(rel_path=a.rel_path,name=a.name,frame=a.frame,width=a.width,height=a.height) for a in assets]))
        shapes += sum(len(item["shapes"]) for item in annotations.values())

    def pack():
        frames=0
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(
                PROJECT_MANIFEST_FILENAME,
                json.dumps(project_manifest, ensure_ascii=False, indent=2),
            )
            for index, (manifest, annotations, assets) in enumerate(payloads):
                frames += _write_task_archive(
                    zf,
                    subdir=TASK_DIRNAME_TEMPLATE.format(index) + "/",
                    manifest=manifest,
                    annotations=annotations,
                    assets=assets,
                )

        return frames
    frames=await offload(exports,pack)

    return BackupResult(
        zip_path=path,
        name=path.name,
        frames=frames,
        shapes=shapes,
        labels=[label["name"] for label in project_manifest["labels"]],
    )


# ---------------------------------------------------------------------------
# 导入
# ---------------------------------------------------------------------------

# 与 Label.type / LabeledShape.type 的 CHECK 约束保持一致，脏数据直接丢，别让整包失败
_LABEL_TYPES = {"any", "rectangle", "polygon", "polyline", "points", "ellipse", "mask", "tag", "skeleton"}
_SHAPE_TYPES = {"rectangle", "polygon", "polyline", "points", "ellipse", "mask", "skeleton"}
_SOURCES = {"manual", "auto", "semi-auto", "file", "consensus"}
_JOB_STAGES = {"annotation", "validation", "acceptance"}
_JOB_STATES = {"new", "in progress", "completed", "rejected"}


def _coerce(value: str | None, allowed: set[str], default: str) -> str:
    value = (value or "").strip()
    return value if value in allowed else default


def _read_json(zf: zipfile.ZipFile, path: str, *, required: bool) -> Any:
    """读 zip 内的 JSON。返回类型不固定：``annotations.json`` 上游写的是数组。"""
    try:
        raw = zf.read(path)
    except KeyError as exc:
        if not required:
            return {}
        raise BackupError("backup.missing_path", path=path) from exc
    try:
        return json.loads(raw.decode("utf-8"))
    except ValueError as exc:
        raise BackupError("backup.invalid_json", path=path) from exc


def _check_version(manifest: dict, *, filename: str) -> None:
    """``_ImporterBase._read_version``：只接受 V1。"""
    version = manifest.get("version")
    if version is None:
        raise BackupError("backup.missing_version", filename=filename)
    if str(version) != BACKUP_VERSION:
        raise BackupError("backup.unsupported_version", version=version, supported=BACKUP_VERSION)


def _natural_key(name: str) -> list:
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", name)]


def _media_names(zf: zipfile.ZipFile, subdir: str) -> list[str]:
    prefix = f"{subdir}{DATA_DIRNAME}/"
    return [
        name[len(prefix):]
        for name in zf.namelist()
        if name.startswith(prefix) and not name.endswith("/")
    ]


def _ordered_media_names(zf: zipfile.ZipFile, subdir: str, jobs: list[dict]) -> list[str]:
    """还原帧顺序：优先用 manifest 里 job 的 files（等价上游 job_file_mapping），
    再把 zip 里没被引用到的文件按自然序补在末尾。"""
    ordered: list[str] = []
    for job in jobs:
        for name in job.get("files") or []:
            if name not in ordered:
                ordered.append(name)
    for name in sorted(_media_names(zf, subdir), key=_natural_key):
        if name not in ordered:
            ordered.append(name)
    return ordered


async def _create_labels(
    db: AsyncSession,
    labels_payload: list[dict],
    *,
    project_id: int | None = None,
    task_id: int | None = None,
    reuse: dict[str, int] | None = None,
    allow_create: bool = True,
    skipped: list[str] | None = None,
) -> dict[str, int]:
    """``_ImporterBase._create_labels``：返回 ``{label 名: 新 id}``。

    项目导入时传 ``reuse``（项目标签映射）并关闭 ``allow_create``，
    与上游一样要求任务只能使用项目里已存在的标签。

    ``skeleton`` / ``cuboid`` 这两类标签上游可以建，本项目没有子标签表和三维支持，
    建出来只会变成 ``any`` 并让引用它的形状全部错位，所以直接跳过并记录说明。
    """
    name_map: dict[str, int] = dict(reuse or {})

    for item in labels_payload:
        name = str(item.get("name") or "").strip()
        if not name or name in name_map or not allow_create:
            continue

        raw_type = str(item.get("type") or "").strip() or "any"
        if raw_type in _UNSUPPORTED_LABEL_TYPES:
            if skipped is not None:
                skipped.append(f"标签「{name}」（{raw_type}，本系统不支持），已跳过")
            continue

        label = Label(
            project_id=project_id,
            task_id=task_id,
            name=name[:64],
            color=str(item.get("color") or "")[:8],
            type=_coerce(raw_type, _LABEL_TYPES, "any"),
        )
        db.add(label)
        await db.flush()

        for attr in item.get("attributes") or []:
            attr_name = str(attr.get("name") or "").strip()
            if not attr_name:
                continue
            db.add(
                AttributeSpec(
                    label_id=label.id,
                    name=attr_name[:64],
                    mutable=bool(attr.get("mutable", True)),
                    input_type=_coerce(
                        attr.get("input_type"),
                        {"checkbox", "radio", "number", "text", "select"},
                        "text",
                    ),
                    default_value=str(attr.get("default_value") or "")[:128],
                    # CVAT 导出里 values 可能是数组（DataSerializer 字段）或换行字符串，
                    # 统一按换行落库（与 AttributeOut / services/labels.py 一致）
                    values=normalize_attribute_values(attr.get("values"))[:4096],
                )
            )

        if label.type=="skeleton":
            await skeleton.define(db,label,item)
        name_map[name] = label.id

    return name_map


def _attributes_dict(payload: list[dict] | None) -> dict[str, str]:
    result: dict[str, str] = {}
    for item in payload or []:
        name = str(item.get("name") or "").strip()
        if name:
            result[name] = str(item.get("value") or "")
    return result


def _job_stage(item: dict) -> str:
    """作业阶段。上游备份里没有 ``stage``（被 ``_prepare_job_meta`` 裁掉了），
    只能从 ``status`` 保守推断：只有 validation 状态才进验收前的验证阶段。"""
    stage = str(item.get("stage") or "").strip()
    if stage in _JOB_STAGES:
        return stage
    return "validation" if str(item.get("status") or "").strip() == "validation" else "annotation"


def _job_state(item: dict, has_work: bool) -> str:
    """作业状态。

    本项目导出的备份里有 ``state``（new/in progress/...），直接用。
    上游的 ``status`` 是派生字段，取值 ``annotation`` / ``validation`` / ``completed``，
    与本项目的 ``state`` 值域不同，需要映射：completed 才算完成，其余按有没有标注
    区分「未开始」和「进行中」。
    """
    state = str(item.get("state") or "").strip()
    if state in _JOB_STATES:
        return state

    status = str(item.get("status") or "").strip()
    if status == "completed":
        return "completed"
    if status == "validation" or has_work:
        return "in progress"
    return "new"


def _annotation_payloads(annotations: Any) -> list[dict]:
    """``annotations.json`` 的容器有两种：本项目写对象（job 序号 → 数据），上游写数组。

    上游 ``_write_annotations`` 用 ``rapidjson.dump(generator, f)`` 流式写出，实测结果是
    ``[{"tags":..., "shapes":...}, {...}]``，顺序与 ``task.json`` 的 jobs 一致。
    """
    if isinstance(annotations, list):
        return [item if isinstance(item, dict) else {} for item in annotations]
    if isinstance(annotations, dict):
        keys = sorted(annotations, key=lambda key: int(key) if str(key).isdigit() else 0)
        return [annotations[key] if isinstance(annotations[key], dict) else {} for key in keys]
    if not annotations:
        return []
    raise BackupError("backup.annotations_unrecognized")


async def _import_annotations(
    db: AsyncSession,
    jobs: list[Job | None],
    payloads: list[dict],
    label_ids: dict[str, int],
    frames: int,
) -> tuple[int, list[str]]:
    """``TaskImporter._create_annotations`` 的简化版：按 job 顺序逐条落库。

    上游把每个 job 的 LabeledDataSerializer 数据整包 ``put_job_data`` 替换；本项目
    一个 job 的标注量有限，直接逐条 INSERT 即可。以下情况跳过该对象并记说明：
    标签名找不到（项目里没有该标签）、帧号越界（备份的 manifest 与标注帧数不一致）、
    视频轨道不支持。骨架子形状按子标签名称重建。

    ``jobs`` 与 ``payloads`` 都必须与 ``task.json`` 的 jobs 等长且顺序一致，
    GT 作业位置传 ``None`` 占位，避免与 annotations 数组错位。
    """
    count = 0
    skipped: list[str] = []

    for job, payload in zip(jobs, payloads, strict=False):
        if job is None:
            continue

        for track in payload.get("tracks") or []:
            if isinstance(track, dict):
                skipped.append(
                    f"视频轨道「{track.get('label') or ''}」（本系统只支持逐帧标注）"
                )

        for shape in payload.get("shapes") or []:
            label_name = str(shape.get("label") or "")
            label_id = label_ids.get(label_name)
            shape_type = _coerce(shape.get("type"), _SHAPE_TYPES, "")
            frame = int(shape.get("frame") or 0)
            if label_id is None or not shape_type:
                skipped.append(f"帧 {frame} 的 {shape_type or '未知类型'}（标签缺失）")
                continue
            if frame < 0 or (frames and frame >= frames):
                skipped.append(f"帧 {frame} 的 {shape_type}（超出 {frames} 帧范围）")
                continue
            if shape_type=="skeleton":
                parent=await db.get(Label,label_id)
                if parent.type!="skeleton":
                    raise BackupError("dataset.pose",name=label_name)
                await skeleton.hydrate(db,[parent])
                ids={pt.name:pt.id for pt in parent.sublabels}
                elements=[{**pt,"label_id":ids.get(pt.get("label")),"frame":frame,"id":None}
                          for pt in shape.get("elements",[])]
                from app.api.v1.annotations import _new_shape
                row=_new_shape(job.id,{**shape,"label_id":label_id,"frame":frame})
                db.add(row)
                await db.flush()
                await skeleton.set_elements(db,row,elements)
                count+=1
                continue

            group = shape.get("group")
            db.add(
                LabeledShape(
                    job_id=job.id,
                    label_id=label_id,
                    type=shape_type,
                    frame=frame,
                    group_id=int(group) if group else None,
                    source=_coerce(shape.get("source"), _SOURCES, "manual"),
                    points=list(shape.get("points") or []),
                    attributes=_attributes_dict(shape.get("attributes")),
                    occluded=bool(shape.get("occluded", False)),
                    outside=bool(shape.get("outside", False)),
                    z_order=int(shape.get("z_order") or 0),
                    rotation=float(shape.get("rotation") or 0),
                    score=float(shape.get("score") if shape.get("score") is not None else 1),
                )
            )
            count += 1

        for tag in payload.get("tags") or []:
            label_name = str(tag.get("label") or "")
            label_id = label_ids.get(label_name)
            frame = int(tag.get("frame") or 0)
            if label_id is None:
                skipped.append(f"帧 {frame} 的图级标签（标签缺失）")
                continue
            if frame < 0 or (frames and frame >= frames):
                skipped.append(f"帧 {frame} 的图级标签（超出 {frames} 帧范围）")
                continue

            group = tag.get("group")
            db.add(
                LabeledTag(
                    job_id=job.id,
                    label_id=label_id,
                    frame=frame,
                    group_id=int(group) if group else None,
                    source=_coerce(tag.get("source"), _SOURCES, "manual"),
                    attributes=_attributes_dict(tag.get("attributes")),
                )
            )
            count += 1

    return count, skipped



async def import_task(
    db: AsyncSession,
    *,
    owner_id: int,
    archive: Path,
    project_id: int | None = None,
    subdir: str = "",
    label_ids: dict[str, int] | None = None,
    allow_create_labels: bool = True,
) -> ImportResult:
    """``TaskImporter.import_task``：从 ``task.json + annotations.json + data/`` 还原任务。

    读取顺序照搬上游 ``_ImporterBase._import_task``：先按白名单裁剪 ``task.json`` 与
    ``data``，再定 segment_size（custom segments 走 ``_parse_segment_frames``，否则
    ``_calculate_segment_size``），然后建标签、落媒体、建作业、写标注。

    与上游唯一的实现差异在媒体这一步：上游把 ``data/`` 拷回 ``raw/`` 后重跑上传流程
    （重新生成 chunk 与索引），本项目没有 chunk 存储，改为按 ``data/manifest.jsonl``
    的顺序直接落成 ``Asset``。
    """
    with zipfile.ZipFile(archive) as zf:
        manifest = await offload(exports,_read_json,zf, f"{subdir}{TASK_MANIFEST_FILENAME}", required=True)
        _check_version(manifest, filename=f"{subdir}{TASK_MANIFEST_FILENAME}")

        annotations = await offload(exports,_read_json,zf, f"{subdir}{ANNOTATIONS_FILENAME}", required=False)
        jobs_payload: list[dict] = [
            job for job in (manifest.get("jobs") or []) if isinstance(job, dict)
        ]

        # ``_prepare_task_meta`` / ``_prepare_data_meta``：白名单之外的一律裁掉
        task_payload = _prepare_meta(_TASK_META_FIELDS, dict(manifest))
        data_payload = _prepare_meta(_DATA_META_FIELDS, dict(manifest.get("data") or {}))

        name = str(task_payload.get("name") or "imported task")
        chunk_type = str(data_payload.get("chunk_type") or "").lower()
        entries = await offload(exports,_manifest_entries,zf, subdir)
        pool, ignored = await offload(exports,_collect_media,zf, subdir)

        extensions = {str(entry.get("extension") or "").lower() for entry in entries}
        if chunk_type == "video" or extensions & _VIDEO_SUFFIXES:
            raise BackupError(
                "backup.video_unsupported",
                name=name,
                chunk_type=chunk_type or "video",
            )
        if ".pcd" in extensions:
            raise BackupError("backup.pointcloud_unsupported", name=name)

        plan, missing = _plan_media(
            entries, pool, _ordered_media_names(zf, subdir, jobs_payload)
        )
        if not plan:
            raise BackupError(
                "backup.no_importable_images",
                name=name,
                count=len(ignored) + len(missing),
            )

        # segment_size / overlap：本项目导出的备份带原始值；上游把它们裁掉了，按 jobs 反推
        custom_segments = bool(data_payload.get("custom_segments"))
        segment_size = 0
        overlap: int | None = None
        if manifest.get("segment_size") is not None:
            segment_size = int(manifest.get("segment_size") or 0)
            raw_overlap = manifest.get("overlap")
            overlap = int(raw_overlap) if raw_overlap not in (None, "") else None
        elif custom_segments and jobs_payload:
            # 自定义分段：只校验 files 与帧数是否对得上，帧顺序本身由 manifest 决定
            _parse_segment_frames(
                [job for job in jobs_payload if job.get("type", "annotation") == "annotation"]
            )
        elif jobs_payload:
            segment_size, computed_overlap = _calculate_segment_size(jobs_payload)
            overlap = computed_overlap or None

        task = Task(
            project_id=project_id,
            name=name[:256],
            owner_id=owner_id,
            subset=str(task_payload.get("subset") or "")[:64],
            status=_coerce(
                task_payload.get("status"),
                {"annotation", "validation", "completed"},
                "annotation",
            ),
            bug_tracker=str(task_payload.get("bug_tracker") or "")[:2000],
            image_quality=int(data_payload.get("image_quality") if data_payload.get("image_quality") is not None else 50),
            data_chunk_size=max(1, int(data_payload.get("chunk_size") or CHUNK_SIZE)),
            use_cache=data_payload.get("use_cache", True),
            sorting_method=_coerce(
                data_payload.get("sorting_method"),
                {"lexicographical", "natural", "predefined", "random"},
                "lexicographical",
            ),
            segment_size=segment_size,
            overlap=overlap,
        )
        db.add(task)
        await db.flush()

        skipped: list[str] = list(ignored)
        skipped.extend(f"{item}（manifest 里有、包里没有）" for item in missing)

        label_map = await _create_labels(
            db,
            task_payload.get("labels") or [],
            task_id=task.id if project_id is None else None,
            reuse=label_ids,
            allow_create=allow_create_labels,
            skipped=skipped,
        )

        await lock(db,"image-writers",shared=True,wait=True)
        landed=[]
        frames, media_skipped = await offload(exports,_land_media,landed,task.id,plan)
        await image_locks(db,[asset.sha256 for asset in landed])
        db.add_all(landed)
        skipped.extend(media_skipped)

    # 建作业：与 annotations 数组严格同序；GT 作业本系统表达不了，用 None 占位保持对齐
    payloads = _annotation_payloads(annotations)
    job_slots: list[Job | None] = []

    if jobs_payload:
        for index, item in enumerate(jobs_payload):
            if _coerce(item.get("type"), {"annotation", "ground_truth"}, "annotation") != "annotation":
                skipped.append(f"第 {index + 1} 个 GT 作业（需要帧列表，本系统暂不支持），已跳过")
                job_slots.append(None)
                continue

            start = max(int(item.get("start_frame") or 0), 0)
            stop = int(item.get("stop_frame") or 0)
            if frames:
                stop = min(stop, frames - 1)
                start = min(start, stop)

            payload = payloads[index] if index < len(payloads) else {}
            job = Job(
                task_id=task.id,
                start_frame=start,
                stop_frame=max(stop, 0),
                stage=_job_stage(item),
                state=_job_state(item, bool(payload.get("shapes") or payload.get("tags"))),
                type="annotation",
                assignee_id=None,
            )
            db.add(job)
            job_slots.append(job)
    else:
        job = Job(
            task_id=task.id,
            start_frame=0,
            stop_frame=max(frames - 1, 0),
            state=_job_state({}, bool(payloads)),
            assignee_id=None,
        )
        db.add(job)
        job_slots.append(job)

    await db.flush()

    shapes, shape_skipped = await _import_annotations(db, job_slots, payloads, label_map, frames)
    skipped.extend(shape_skipped)

    task.size = frames
    task.deleted_frames = sorted({i for i in data_payload.get("deleted_frames") or [] if isinstance(i, int) and 0 <= i < frames})
    task.start_frame = max(0, int(data_payload.get("start_frame") or 0))
    frame_filter = str(data_payload.get("frame_filter") or "")
    if frame_filter.startswith("step=") and frame_filter[5:].isdecimal() and 0 < int(frame_filter[5:]) < 10**9:
        task.frame_filter = frame_filter
    task.stop_frame = task.start_frame + max(frames - 1, 0) * int(task.frame_filter.removeprefix("step=") or 1)

    return ImportResult(
        target_type="task",
        target_id=task.id,
        name=task.name,
        frames=frames,
        shapes=shapes,
        labels=list(label_map.keys()),
        skipped=skipped,
    )


async def import_project(db: AsyncSession, *, owner_id: int, archive: Path) -> ImportResult:
    """``ProjectImporter.import_project``：项目元数据 + 每个 ``task_<n>/`` 子目录。"""
    skipped: list[str] = []
    with zipfile.ZipFile(archive) as zf:
        manifest = await offload(exports,_read_json,zf, PROJECT_MANIFEST_FILENAME, required=True)
        _check_version(manifest, filename=PROJECT_MANIFEST_FILENAME)

        project = Project(
            name=str(manifest.get("name") or "imported project")[:256],
            owner_id=owner_id,
            status=_coerce(manifest.get("status"), {"annotation", "validation", "completed"}, "annotation"),
            bug_tracker=str(manifest.get("bug_tracker") or "")[:2000],
        )
        db.add(project)
        await db.flush()

        project_labels = await _create_labels(
            db, manifest.get("labels") or [], project_id=project.id, skipped=skipped
        )

        # 上游项目备份还可能带标注指引（annotation_guide.md + assets/），本项目没有对应表
        if any(name.startswith(ANNOTATION_GUIDE_FILENAME) for name in zf.namelist()):
            skipped.append("项目标注指引（本系统不保存 annotation guide）")

        subdirs = sorted(
            {
                match.group(0)
                for name in zf.namelist()
                if (match := _TASK_SUBDIR_RE.match(name))
            },
            key=lambda subdir: int(re.search(r"\d+", subdir).group(0)),  # type: ignore[union-attr]
        )

    frames = 0
    shapes = 0
    for subdir in subdirs:
        result = await import_task(
            db,
            owner_id=owner_id,
            archive=archive,
            project_id=project.id,
            subdir=subdir,
            label_ids=project_labels,
            allow_create_labels=False,
        )
        frames += result.frames
        shapes += result.shapes
        skipped.extend(result.skipped)

    return ImportResult(
        target_type="project",
        target_id=project.id,
        name=project.name,
        frames=frames,
        shapes=shapes,
        labels=list(project_labels.keys()),
        skipped=skipped,
    )
