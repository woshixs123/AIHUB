"""CVAT serverless 契约的本地实现（/api/lambda/*）。

前端那套「自动标注」弹窗、模型下拉与标签映射表都是按 CVAT 的 Lambda 协议写的，
这里按同一份契约回数据，背后换成本机 Ultralytics，不需要 Nuclio。

支持的 flavor：
  - annotate_task（detector）：整任务跑一遍模型，把框写进标注；
  - interactor（SAM）：交互式分割，每次点击回一块 mask RLE。

跟踪不在这里：CVAT 的做法是浏览器用 opencv.js 的 TrackerMIL 逐帧算，
服务端不注册 tracker 函数（见 inference.list_functions 的说明）。
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

from fastapi import APIRouter, status
from sqlalchemy import select

from app.api.deps import CurrentUser, DbSession
from app.core import request_ttl
from app.core.i18n import api_error, api_error_from, translate
from app.models import Request as RequestRow
from app.models import Task, User
from app.models.asset import Asset
from app.services import inference, sam, storage, workers
from app.services.access import get_visible_task

router = APIRouter(prefix="/lambda", tags=["lambda"])


@router.get("/functions")
async def list_functions(db: DbSession, user: CurrentUser) -> list[dict]:
    return await inference.list_functions(db, user)


@router.post("/requests", status_code=status.HTTP_201_CREATED)
async def create_request(payload: dict, db: DbSession, user: CurrentUser) -> dict:
    task_id = payload.get("task")
    fun_id = payload.get("function")
    body_type = payload.get("type") or "annotate_task"
    if body_type != "annotate_task":
        raise api_error(
            status.HTTP_400_BAD_REQUEST, "lambda.unsupported_type", type=body_type
        )
    if not isinstance(task_id, int) or not fun_id:
        raise api_error(status.HTTP_400_BAD_REQUEST, "lambda.task_function_required")

    await get_visible_task(task_id, db, user)
    try:
        item = await inference.start_annotation(
            db,
            user,
            task_id=task_id,
            fun_id=str(fun_id),
            mapping=payload.get("mapping") or {},
            threshold=float(payload.get("threshold") or 0.5),
            cleanup=bool(payload.get("cleanup")),
        )
    except inference.InferenceError as exc:
        raise api_error_from(status.HTTP_400_BAD_REQUEST, exc) from exc
    return inference.request_to_json(item, task_id)


@router.get("/requests")
async def list_requests(db: DbSession, user: CurrentUser) -> list[dict]:
    stmt = select(RequestRow).where(
        RequestRow.action == "autoannotate", ~request_ttl.expired_condition(datetime.now(UTC))
    )
    if user.role != "superuser":
        stmt = stmt.where(RequestRow.owner_id == user.id)
    rows = list(await db.scalars(stmt.order_by(RequestRow.id.desc())))
    return [inference.request_to_json(r) for r in rows]


@router.get("/requests/{request_id}")
async def get_request(request_id: int, db: DbSession, user: CurrentUser) -> dict:
    item = await db.get(RequestRow, request_id)
    if (
        item is None or item.action != "autoannotate"
        or request_ttl.is_expired(item.action, item.status, item.ended_at)
    ):
        raise api_error(status.HTTP_404_NOT_FOUND, "request.not_found")
    if user.role != "superuser" and item.owner_id != user.id:
        raise api_error(status.HTTP_404_NOT_FOUND, "request.not_found")
    return inference.request_to_json(item)


@router.delete("/requests/{request_id}", status_code=status.HTTP_204_NO_CONTENT)
async def cancel_request(request_id: int, db: DbSession, user: CurrentUser) -> None:
    item = await db.get(RequestRow, request_id)
    if (
        item is None or item.action != "autoannotate"
        or request_ttl.is_expired(item.action, item.status, item.ended_at)
    ):
        raise api_error(status.HTTP_404_NOT_FOUND, "request.not_found")
    if user.role != "superuser" and item.owner_id != user.id:
        raise api_error(status.HTTP_404_NOT_FOUND, "request.not_found")
    if item.status == "queued":
        await db.delete(item)
        await db.commit()
    elif item.status == "started":
        # 后台循环会在下一次 commit 时看到 failed 状态并提前退出
        item.status = "failed"
        item.ended_at = datetime.now(UTC)
        item.message = translate("request.cancelled")
        await db.commit()


async def _call_detector(db: DbSession, user: CurrentUser, model, payload: dict) -> dict:
    """单帧检测 / 分割：对齐上游 detector 分支的返回结构。

    上游 `FunctionViewSet.call`（cvat/apps/lambda_manager/views.py:1383）按
    `kind` 分派：detector 用 `DetectionResultConverter` 把 serverless 返回的
    annotations 转成 `{tags, shapes}`（views.py:635-668）；interactor 走 SAM。
    本项目把这段收敛到 `predict_frame` + 下面这层映射，前端 DetectorRunner
    不用改。
    """
    task_id = payload.get("task")
    frame = payload.get("frame")
    if not isinstance(task_id, int) or not isinstance(frame, int):
        raise api_error(status.HTTP_400_BAD_REQUEST, "lambda.task_frame_required")

    task = await get_visible_task(task_id, db, user)

    asset = await db.scalar(
        select(Asset).where(Asset.task_id == task_id, Asset.frame == frame)
    )
    if asset is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "lambda.frame_not_found", frame=frame)
    image_path = storage.resolve_path(asset.rel_path)
    if not image_path.is_file():
        raise api_error(status.HTTP_404_NOT_FOUND, "lambda.image_missing")

    label_ids = await inference._label_map(db, task, payload.get("mapping") or {}, model)
    if not label_ids:
        raise api_error(status.HTTP_400_BAD_REQUEST, "inference.no_label_match")

    try:
        detections = await asyncio.to_thread(
            inference.predict_frame,
            model.weights_ref,
            str(image_path),
            float(payload.get("threshold") or 0.5),
            bool(payload.get("conv_mask_to_poly", True)),
        )
    except inference.InferenceError as exc:
        raise api_error_from(status.HTTP_400_BAD_REQUEST, exc) from exc
    except Exception as exc:  # noqa: BLE001 权重/显存问题要给出可读的原因
        raise api_error(
            status.HTTP_500_INTERNAL_SERVER_ERROR, "lambda.segment_failed", error=exc
        ) from exc

    shapes = []
    for det in detections:
        label_id = label_ids.get(det["label_name"])
        if label_id is None:
            continue
        shapes.append(
            {
                "frame": frame,
                "label_id": label_id,
                "source": "auto",
                "attributes": [],
                "group": None,
                "type": det["type"],
                "occluded": det.get("occluded", False),
                "outside": False,
                "points": det["points"],
                "z_order": 0,
                "rotation": det["rotation"],
            }
        )
    return {"tags": [], "shapes": shapes, "tracks": [], "version": 0}


@router.post("/functions/{fun_id}")
async def call_function(fun_id: str, payload: dict, db: DbSession, user: CurrentUser) -> dict:
    """函数调用入口：按模型 `kind` 分派 detector / interactor。

    前端魔法棒的 Auto-labeling（detector）与 Prompting（interactor）两个页签
    都调这个端点，与上游 `FunctionViewSet.call` 一致。detector 返回单帧推理的
    `{tags, shapes}`；interactor（SAM）回 mask RLE。

    SAM 的请求体是 CVAT 的 interactor 契约：
    `{task, job, frame, obj_bbox, pos_points, neg_points}`。
    前端只给帧号和提示坐标 —— 图片在后端自己的存储里，不用像 CVAT 那样上传；
    图像编码按 (模型, 任务, 帧) 缓存，所以从第二次点击起只跑解码器（约 10ms）。
    """
    try:
        model = await inference.resolve_function(db, fun_id)
    except inference.InferenceError as exc:
        raise api_error_from(status.HTTP_400_BAD_REQUEST, exc) from exc

    kind = getattr(model, "kind", None) or "detector"
    if kind != "interactor":
        return await _call_detector(db, user, model, payload)

    task_id = payload.get("task")
    frame = payload.get("frame")
    if not isinstance(task_id, int) or not isinstance(frame, int):
        raise api_error(status.HTTP_400_BAD_REQUEST, "lambda.task_frame_required")

    await get_visible_task(task_id, db, user)

    asset = await db.scalar(
        select(Asset).where(Asset.task_id == task_id, Asset.frame == frame)
    )
    if asset is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "lambda.frame_not_found", frame=frame)
    image_path = storage.resolve_path(asset.rel_path)
    if not image_path.is_file():
        raise api_error(status.HTTP_404_NOT_FOUND, "lambda.image_missing")

    weights = model.weights_ref
    key = (model.id, task_id, frame, asset.sha256)
    # No more ORM reads. Return the connection before waiting for the GPU.
    await db.close()
    try:
        result = await workers.sam_workers.run(
            sam.weights_key(weights),
            sam.segment,
            weights,
            str(image_path),
            key,
            obj_bbox=payload.get("obj_bbox"),
            pos_points=payload.get("pos_points"),
            neg_points=payload.get("neg_points"),
        )
    except workers.SamQueueFull as exc:
        raise api_error(status.HTTP_429_TOO_MANY_REQUESTS, "sam.queue_full") from exc
    except workers.SamQueueTimeout as exc:
        raise api_error(status.HTTP_503_SERVICE_UNAVAILABLE, "sam.queue_timeout") from exc
    except sam.SamError as exc:
        raise api_error_from(status.HTTP_400_BAD_REQUEST, exc) from exc
    except Exception as exc:  # noqa: BLE001 权重/显存问题要给出可读的原因
        raise api_error(
            status.HTTP_500_INTERNAL_SERVER_ERROR, "lambda.segment_failed", error=exc
        ) from exc

    if result.rle == [0, 0, 0, 0, 0]:
        # 没分割出东西时回空数组：前端不会新建对象，用户可以接着补点
        return {"shapes": []}

    return {
        "shapes": [
            {
                "type": "mask",
                "points": result.rle,
                "group": 0,
                "source": "semi-auto",
                "attributes": [],
                "occluded": False,
                "rotation": 0,
            }
        ]
    }


@router.get("/functions/{fun_id}")
async def describe_function(fun_id: str, db: DbSession, user: CurrentUser) -> dict:
    model = await inference.resolve_function(db, fun_id)
    owner = await db.get(User, model.owner_id) if model.owner_id else None
    return inference.model_to_function(model, owner.username if owner else "")


__all__ = ["router", "Task"]
