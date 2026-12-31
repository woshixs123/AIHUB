"""自动标注服务：用训练产物 / 导入的 ONNX 给任务里所有帧打框。

对外的协议是 CVAT 的 serverless 契约（/api/lambda/*），前端那套「自动标注」
弹窗、模型列表、标签映射表可以原样复用；但真正干活的是本机的 Ultralytics，
不需要 Nuclio / OpenFaaS。

执行方式：在 API 进程里以 asyncio 任务跑，重活（模型加载、单帧推理）丢到
线程池，数据库写入留在事件循环上。进度写进 requests 表，前端轮询状态。
"""

from __future__ import annotations

import asyncio
import heapq
import json
import logging
import re
import time
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.i18n import api_error, translate
from app.db.base import async_session_factory as session
from app.models import (
    AnnotationSnapshot,
    Job,
    Label,
    LabeledShape,
    LabeledTag,
    Model,
    Request,
    Task,
    User,
)
from app.models.asset import Asset
from app.services import sam, storage, workers
from app.services.access import get_visible_task
from app.services.yolo import _frame_rows, _resolve_scope
from app.services.yolo_outputs import output_type, predict_frame
from app.services.yolo_runtime import InferenceError, Weights, runtime, wake_training

# 交互器（SAM）在模型页 / 自动标注弹窗里显示的说明，与 CVAT 托管版
# app.cvat.ai/models 上那张 Segment Anything 2.0 卡片逐字一致。
# CVAT 官方这套分割模型底层用 Meta 的 SAM 2.1（默认 sam2.1-hiera-tiny），
# 卡片名沿用产品线叫法 "Segment Anything 2.0"。
SAM_INTERACTOR_DESCRIPTION = "Interactive object segmentation with Segment-Anything 2.0"


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-") or "model"


def function_id(model: Model) -> str:
    return f"{_slug(model.name)}-{model.id}"


def parse_function_id(value: str) -> int | None:
    """function id 形如 yolo11n-person-7，末尾那段就是 models 表主键。"""
    tail = value.rsplit("-", 1)[-1]
    return int(tail) if tail.isdigit() else None


def _labels_v2(model: Model) -> list[dict]:
    label_type = output_type((model.metrics or {}).get("task"))
    if label_type=="skeleton":
        from app.services.skeleton import template
        result=[]
        for i,name in enumerate(model.labels or []):
            names=(model.metrics.get("keypoints") or {}).get(str(i))
            if not names:
                raise InferenceError("inference.unsupported")
            result.append(dict(name=name,type="skeleton",attributes=[],svg=template(names),
                sublabels=[dict(name=x,type="points",attributes=[]) for x in names]))
        return result
    return [{"name": name, "type": label_type, "attributes": []} for name in (model.labels or [])]


async def ensure_metadata(model):
    if model.kind == "interactor":
        return
    metrics = model.metrics or {}
    task = metrics.get("task")
    onnx = Path(model.weights_ref).suffix.lower() == ".onnx"
    if not task or (onnx and metrics.get("onnx_metadata_version") != 1):
        from app.api.v1.models_api import _inspect_weights

        try:
            _, _, labels, _, task = await asyncio.to_thread(_inspect_weights, model.weights_ref)
        except Exception as exc:
            raise InferenceError("inference.unsupported") from exc
        model.metrics = {**metrics, "task": task, **({"onnx_metadata_version": 1} if onnx else {})}
        model.labels = labels
    output_type(task)
    if task=="pose" and not model.metrics.get("keypoints"):
        from app.services.yolo_outputs import pose_metadata
        try:
            points=await asyncio.to_thread(pose_metadata,model.weights_ref,model.labels)
            model.metrics={**model.metrics,"keypoints":points}
        except Exception as exc:
            raise InferenceError("inference.unsupported") from exc


