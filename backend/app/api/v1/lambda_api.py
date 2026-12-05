"""CVAT serverless 契约的本地实现（/api/lambda/*）。

前端那套「自动标注」弹窗、模型下拉与标签映射表都是按 CVAT 的 Lambda 协议写的，
这里按同一份契约回数据，背后换成本机 Ultralytics，不需要 Nuclio。

支持的 flavor：
  - annotate_task（detector）：整任务跑一遍模型，把框写进标注；
  - interactor（SAM）：交互式分割，每次点击回一块 mask RLE；tracker 暂不支持。
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select

from app.api.deps import CurrentUser, DbSession
from app.models import Request as RequestRow
from app.models import Task
from app.models.asset import Asset
from app.services import inference, sam, storage, tracker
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
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, f"暂不支持的请求类型：{body_type}（只支持 annotate_task）"
        )
    if not isinstance(task_id, int) or not fun_id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "缺少 task 或 function")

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
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    return inference.request_to_json(item, task_id)


@router.get("/requests")
async def list_requests(db: DbSession, user: CurrentUser) -> list[dict]:
    stmt = select(RequestRow).where(RequestRow.action == "autoannotate")
    if user.role != "superuser":
        stmt = stmt.where(RequestRow.owner_id == user.id)
    rows = list(await db.scalars(stmt.order_by(RequestRow.id.desc())))
    return [inference.request_to_json(r) for r in rows]


@router.get("/requests/{request_id}")
async def get_request(request_id: int, db: DbSession, user: CurrentUser) -> dict:
    item = await db.get(RequestRow, request_id)
    if item is None or item.action != "autoannotate":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "请求不存在")
    if user.role != "superuser" and item.owner_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "请求不存在")
    return inference.request_to_json(item)


@router.delete("/requests/{request_id}", status_code=status.HTTP_204_NO_CONTENT)
async def cancel_request(request_id: int, db: DbSession, user: CurrentUser) -> None:
    item = await db.get(RequestRow, request_id)
    if item is None or item.action != "autoannotate":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "请求不存在")
    if user.role != "superuser" and item.owner_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "请求不存在")
    if item.status in ("queued", "started"):
        # 后台循环会在下一次 commit 时看到 failed 状态并提前退出
        item.status = "failed"
        item.message = "已取消"
        await db.commit()


async def _image_for_frame(task_id: int, frame: int, db: DbSession) -> str:
    """取任务里某一帧的图片绝对路径（调用方已做过可见性校验）。"""
    asset = await db.scalar(
        select(Asset).where(Asset.task_id == task_id, Asset.frame == frame)
    )
    if asset is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"这个任务里没有第 {frame} 帧")
    image_path = storage.resolve_path(asset.rel_path)
    if not image_path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "这一帧的图片文件已丢失")
    return str(image_path)


async def _call_tracker(payload: dict, db: DbSession, user: CurrentUser) -> dict:
    """CVAT tracker 契约的本地实现。

    初始化：`{type: init_tracking, frame, shapes: [{type, points}]}` → `{shapes, states}`
    继续跟：`{type: track, frame, states: [...]}` → `{shapes, states}`

    `states` 是服务端签名的跟踪器状态，前端只负责原样带回来（见 services/tracker.py）。
    """
    task_id = payload.get("task")
    frame = payload.get("frame")
    if not isinstance(task_id, int) or not isinstance(frame, int):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "缺少 task 或 frame")

    await get_visible_task(task_id, db, user)
    image_path = await _image_for_frame(task_id, frame, db)

    body_type = payload.get("type") or ("init_tracking" if "shapes" in payload else "track")
    try:
        if body_type == "init_tracking":
            shapes, states = await asyncio.to_thread(
                tracker.init_tracking, image_path, payload.get("shapes") or []
            )
        elif body_type == "track":
            shapes, states = await asyncio.to_thread(
                tracker.track, image_path, payload.get("states") or []
            )
        else:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, f"暂不支持的跟踪请求类型：{body_type}"
            )
    except tracker.TrackerError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc

    return {"shapes": shapes, "states": states}


@router.post("/functions/{fun_id}")
async def call_function(fun_id: str, payload: dict, db: DbSession, user: CurrentUser) -> dict:
    """函数调用入口：交互式分割（SAM）与跟踪（tracker）共用这一个端点。

    SAM 的请求体是 CVAT 的 interactor 契约：
    `{task, job, frame, obj_bbox, pos_points, neg_points}`。
    前端只给帧号和提示坐标 —— 图片在后端自己的存储里，不用像 CVAT 那样上传；
    图像编码按 (模型, 任务, 帧) 缓存，所以从第二次点击起只跑解码器（约 10ms）。

    tracker 的请求体是 CVAT 的 tracker 契约：`{type, task, job, frame, shapes|states}`，
    详见 services/tracker.py。
    """
    if fun_id == inference.TRACKER_FUNCTION_ID:
        return await _call_tracker(payload, db, user)

    try:
        model = await inference.resolve_function(db, fun_id)
    except inference.InferenceError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc

    if (getattr(model, "kind", None) or "detector") != "interactor":
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "这个模型不是交互式分割模型（kind=interactor）"
        )

    task_id = payload.get("task")
    frame = payload.get("frame")
    if not isinstance(task_id, int) or not isinstance(frame, int):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "缺少 task 或 frame")

    await get_visible_task(task_id, db, user)

    asset = await db.scalar(
        select(Asset).where(Asset.task_id == task_id, Asset.frame == frame)
    )
    if asset is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"这个任务里没有第 {frame} 帧")
    image_path = storage.resolve_path(asset.rel_path)
    if not image_path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "这一帧的图片文件已丢失")

    try:
        result = await asyncio.to_thread(
            sam.segment,
            model.weights_ref,
            str(image_path),
            (model.id, task_id, frame),
            obj_bbox=payload.get("obj_bbox"),
            pos_points=payload.get("pos_points"),
            neg_points=payload.get("neg_points"),
        )
    except sam.SamError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 权重/显存问题要给出可读的原因
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR, f"分割失败：{exc}"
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
    return inference.model_to_function(model)


__all__ = ["router", "Task"]
