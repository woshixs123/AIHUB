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
"""

from __future__ import annotations

import io
import json
import re
import zipfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from PIL import Image
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.constants import CHUNK_SIZE, CHUNK_TYPE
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
from app.services import storage

# ``Version.V1``
BACKUP_VERSION = "1.0"

# ``_TaskBackupBase`` / ``_ProjectBackupBase`` 的文件名常量
TASK_MANIFEST_FILENAME = "task.json"
PROJECT_MANIFEST_FILENAME = "project.json"
ANNOTATIONS_FILENAME = "annotations.json"
DATA_DIRNAME = "data"
TASK_DIRNAME_TEMPLATE = "task_{}"

# 项目备份里任务子目录，例如 "task_0/"
_TASK_SUBDIR_RE = re.compile(r"^task_(\d+)/")


class BackupError(Exception):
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
    return root / name


# ---------------------------------------------------------------------------
# 序列化（对应 _BackupBase / _prepare_*_meta）
# ---------------------------------------------------------------------------


def _label_payload(label: Label, attributes: list[AttributeSpec]) -> dict:
    """``_prepare_label_meta`` + ``_prepare_attribute_meta`` 的白名单字段。"""
    return {
        "name": label.name,
        "color": label.color,
        "type": label.type,
        # 上游还带 svg / sublabels（skeleton 用），本项目没有 skeleton，省略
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
        ],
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
        ],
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
        "bug_tracker": task.bug_tracker,
        "status": task.status,
        "subset": task.subset,
        "labels": labels,
        # ``_prepare_data_meta`` 的白名单字段
        "data": {
            "chunk_size": CHUNK_SIZE,
            "image_quality": task.image_quality,
            "start_frame": task.start_frame,
            "stop_frame": task.stop_frame,
            "sorting_method": task.sorting_method,
            "chunk_type": CHUNK_TYPE,
            "storage": "local",
            "deleted_frames": [],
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
            "shapes": [_shape_payload(shape, label_names) for shape in shapes],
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
    zf.writestr(
        f"{subdir}{TASK_MANIFEST_FILENAME}",
        json.dumps(manifest, ensure_ascii=False, indent=2),
    )
    zf.writestr(
        f"{subdir}{ANNOTATIONS_FILENAME}",
        json.dumps(annotations, ensure_ascii=False, indent=2),
    )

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
        zf.write(source, arcname=f"{subdir}{DATA_DIRNAME}/{name}")
        written += 1

    return written


async def export_task(db: AsyncSession, task: Task, *, lightweight: bool = False) -> BackupResult:
    manifest, annotations, assets = await _task_archive_payload(db, task)
    path = backup_file_path(
        instance_type="task",
        instance_id=task.id,
        instance_timestamp=(task.updated_at or datetime.now(UTC)).timestamp(),
        lightweight=lightweight,
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        frames = _write_task_archive(
            zf, subdir="", manifest=manifest, annotations=annotations, assets=assets
        )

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

    path = backup_file_path(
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
        payloads.append((manifest, annotations, assets))
        shapes += sum(len(item["shapes"]) for item in annotations.values())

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
_LABEL_TYPES = {"any", "rectangle", "polygon", "polyline", "points", "ellipse", "mask", "tag"}
_SHAPE_TYPES = {"rectangle", "polygon", "polyline", "points", "ellipse", "mask"}
_SOURCES = {"manual", "auto", "semi-auto", "file", "consensus"}
_JOB_STAGES = {"annotation", "validation", "acceptance"}
_JOB_STATES = {"new", "in progress", "completed", "rejected"}


def _coerce(value: str | None, allowed: set[str], default: str) -> str:
    value = (value or "").strip()
    return value if value in allowed else default


def _read_json(zf: zipfile.ZipFile, path: str, *, required: bool) -> dict:
    try:
        raw = zf.read(path)
    except KeyError as exc:
        if not required:
            return {}
        raise BackupError(f"备份包里缺少 {path}，可能不是有效的备份文件") from exc
    try:
        return json.loads(raw.decode("utf-8"))
    except ValueError as exc:
        raise BackupError(f"{path} 不是合法 JSON") from exc


def _check_version(manifest: dict, *, filename: str) -> None:
    """``_ImporterBase._read_version``：只接受 V1。"""
    version = manifest.get("version")
    if version is None:
        raise BackupError(f"{filename} 缺少 version 字段，可能不是 CVAT/AIHUB 备份")
    if str(version) != BACKUP_VERSION:
        raise BackupError(f"不支持的备份版本 {version}（本系统仅支持 {BACKUP_VERSION}）")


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
) -> dict[str, int]:
    """``_ImporterBase._create_labels``：返回 ``{label 名: 新 id}``。

    项目导入时传 ``reuse``（项目标签映射）并关闭 ``allow_create``，
    与上游一样要求任务只能使用项目里已存在的标签。
    """
    name_map: dict[str, int] = dict(reuse or {})

    for item in labels_payload:
        name = str(item.get("name") or "").strip()
        if not name or name in name_map or not allow_create:
            continue

        label = Label(
            project_id=project_id,
            task_id=task_id,
            name=name[:64],
            color=str(item.get("color") or "")[:8],
            type=_coerce(item.get("type"), _LABEL_TYPES, "any"),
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
                    values=str(attr.get("values") or "")[:4096],
                )
            )

        name_map[name] = label.id

    return name_map


def _attributes_dict(payload: list[dict] | None) -> dict[str, str]:
    result: dict[str, str] = {}
    for item in payload or []:
        name = str(item.get("name") or "").strip()
        if name:
            result[name] = str(item.get("value") or "")
    return result


def _import_media(
    db: AsyncSession, task: Task, zf: zipfile.ZipFile, subdir: str, names: list[str]
) -> tuple[int, list[str]]:
    """把 ``data/`` 里的图片落进内容寻址存储并登记 Asset，返回 (帧数, 跳过列表)。"""
    frame = 0
    skipped: list[str] = []
    for name in names:
        try:
            data = zf.read(f"{subdir}{DATA_DIRNAME}/{name}")
        except KeyError:
            skipped.append(f"{name}（包内缺失）")
            continue
        try:
            image = Image.open(io.BytesIO(data))
            width, height = image.size
            ext = (image.format or "jpg").lower()
        except Exception:
            skipped.append(f"{name}（不是图片）")
            continue

        rel_path, sha256 = storage.save_image(data, ext)
        db.add(
            Asset(
                task_id=task.id,
                frame=frame,
                name=name,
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


def _import_annotations(
    db: AsyncSession,
    jobs: list[Job],
    annotations: dict,
    label_ids: dict[str, int],
) -> tuple[int, list[str]]:
    """``TaskImporter._create_annotations`` 的简化版：按 job 顺序逐条落库。

    上游走 ``dm.task.put_job_data`` 的整包替换，本项目一个 job 的标注量有限，
    直接逐条 INSERT 即可；label 名字找不到（项目里没有该标签）时跳过该对象。
    """
    count = 0
    skipped: list[str] = []

    keys = sorted(annotations.keys(), key=lambda key: int(key) if str(key).isdigit() else 0)

    for job, key in zip(jobs, keys, strict=False):
        payload = annotations.get(key) or {}

        for shape in payload.get("shapes") or []:
            label_name = str(shape.get("label") or "")
            label_id = label_ids.get(label_name)
            shape_type = _coerce(shape.get("type"), _SHAPE_TYPES, "")
            if label_id is None or not shape_type:
                skipped.append(f"帧 {shape.get('frame')} 的 {shape_type or '未知类型'}（标签缺失）")
                continue
            group = shape.get("group")
            db.add(
                LabeledShape(
                    job_id=job.id,
                    label_id=label_id,
                    type=shape_type,
                    frame=int(shape.get("frame") or 0),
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
            if label_id is None:
                skipped.append(f"帧 {tag.get('frame')} 的图级标签（标签缺失）")
                continue
            group = tag.get("group")
            db.add(
                LabeledTag(
                    job_id=job.id,
                    label_id=label_id,
                    frame=int(tag.get("frame") or 0),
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
    """``TaskImporter.import_task``：从 ``task.json + annotations.json + data/`` 还原任务。"""
    with zipfile.ZipFile(archive) as zf:
        manifest = _read_json(zf, f"{subdir}{TASK_MANIFEST_FILENAME}", required=True)
        _check_version(manifest, filename=f"{subdir}{TASK_MANIFEST_FILENAME}")

        annotations = _read_json(zf, f"{subdir}{ANNOTATIONS_FILENAME}", required=False)
        jobs_payload: list[dict] = manifest.get("jobs") or []
        data_payload: dict = manifest.get("data") or {}

        names = _ordered_media_names(zf, subdir, jobs_payload)

        task = Task(
            project_id=project_id,
            name=str(manifest.get("name") or "imported task")[:256],
            owner_id=owner_id,
            subset=str(manifest.get("subset") or "")[:64],
            status=_coerce(manifest.get("status"), {"annotation", "validation", "completed"}, "annotation"),
            bug_tracker=str(manifest.get("bug_tracker") or "")[:2000],
            image_quality=int(data_payload.get("image_quality") or 50),
            sorting_method=_coerce(
                data_payload.get("sorting_method"),
                {"lexicographical", "natural", "predefined", "random"},
                "lexicographical",
            ),
            segment_size=int(manifest.get("segment_size") or 0),
            overlap=manifest.get("overlap"),
        )
        db.add(task)
        await db.flush()

        label_map = await _create_labels(
            db,
            manifest.get("labels") or [],
            task_id=task.id if project_id is None else None,
            reuse=label_ids,
            allow_create=allow_create_labels,
        )

        frames, skipped = _import_media(db, task, zf, subdir, names)

    # 建作业：按备份里的 jobs 恢复阶段/状态；没有 jobs 字段就建一个覆盖全部帧的作业
    if jobs_payload:
        for item in jobs_payload:
            start = max(int(item.get("start_frame") or 0), 0)
            stop = int(item.get("stop_frame") or 0)
            if frames:
                stop = min(stop, frames - 1)
                start = min(start, stop)
            db.add(
                Job(
                    task_id=task.id,
                    start_frame=start,
                    stop_frame=max(stop, 0),
                    stage=_coerce(item.get("stage"), _JOB_STAGES, "annotation"),
                    # 上游导入后 stage/state 由 initialize_task 按默认值重建；
                    # 本项目直接把备份里的值写回，避免还原后作业阶段丢失。
                    state=_coerce(item.get("state") or item.get("status"), _JOB_STATES, "new"),
                    type=_coerce(item.get("type"), {"annotation", "ground_truth"}, "annotation"),
                    assignee_id=None,
                )
            )
    else:
        db.add(
            Job(
                task_id=task.id,
                start_frame=0,
                stop_frame=max(frames - 1, 0),
                assignee_id=None,
            )
        )

    await db.flush()
    created_jobs = list(
        await db.scalars(select(Job).where(Job.task_id == task.id).order_by(Job.id))
    )

    shapes, shape_skipped = _import_annotations(db, created_jobs, annotations, label_map)
    skipped.extend(shape_skipped)

    task.size = frames
    task.start_frame = 0
    task.stop_frame = max(frames - 1, 0)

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
    with zipfile.ZipFile(archive) as zf:
        manifest = _read_json(zf, PROJECT_MANIFEST_FILENAME, required=True)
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
            db, manifest.get("labels") or [], project_id=project.id
        )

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
    skipped: list[str] = []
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