def model_to_function(model: Model, owner_name: str = "") -> dict:
    """序列化成 cvat-core 的 MLModel 需要的结构。

    kind 决定标注页把它放进「检测器」还是「交互器」页签；交互器（SAM）必须是
    version 2（前端低于 2 会提示 API 过时），且带 startswith_box_optional，
    这样「先拖个框、再补点」和「只拖框不点」都能用。
    """
    kind = getattr(model, "kind", None) or "detector"
    is_interactor = kind == "interactor"
    system = (model.source or "") == "builtin"
    return {
        "id": function_id(model),
        "name": model.name,
        "kind": kind,
        # 检测器不再编「本地 YOLO 模型（best.pt）」这种占位描述——那句既没用又把
        # 文件名漏给了用户。模型详情页现在只显示名字、型号标签和 labels。
        "description": translate("inference.interactor_description") if is_interactor else "",
        "version": 2 if is_interactor else 1,
        "labels_v2": [] if is_interactor else _labels_v2(model),
        # 模型页卡片上的型号标签（yolo11n-seg / sam2.1_t）。空串时前端退回 provider。
        "family": getattr(model, "family", "") or "",
        "supported_shape_types": ["mask"]
        if is_interactor
        else [output_type(model.metrics.get("task"))],
        "help_message": (translate("inference.interactor_help") if is_interactor else ""),
        "animated_gif": "",
        "min_pos_points": 0,
        "min_neg_points": 0,
        "startswith_box": False,
        "startswith_box_optional": is_interactor,
        # 卡片第一个标签：系统自带 → AIHUB；用户上传 → 上传者用户名。
        # 与 /api/models 的 _model_json 同一口径（模型页读的是这个接口）。
        "provider": "AIHUB" if system else (owner_name or "AIHUB"),
        # 系统自带模型（source='builtin'）：模型页据此隐藏「删除」入口。
        # 与 /api/models 的 _model_json 同源判定，避免两处口径不一致。
        "is_system": system,
        # CVAT 的形状：`owner.username`。内置模型仍是 null（不虚构 system 账号），
        # 弹窗里因而不显示 “Created by … / Added …”，与官方卡片一致。
        "owner": {"username": owner_name} if owner_name else None,
        "created_date": model.created_at.isoformat() if model.created_at else None,
        "updated_date": model.updated_at.isoformat() if model.updated_at else None,
    }


async def list_functions(db: AsyncSession, user: User) -> list[dict]:
    """可用的推理函数 = 已就绪且权重文件还在的模型。

    AIHUB 不注册 tracker 函数：跟踪在浏览器里用 opencv.js 的 TrackerMIL 跑
    （CVAT 的做法，CPU、逐帧、无需服务端权重），所以模型页只列真正的模型。
    """
    stmt = select(Model).where(Model.status == "ready")
    if user.role != "superuser":
        stmt = stmt.where((Model.owner_id == user.id) | (Model.owner_id.is_(None)))
    models = list(await db.scalars(stmt.order_by(Model.id)))
    ready = [m for m in models if m.weights_ref and Path(m.weights_ref).is_file()]

    for model in ready:
        if (getattr(model, "kind", None) or "detector") != "interactor":
            continue
        schedule_sam_warmup(model.weights_ref)

    owner_ids = {m.owner_id for m in ready if m.owner_id}
    owners: dict[int, str] = {}
    if owner_ids:
        rows = await db.scalars(select(User).where(User.id.in_(owner_ids)))
        owners = {u.id: u.username for u in rows}

    result = []
    for m in ready:
        try:
            await ensure_metadata(m)
            result.append(model_to_function(m, owners.get(m.owner_id or 0, "")))
        except InferenceError:
            logger.warning("Unsupported YOLO model %d", m.id)
    if db.dirty:
        await db.commit()
    return result


_SAM_WARMED: set[str] = set()
_SAM_WARMING: dict[str, asyncio.Task] = {}
logger = logging.getLogger(__name__)


