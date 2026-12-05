"""CVAT serverless 契约的本地实现（/api/lambda/*）。

前端那套「自动标注」弹窗、模型下拉与标签映射表都是按 CVAT 的 Lambda 协议写的，
这里按同一份契约回数据，背后换成本机 Ultralytics，不需要 Nuclio。

支持的 flavor：
  - annotate_task（detector）：整任务跑一遍模型，把框写进标注；
  - interactor / tracker（SAM2 交互式分割、跟踪）：暂未实现，返回 501。
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, status
from sqlalchemy import select

from app.api.deps import CurrentUser, DbSession
from app.models import Request as RequestRow
from app.models import Task
from app.services import inference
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


@router.post("/functions/{fun_id}")
async def call_function(fun_id: str, request: Request, db: DbSession, user: CurrentUser) -> dict:
    """交互式分割 / 跟踪（SAM2）走这里，还没接上。"""
    _ = (fun_id, request, db, user)
    raise HTTPException(
        status.HTTP_501_NOT_IMPLEMENTED,
        "交互式分割（SAM2）还没接上，当前只支持整任务自动标注",
    )


@router.get("/functions/{fun_id}")
async def describe_function(fun_id: str, db: DbSession, user: CurrentUser) -> dict:
    model = await inference.resolve_function(db, fun_id)
    return inference.model_to_function(model)


__all__ = ["router", "Task"]
