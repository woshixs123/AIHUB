"""自动标注服务：用训练产物 / 导入的 ONNX 给任务里所有帧打框。

对外的协议是 CVAT 的 serverless 契约（/api/lambda/*），前端那套「自动标注」
弹窗、模型列表、标签映射表可以原样复用；但真正干活的是本机的 Ultralytics，
不需要 Nuclio / OpenFaaS。

执行方式：在 API 进程里以 asyncio 任务跑，重活（模型加载、单帧推理）丢到
线程池，数据库写入留在事件循环上。进度写进 requests 表，前端按 3 秒轮询。
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.i18n import LocalizedError, translate
from app.models import Job, Label, LabeledShape, Model, Request, Task, User
from app.models.asset import Asset
from app.services import sam, storage, workers
from app.services.yolo import _frame_rows, _resolve_scope

# 同一时刻只让一个自动标注跑（GPU 只有一块，并发只会互相拖慢）
_SEMAPHORE = asyncio.Semaphore(1)

# 交互器（SAM）在模型页 / 自动标注弹窗里显示的说明，与 CVAT 托管版
# app.cvat.ai/models 上那张 Segment Anything 2.0 卡片逐字一致。
# CVAT 官方这套分割模型底层用 Meta 的 SAM 2.1（默认 sam2.1-hiera-tiny），
# 卡片名沿用产品线叫法 "Segment Anything 2.0"。
SAM_INTERACTOR_DESCRIPTION = "Interactive object segmentation with Segment-Anything 2.0"


class InferenceError(LocalizedError):
    """自动标注的业务错误，接口层转 400。"""


@dataclass
class Detection:
    label_name: str
    confidence: float
    x1: float
    y1: float
    x2: float
    y2: float


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-") or "model"


def function_id(model: Model) -> str:
    return f"{_slug(model.name)}-{model.id}"


def parse_function_id(value: str) -> int | None:
    """function id 形如 yolo11n-person-7，末尾那段就是 models 表主键。"""
    tail = value.rsplit("-", 1)[-1]
    return int(tail) if tail.isdigit() else None


def _labels_v2(model: Model) -> list[dict]:
    """检测器标签的声明类型。

    与上游 serverless function 的 `spec[].type` 对应：分割权重声明 mask，
    前端 DetectorRunner 才会显示「Convert masks to polygons」开关
    （`detector-runner.tsx` 里只在 returnType 为 any/mask 时渲染）。
    detect 与 obb 仍声明 rectangle——obb 的旋转走每条 shape 的 rotation 字段。

    任务类型优先取导入时存下的 `metrics['task']`（onnx 导出件没有
    `train_args`，只靠 family 猜不出来），其次按 family 后缀判断。
    """
    task = (model.metrics or {}).get("task") if isinstance(model.metrics, dict) else None
    if task not in {"detect", "segment", "obb"}:
        family = model.family or ""
        task = "segment" if family.endswith("-seg") else "detect"
    label_type = "mask" if task == "segment" else "rectangle"
    return [{"name": name, "type": label_type, "attributes": []} for name in (model.labels or [])]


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
        "supported_shape_types": ["mask"] if is_interactor else ["rectangle"],
        "help_message": (
            translate("inference.interactor_help")
            if is_interactor
            else ""
        ),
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

    return [model_to_function(m, owners.get(m.owner_id or 0, "")) for m in ready]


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
            Path(weights).name, engine.device, time.monotonic() - started,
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


async def resolve_function(db: AsyncSession, fun_id: str) -> Model:
    model_pk = parse_function_id(fun_id)
    if model_pk is None:
        raise InferenceError("inference.unknown_model", model_id=fun_id)
    model = await db.get(Model, model_pk)
    if model is None or model.status != "ready" or not Path(model.weights_ref or "").is_file():
        raise InferenceError("inference.model_missing")
    return model


def request_to_json(item: Request, task_id: int | None = None) -> dict:
    """对齐 SerializedFunctionRequest：前端按 status/progress/function 展示进度。"""
    meta = item.output_path and item.output_path or ""
    return {
        "id": str(item.id),
        "status": item.status,
        "enqueued": item.created_at.isoformat() if item.created_at else None,
        "started": item.started_at.isoformat() if getattr(item, "started_at", None) else None,
        "ended": item.ended_at.isoformat() if getattr(item, "ended_at", None) else None,
        "exc_info": item.message if item.status == "failed" else "",
        "message": item.message,
        "progress": round(float(item.progress or 0) * 100, 1),
        "function": {"id": meta, "task": task_id if task_id is not None else item.target_id},
    }


def predict_frame(
    model_path: str,
    image_path: str,
    conf: float,
    conv_mask_to_poly: bool = True,
) -> list[dict]:
    """在线程池里跑：返回带形状类型的 detect / segment / obb 结果。

    上游 serverless 函数按 `kind` 决定返回 rectangle / polygon / mask，
    这里不再写死 `task="detect"`——由 ultralytics 从 ckpt 自身的 `task`
    字段推断。写死 detect 会把分割权重按检测头解释，`result.masks` 永远
    拿不到，分割能力静默丢失（本项目标注以多边形为主，这是硬伤）。

    返回值：`{label_name, confidence, type, points, rotation}`
      - detect   → type=rectangle, points=[x1,y1,x2,y2]
      - segment  → type=polygon（conv_mask_to_poly）或 type=mask（RLE）
      - obb      → type=polygon，points 为旋转框 4 点
    """
    from ultralytics import YOLO

    from app.services.gpu import GpuUnavailable, require_cuda

    # 强制 CUDA：不传 device 时 ultralytics 会自己挑，没有卡就静默用 CPU。
    # 这里先要一个确定的设备，拿不到直接让整单失败（见 app/services/gpu.py）。
    try:
        device = require_cuda()
    except GpuUnavailable as exc:
        raise InferenceError(exc.key, **exc.params) from exc

    model = _MODEL_CACHE.get(model_path)
    if model is None:
        try:
            # 先让 ultralytics 读 ckpt 里的 task（detect/segment/obb 都在 ckpt 里）
            model = YOLO(model_path).to(device)
        except Exception:  # noqa: BLE001 老 ckpt / onnx 缺 task 元数据时退回 detect
            model = YOLO(model_path, task="detect").to(device)
        _MODEL_CACHE[model_path] = model

    task = getattr(model, "task", "detect")
    results = model.predict(image_path, conf=conf, device=device, verbose=False)
    out: list[dict] = []
    for result in results:
        names = result.names or {}
        boxes = getattr(result, "boxes", None)
        masks = getattr(result, "masks", None)
        obb = getattr(result, "obb", None)

        if task == "segment" and masks is not None and boxes is not None:
            for xy, box, mask in zip(masks.xy, boxes, masks.data, strict=False):
                cls_id = int(box.cls.item()) if box.cls is not None else -1
                item = {
                    "label_name": str(names.get(cls_id, cls_id)),
                    "confidence": round(float(box.conf.item()), 4),
                    "rotation": 0,
                }
                if conv_mask_to_poly:
                    item.update(type="polygon", points=xy.flatten().tolist())
                else:
                    # 复用 SAM 的 RLE 编码，前端 rle2Mask 能解
                    from app.services.sam import mask_to_cvat_rle

                    item.update(
                        type="mask",
                        points=mask_to_cvat_rle(mask.cpu().numpy().astype(bool)),
                    )
                out.append(item)
            continue

        if task == "obb" and obb is not None:
            for corners, cls, score in zip(obb.xyxyxyxy, obb.cls, obb.conf, strict=False):
                cls_id = int(cls.item()) if cls is not None else -1
                out.append(
                    {
                        "label_name": str(names.get(cls_id, cls_id)),
                        "confidence": round(float(score.item()), 4),
                        "type": "polygon",
                        # [x1,y1,x2,y2,...] 四角点，CVAT polygon 直接可用
                        "points": [v for point in corners.tolist() for v in point],
                        "rotation": 0,
                    }
                )
            continue

        if boxes is None:
            continue
        for box in boxes:
            cls_id = int(box.cls.item()) if box.cls is not None else -1
            coords = box.xyxy[0].tolist()
            out.append(
                {
                    "label_name": str(names.get(cls_id, cls_id)),
                    "confidence": round(float(box.conf.item()), 4),
                    "type": "rectangle",
                    "points": coords,
                    "rotation": 0,
                }
            )
    return out


# 同一模型在多次自动标注之间复用，省掉每次几秒的加载
_MODEL_CACHE: dict[str, object] = {}


async def _collect_frames(db: AsyncSession, task: Task) -> list[dict]:
    tasks, jobs, _ = await _resolve_scope(db, "task", task.id)
    rows = await _frame_rows(db, tasks, jobs)
    return rows


async def _label_map(db: AsyncSession, task: Task, mapping: dict, model: Model) -> dict[str, int]:
    """模型类名 → 任务标签 id。

    mapping 是前端「标签映射」表的结果：{"模型类名": {"name": "任务标签名"}}。
    没给映射时退化成同名匹配；映射完仍对不上的类直接跳过（不猜）。
    """
    labels = list(await db.scalars(select(Label).where(Label.task_id == task.id)))
    if not labels and task.project_id:
        labels = list(await db.scalars(select(Label).where(Label.project_id == task.project_id)))
    by_name = {label.name: label.id for label in labels}

    result: dict[str, int] = {}
    for model_label in model.labels or []:
        entry = (mapping or {}).get(model_label) or {}
        target = entry.get("name") if isinstance(entry, dict) else None
        label_id = by_name.get(target) if target else by_name.get(model_label)
        if label_id is not None:
            result[model_label] = label_id
    return result


async def start_annotation(
    db: AsyncSession,
    user: User,
    *,
    task_id: int,
    fun_id: str,
    mapping: dict,
    threshold: float,
    cleanup: bool,
) -> Request:
    """建请求行并甩出一个后台任务，立刻返回给前端轮询。"""
    task = await db.get(Task, task_id)
    if task is None:
        raise InferenceError("task.not_found")
    model = await resolve_function(db, fun_id)

    # 前置拦一道：没有 GPU 就别建请求行了，否则用户会看到「排队中 → 每帧推理失败」
    # 这种半失败状态。真正的设备检查在 predict_frame 里还会再做一次。
    from app.services.gpu import GpuUnavailable, require_cuda

    try:
        require_cuda()
    except GpuUnavailable as exc:
        raise InferenceError(exc.key, **exc.params) from exc

    running = await db.scalar(
        select(Request).where(
            Request.action == "autoannotate",
            Request.target_type == "task",
            Request.target_id == task_id,
            Request.status.in_(("queued", "started")),
        )
    )
    if running is not None:
        raise InferenceError("inference.busy")

    label_ids = await _label_map(db, task, mapping, model)
    if not label_ids:
        raise InferenceError("inference.no_label_match")

    item = Request(
        owner_id=user.id,
        action="autoannotate",
        target_type="task",
        target_id=task_id,
        subresource="annotations",
        status="queued",
        progress=0,
        message=translate("inference.queued", name=model.name),
        output_path=fun_id,
    )
    db.add(item)
    await db.commit()
    await db.refresh(item)

    asyncio.create_task(  # noqa: RUF006 长任务生命周期由 requests 表跟踪
        _run_annotation(item.id, task_id, model.weights_ref, label_ids, threshold, cleanup)
    )
    return item


async def _run_annotation(
    request_id: int,
    task_id: int,
    weights: str,
    label_ids: dict[str, int],
    threshold: float,
    cleanup: bool,
) -> None:
    from app.db.base import async_session_factory

    async with _SEMAPHORE:
        async with async_session_factory() as db:
            item = await db.get(Request, request_id)
            task = await db.get(Task, task_id)
            if item is None or task is None:
                return
            try:
                item.status = "started"
                item.started_at = datetime.now(UTC)
                item.message = translate("inference.preparing")
                await db.commit()

                rows = await _collect_frames(db, task)
                if not rows:
                    raise InferenceError("inference.no_frames")

                job_frames: dict[int, list[int]] = {}
                for row in rows:
                    for job_id in row["job_ids"]:
                        job_frames.setdefault(job_id, []).append(row["frame"])

                if cleanup:
                    for job_id, frames in job_frames.items():
                        await db.execute(
                            delete(LabeledShape).where(
                                LabeledShape.job_id == job_id,
                                LabeledShape.frame.in_(frames),
                            )
                        )
                    await db.commit()

                total = len(rows)
                made = 0
                for index, row in enumerate(rows, start=1):
                    asset: Asset = row["asset"]
                    path = storage.resolve_path(asset.rel_path)
                    if not path.exists():
                        continue
                    try:
                        detections = await asyncio.to_thread(
                            predict_frame, weights, str(path), threshold
                        )
                    except Exception as exc:  # noqa: BLE001 单帧失败不该整单崩
                        item.message = translate(
                            "inference.frame_failed", frame=row["frame"], error=exc
                        )
                        await db.commit()
                        continue

                    for det in detections:
                        label_id = label_ids.get(det["label_name"])
                        if label_id is None:
                            continue
                        for job_id in row["job_ids"]:
                            db.add(
                                LabeledShape(
                                    job_id=job_id,
                                    label_id=label_id,
                                    # 形状类型由推理结果决定（rectangle/polygon/mask），
                                    # 不再一律写矩形——分割权重必须落多边形
                                    type=det["type"],
                                    frame=row["frame"],
                                    group_id=0,
                                    source="auto",
                                    points=det["points"],
                                    attributes=[],
                                    occluded=det.get("occluded", False),
                                    outside=False,
                                    z_order=0,
                                    rotation=det["rotation"],
                                    score=det["confidence"],
                                )
                            )
                        made += 1

                    if index % 10 == 0 or index == total:
                        item.progress = index / total
                        item.message = translate(
                            "inference.progress_message", done=index, total=total, made=made
                        )
                        await db.commit()
                        # 取消是在另一个会话里改状态的，刷一下才能及时停下
                        await db.refresh(item, ["status"])
                        if item.status == "failed":
                            return

                item.status = "finished"
                item.progress = 1.0
                item.ended_at = datetime.now(UTC)
                item.message = translate("inference.finished", frames=total, shapes=made)
                await db.commit()
            except Exception as exc:  # noqa: BLE001 后台任务必须把失败落库
                item.status = "failed"
                item.ended_at = datetime.now(UTC)
                item.message = translate("inference.failed", error=exc)
                await db.commit()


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