def schedule_sam_warmup(weights: str) -> None:
    key = sam.weights_key(weights)
    if key not in _SAM_WARMED and key not in _SAM_WARMING:
        _SAM_WARMING[key] = asyncio.create_task(_warm_sam(key))


async def _warm_sam(weights: str) -> None:
    started = time.monotonic()
    try:
        if not Path(weights).is_file():
            raise FileNotFoundError(weights)
        engine = await workers.sam_workers.run(weights, sam.engine_for, weights)
        _SAM_WARMED.add(weights)
        logger.info(
            "SAM ready: %s on %s in %.2fs",
            Path(weights).name,
            engine.device,
            time.monotonic() - started,
        )
    except Exception:
        _SAM_WARMED.discard(weights)
        logger.exception("SAM warmup failed for %s, will retry on demand", weights)
    finally:
        _SAM_WARMING.pop(weights, None)


async def shutdown_sam() -> None:
    tasks = list(_SAM_WARMING.values())
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    _SAM_WARMING.clear()
    _SAM_WARMED.clear()
    await workers.sam_workers.shutdown()
    workers.sam_workers = workers.SamWorkers()


async def resolve_function(
    db: AsyncSession, fun_id: str, user: User, *, persist_metadata: bool = False
) -> Model:
    model_pk = parse_function_id(fun_id)
    if model_pk is None:
        raise InferenceError("inference.unknown_model", model_id=fun_id)
    model = await db.get(Model, model_pk, populate_existing=True)
    if (
        model is None
        or (user.role != "superuser" and model.owner_id not in (None, user.id))
        or model.status != "ready"
        or not Path(model.weights_ref or "").is_file()
    ):
        raise InferenceError("inference.model_missing")
    await ensure_metadata(model)
    # Only the initial HTTP lookup owns its transaction. Batch snapshots must
    # never commit here, even when resolving legacy models.
    if persist_metadata and model in db.dirty:
        await db.commit()
        await db.refresh(model)
    return model


def request_to_json(item: Request, task_id: int | None = None) -> dict:
    """对齐 SerializedFunctionRequest：前端按 status/progress/function 展示进度。"""
    meta = item.output_path and item.output_path or ""
    return {
        "id": str(item.id),
        "status": item.status,
        "cancel_requested": bool(item.cancel_requested_at),
        "enqueued": item.created_at.isoformat() if item.created_at else None,
        "started": item.started_at.isoformat() if getattr(item, "started_at", None) else None,
        "ended": item.ended_at.isoformat() if getattr(item, "ended_at", None) else None,
        "exc_info": item.message if item.status == "failed" else "",
        "message": item.message,
        "progress": round(float(item.progress or 0) * 100, 1),
        "function": {"id": meta, "task": task_id if task_id is not None else item.target_id},
    }


async def _collect_frames(db: AsyncSession, task: Task) -> list[dict]:
    tasks, jobs, _ = await _resolve_scope(db, "task", task.id)
    rows = await _frame_rows(db, tasks, jobs)
    return rows


def threshold(value):
    if value is None or value == "":
        return 0.5
    try:
        number = float(value)
    except (ValueError, TypeError, OverflowError):
        raise InferenceError("inference.threshold") from None
    if isinstance(value, bool) or not 0 <= number <= 1:
        raise InferenceError("inference.threshold")
    return number


async def _label_map(db, task, mapping, model, polygons=False):
    labels = list(
        await db.scalars(select(Label).where(Label.task_id == task.id, Label.parent_id.is_(None)))
    )
    if not labels and task.project_id:
        labels = list(
            await db.scalars(
                select(Label).where(Label.project_id == task.project_id, Label.parent_id.is_(None))
            )
        )
    by_name = {label.name: label for label in labels}
    out = {}
    if mapping is not None and not isinstance(mapping, dict):
        raise InferenceError("inference.no_label_match")
    names = set(model.labels or [])
    kind = output_type(model.metrics.get("task"))
    if kind == "mask" and polygons:
        kind = "polygon"
    for name in names if mapping is None else mapping:
        entry = {"name": name} if mapping is None else mapping[name]
        target = entry.get("name") if isinstance(entry, dict) else None
        label = by_name.get(target) if isinstance(target, str) else None
        if kind=="skeleton" and name in names and label and label.type=="skeleton":
            from app.services.skeleton import hydrate
            await hydrate(db,[label])
            source=next(x for x in _labels_v2(model) if x["name"]==name)
            lookup={x.name:x.id for x in label.sublabels}
            sub=entry.get("sublabels") or {}
            if not isinstance(sub,dict):
                raise InferenceError("inference.invalid_mapping",label=name)
            ids=[]
            for pt in source["sublabels"]:
                key=pt["name"]
                mapped_point=sub.get(key,{} if sub else {"name":key})
                if not isinstance(mapped_point,dict) or mapped_point.get("name") not in lookup:
                    raise InferenceError("inference.invalid_mapping",label=key)
                ids.append(lookup[mapped_point["name"]])
            if set(ids)!=set(lookup.values()) or len(ids)!=len(lookup):
                raise InferenceError("inference.invalid_mapping",label=name)
            out[name]=(label.id,tuple(ids))
        elif kind!="skeleton" and name in names and label and label.type in ("any", kind):
            out[name] = label.id
        elif mapping is not None:
            raise InferenceError("inference.invalid_mapping", label=name)
    return out


def mapped(detections, labels, frame, task=None, polygons=False):
    expected = output_type(task) if task else None
    if expected == "mask" and polygons:
        expected = "polygon"
    for det in detections:
        label = labels.get(det["label_name"])
        if label is None:
            continue
        if expected and det["type"] != expected:
            raise InferenceError("inference.invalid_mapping", label=det["label_name"])
        record = dict(frame=frame, label_id=label, source="auto", attributes=[])
        if det["type"] != "tag":
            record.update(
                type=det["type"],
                points=det["points"],
                rotation=det["rotation"],
                occluded=det.get("occluded", False),
                outside=False,
                z_order=0,
                score=det["confidence"],
            )
        if det["type"]=="skeleton":
            record["label_id"],ids=label
            if len(det.get("elements",[]))!=len(ids):
                raise InferenceError("inference.invalid_mapping",label=det["label_name"])
            record["elements"]=[dict(**pt,type="points",label_id=lid,frame=frame,attributes=[],source="auto")
                                for pt,lid in zip(det["elements"],ids,strict=True)]
        yield record


@dataclass(frozen=True)
class Batch:
    id: int
    task: int
    user: int
    weights: Weights
    labels: dict
    mapping: dict | None
    threshold: float
    cleanup: bool
    polygons: bool
    revisions: tuple
    roi: tuple | None = None


async def _job_revisions(db, task_id):
    rows = await db.execute(
        select(Job.id, Job.start_frame, Job.stop_frame, AnnotationSnapshot.version)
        .outerjoin(AnnotationSnapshot, AnnotationSnapshot.job_id == Job.id)
        .where(Job.task_id == task_id)
        .order_by(Job.id)
    )
    return tuple(tuple(row) for row in rows)


def checked_roi(value, frame, width, height, task=None, cleanup=False):
    from app.services.roi import validate

    if value is None:
        return None
    if cleanup or task == "classify":
        raise InferenceError("inference.roi_conflict")
    try:
        return validate(value, width, height)
    except ValueError as exc:
        raise InferenceError("inference.invalid_roi", frame=frame) from exc


async def start_annotation(
    db, user, *, task_id, fun_id, mapping, threshold, cleanup, polygons=False, roi=None
):
    async with runtime.admission:
        await runtime.refresh(db)
        runtime.check()
        task = await get_visible_task(task_id, db, user)
        model = await resolve_function(db, fun_id, user)
        if model.kind == "interactor" or model.id in runtime.deleting:
            raise InferenceError("inference.unsupported")
        if await db.scalar(
            select(Request.id).where(
                Request.action == "autoannotate",
                Request.target_id == task_id,
                Request.status.in_(("queued", "started")),
            )
        ):
            raise InferenceError("inference.busy")
        labels = await _label_map(db, task, mapping, model, polygons)
        if not labels:
            raise InferenceError("inference.no_label_match")
        key = Weights.of(model)
        revisions = await _job_revisions(db, task_id)
        if roi is not None:
            probe = Batch(0, task_id, user.id, key, labels, mapping, threshold, cleanup, polygons, revisions, roi)
            await _snapshot(db, probe)
            roi = tuple(roi)
        item = Request(
            owner_id=user.id,
            action="autoannotate",
            target_type="task",
            target_id=task_id,
            subresource="annotations",
            status="queued",
            message=translate("inference.queued", name=model.name),
            output_path=function_id(model),
        )
        db.add(item)
        await db.commit()
        job = Batch(
            item.id, task_id, user.id, key, labels, mapping, threshold, cleanup, polygons, revisions, roi
        )
        runtime.tasks[item.id] = asyncio.create_task(_run_annotation(job))
        runtime.tasks[item.id].add_done_callback(lambda _: runtime.tasks.pop(job.id, None))
        return item


async def cancel(db, user, ident):
    from app.core import request_ttl

    item = await db.scalar(
        select(Request)
        .where(Request.id == ident)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if (
        not item
        or item.action != "autoannotate"
        or user.role != "superuser"
        and user.id != item.owner_id
        or request_ttl.is_expired(item.action, item.status, item.ended_at)
    ):
        raise api_error(404, "request.not_found")
    if item.status in ("finished", "failed"):
        raise api_error(409, "inference.ended")
    if item.status == "canceled" or item.cancel_requested_at:
        return
    item.cancel_requested_at = datetime.now(UTC)
    item.message = translate("inference.canceling")
    queued = item.status == "queued"
    if queued:
        item.status = "canceled"
        item.ended_at = item.cancel_requested_at
        item.message = translate("request.cancelled")
    await db.commit()
    if runtime.active == ident:
        runtime.canceling = ident
        if runtime.batch:
            runtime.fail(runtime.batch, "inference.canceling")
    elif queued and ident in runtime.tasks:
        runtime.tasks[ident].cancel()
    wake_training()


async def recover():
    async with session.begin() as db:
        for canceled in (True, False):
            await db.execute(
                update(Request)
                .where(
                    Request.action == "autoannotate",
                    Request.status.in_(("queued", "started")),
                    Request.cancel_requested_at.is_not(None) == canceled,
                )
                .values(
                    status="canceled" if canceled else "failed",
                    ended_at=datetime.now(UTC),
                    message=translate("request.cancelled" if canceled else "inference.interrupted"),
                )
            )
        await runtime.refresh(db)


async def _snapshot(db, b, *, final=False):
    user = await db.get(User, b.user)
    if not user or not user.is_active:
        raise InferenceError("inference.conflict")
    if final:
        await db.execute(select(Task.id).where(Task.id == b.task).with_for_update())
        await db.execute(
            select(Model.id).where(Model.id == b.weights.id).with_for_update(read=True)
        )
        await db.execute(
            select(Label.id)
            .where(Label.id.in_([i for v in b.labels.values() for i in ([v[0], *v[1]] if isinstance(v,tuple) else [v])]))
            .order_by(Label.id)
            .with_for_update(read=True)
        )
        await db.execute(
            select(Asset.id)
            .where(Asset.task_id == b.task)
            .order_by(Asset.id)
            .with_for_update(read=True)
        )
    task = await get_visible_task(b.task, db, user)
    model = await resolve_function(db, str(b.weights.id), user)
    if (
        Weights.of(model) != b.weights
        or await _label_map(db, task, b.mapping, model, b.polygons) != b.labels
    ):
        raise InferenceError("inference.conflict")
    if final:
        await db.execute(
            select(Job.id).where(Job.task_id == b.task).order_by(Job.id).with_for_update()
        )
    if await _job_revisions(db, b.task) != b.revisions:
        raise InferenceError("inference.conflict")
    assets = await db.execute(
        select(Asset.frame, Asset.rel_path, Asset.sha256, Asset.width, Asset.height)
        .where(Asset.task_id == b.task)
        .order_by(Asset.frame)
    )
    deleted = set(task.deleted_frames or [])
    frames = []
    # Sweep sorted intervals once. Overlapping jobs share one inference per frame.
    intervals = sorted((start, end, jid) for jid, start, end, _ in b.revisions)
    cursor = 0
    active = {}
    ends = []
    for frame, path, sha, width, height in assets:
        if frame in deleted:
            continue
        while cursor < len(intervals) and intervals[cursor][0] <= frame:
            _, end, jid = intervals[cursor]
            active[jid] = None
            heapq.heappush(ends, (end, jid))
            cursor += 1
        while ends and ends[0][0] < frame:
            del active[heapq.heappop(ends)[1]]
        if active:
            checked_roi(b.roi, frame, width, height, b.weights.task, b.cleanup)
            frames.append((frame, path, sha, tuple(active)))
    expected = 0
    covered = -1
    removed = sorted(deleted)
    for start, end, _ in intervals:
        first = max(covered + 1, start)
        if first <= end:
            skipped = bisect_right(removed, end) - bisect_left(removed, first)
            expected += end - first + 1 - skipped
            covered = end
    if len(frames) != expected:
        raise InferenceError("lambda.image_missing")
    if not frames:
        raise InferenceError("inference.no_frames")
    return (
        frames,
        task.size,
        task.project_id,
        deleted,
    )


async def _request(db, ident, lock=False):
    item = await db.get(Request, ident, with_for_update=lock)
    if not item or item.cancel_requested_at or item.status not in ("started", "queued"):
        raise InferenceError("inference.canceling")
    return item


async def _commit(b, snapshot, buffer, made):
    from app.api.v1.annotations import _bump_version

    async with session.begin() as db:
        item = await _request(db, b.id, True)
        if item.status != "started" or await _snapshot(db, b, final=True) != snapshot:
            raise InferenceError("inference.conflict")
        frames = snapshot[0]
        changed = set()
        existing = set()
        nums = [f[0] for f in frames]
        for jid, first, last, _ in b.revisions:
            if not b.cleanup and b.weights.task != "classify":
                continue
            stop = bisect_right(nums, last)
            for start in range(bisect_left(nums, first), stop, 2000):
                chunk = nums[start : min(stop, start + 2000)]
                if b.cleanup:
                    for table in (LabeledShape, LabeledTag):
                        res = await db.execute(
                            delete(table).where(table.job_id == jid, table.frame.in_(chunk))
                        )
                        if res.rowcount:
                            changed.add(jid)
                else:
                    existing.update(
                        (
                            await db.execute(
                                select(
                                    LabeledTag.job_id, LabeledTag.frame, LabeledTag.label_id
                                ).where(LabeledTag.job_id == jid, LabeledTag.frame.in_(chunk))
                            )
                        ).all()
                    )
        pending = {LabeledTag: [], LabeledShape: []}
        for data, (_, _, _, ids) in zip(buffer, frames, strict=True):
            for record in json.loads(data):
                for jid in ids:
                    table = LabeledShape if "type" in record else LabeledTag
                    if table is LabeledTag:
                        key = (jid, record["frame"], record["label_id"])
                        if key in existing:
                            continue
                        existing.add(key)
                    changed.add(jid)
                    if record.get("type")=="skeleton":
                        from app.api.v1.annotations import _new_shape
                        from app.services.skeleton import set_elements
                        parent=_new_shape(jid,record)
                        db.add(parent)
                        await db.flush()
                        await set_elements(db,parent,record["elements"])
                        continue
                    pending[table].append(dict(record, job_id=jid, group_id=0))
                    if len(pending[table]) >= 256:
                        await db.execute(insert(table), pending[table])
                        pending[table].clear()
        for table, rows in pending.items():
            if rows:
                await db.execute(insert(table), rows)
        for jid in sorted(changed):
            await _bump_version(db, jid)
        item.status = "finished"
        item.progress = 1
        item.ended_at = datetime.now(UTC)
        item.message = translate("inference.finished", frames=len(frames), shapes=made)


async def _execute(b):
    async with session() as db:
        snapshot = await _snapshot(db, b)
    buffer = []
    total = len(snapshot[0])
    size = made = 0
    for i, (frame, path, _, _) in enumerate(snapshot[0], 1):
        async with session() as db:
            await _request(db, b.id)
        path = storage.resolve_path(path)
        if not path.is_file():
            raise InferenceError("lambda.image_missing")
        work = runtime.submit(
            b.weights, predict_frame, str(path), b.threshold, b.polygons, *((b.roi,) if b.roi else ()), batch=True
        )
        detections = await runtime.wait(work)
        async with session() as db:
            await _request(db, b.id)
        records = list(mapped(detections, b.labels, frame, b.weights.task, b.polygons))
        data = json.dumps(records, allow_nan=False, separators=(",", ":")).encode()
        size += len(data)
        if size > settings.yolo_results_mib * 1024**2:
            raise InferenceError("inference.limit")
        buffer.append(data)
        made += len(records)
        del work, detections, records
        async with session.begin() as db:
            item = await _request(db, b.id, True)
            item.progress = min(i / total, 0.99)
            item.message = translate("inference.progress_message", done=i, total=total, made=made)
    logger.info("YOLO batch=%s buffered=%s bytes", b.id, size)
    await _commit(b, snapshot, buffer, made)


async def _finish_error(ident, error):
    async with session.begin() as db:
        item = await db.get(Request, ident, with_for_update=True)
        if item and item.status in ("started", "queued"):
            item.status = "canceled" if item.cancel_requested_at else "failed"
            item.message = (
                translate("request.cancelled")
                if item.cancel_requested_at
                else translate("inference.failed", error=error)
            )
            item.ended_at = datetime.now(UTC)


async def _run_annotation(b):
    try:
        async with runtime.batches:
            try:
                while True:
                    await runtime.available.wait()
                    # Acquire a connection first, just like the authenticated HTTP routes.
                    # Waiting for the pool under admission can deadlock with queued callers.
                    async with session() as db:
                        await db.connection()
                        async with runtime.admission:
                            await runtime.refresh(db)
                            if runtime.blocked:
                                continue
                            item = await _request(db, b.id, True)
                            item.status = "started"
                            item.started_at = datetime.now(UTC)
                            item.message = translate("inference.preparing")
                            await db.commit()
                            runtime.active = b.id
                    break
                await _execute(b)
            except Exception as exc:
                if not isinstance(exc, InferenceError) or exc.key != "inference.canceling":
                    logger.exception("YOLO batch %d interrupted", b.id)
                await _finish_error(
                    b.id, str(exc) if isinstance(exc, InferenceError) else type(exc).__name__
                )
            finally:
                if runtime.active == b.id:
                    runtime.canceling = None
                    runtime.active = None
                    runtime.publish()
                    wake_training()
    except asyncio.CancelledError:
        await _finish_error(b.id, translate("inference.interrupted"))
        raise
    except Exception as exc:
        logger.exception("YOLO job failed")
        await _finish_error(
            b.id, str(exc) if isinstance(exc, InferenceError) else type(exc).__name__
        )


async def count_shapes(db: AsyncSession, task_id: int) -> int:
    jobs = list(await db.scalars(select(Job).where(Job.task_id == task_id)))
    if not jobs:
        return 0
    return (
        await db.scalar(
            select(func.count())
            .select_from(LabeledShape)
            .where(LabeledShape.job_id.in_([j.id for j in jobs]))
        )
        or 0
    )
