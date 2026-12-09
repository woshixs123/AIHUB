"""训练闭环接口：建训练、看进度、取消、下载权重、看日志。"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Query, status
from fastapi.responses import FileResponse, PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.api.deps import CurrentUser, DbSession
from app.core.i18n import api_error, api_error_from, translate
from app.models import Project, TrainingRun
from app.services import training
from app.services.access import get_visible_project

router = APIRouter(prefix="/trainings", tags=["trainings"])


class TrainRequest(BaseModel):
    project_id: int
    name: str = ""
    base_model: str = Field(default="yolo11n.pt", max_length=128)
    epochs: int = Field(default=50, ge=1, le=1000)
    imgsz: int = Field(default=640, ge=64, le=2048)
    batch: int = Field(default=8, ge=1, le=512)
    # 保留这个字段只为兼容旧前端/旧脚本：服务端一律强制 GPU（device="0"），
    # 传 "" 或 "cpu" 都不会改变实际设备，见 app/services/gpu.py。
    device: str = Field(default="", max_length=32)


def _run_json(run: TrainingRun, project_name: str | None = None) -> dict:
    config = run.config or {}
    return {
        "id": run.id,
        "name": run.name,
        "project_id": run.project_id,
        "project_name": project_name,
        "status": run.status,
        "progress": run.progress,
        "message": run.message,
        "cancelled": (run.message or "").strip() == training.CANCELLED_MESSAGE,
        "metrics": run.metrics or {},
        "config": {
            k: config.get(k)
            for k in ("epochs", "imgsz", "batch", "device", "classes", "frames")
        },
        "base_model": run.base_model,
        "has_weights": bool(run.weights_ref and Path(run.weights_ref).is_file()),
        "weights_ref": run.weights_ref,
        "dataset_id": run.dataset_id,
        "owner_id": run.owner_id,
        "created_at": run.created_at.isoformat(),
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "ended_at": run.ended_at.isoformat() if run.ended_at else None,
        "duration_seconds": (
            int((run.ended_at - run.started_at).total_seconds())
            if run.started_at and run.ended_at
            else None
        ),
    }


async def _get_visible_run(db: DbSession, user: CurrentUser, run_id: int) -> TrainingRun:
    run = await db.get(TrainingRun, run_id)
    if run is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "training.not_found")
    if user.role == "superuser":
        return run
    if run.project_id is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "training.not_found")
    await get_visible_project(run.project_id, db, user)
    return run


@router.get("/presets")
async def presets(_: CurrentUser) -> dict:
    # PRESET_MODELS 里存的是 label_key（模块常量在导入时求值，不能放译文）
    base_models = [
        {"name": item["name"], "label": translate(item["label_key"])}
        for item in training.PRESET_MODELS
    ]
    return {"base_models": base_models, "gpu": _gpu_hint()}


def _gpu_hint() -> dict:
    """给前端一个轻量提示：有没有 CUDA 可用。

    本项目只允许 GPU（见 app/services/gpu.py），前端据 cuda 字段直接禁用
    「新建训练」按钮，而不是让用户提交后再吃一个 400。这里只查询不抛异常，
    否则页面上的训练列表也会打不开。
    """
    from app.services.gpu import cuda_name, is_cuda_available

    return {"cuda": is_cuda_available(), "device_name": cuda_name()}


@router.get("")
async def list_trainings(
    db: DbSession,
    user: CurrentUser,
    project_id: int | None = Query(default=None),
) -> dict:
    stmt = select(TrainingRun)
    count_stmt = select(func.count()).select_from(TrainingRun)
    if project_id is not None:
        await get_visible_project(project_id, db, user)
        stmt = stmt.where(TrainingRun.project_id == project_id)
        count_stmt = count_stmt.where(TrainingRun.project_id == project_id)
    elif user.role != "superuser":
        stmt = stmt.join(Project, Project.id == TrainingRun.project_id).where(
            Project.owner_id == user.id
        )
        count_stmt = count_stmt.join(Project, Project.id == TrainingRun.project_id).where(
            Project.owner_id == user.id
        )

    total = await db.scalar(count_stmt) or 0
    runs = list(await db.scalars(stmt.order_by(TrainingRun.id.desc())))
    for run in runs:
        await training.sync_run(db, run)

    project_ids = {r.project_id for r in runs if r.project_id}
    names: dict[int, str] = {}
    if project_ids:
        rows = await db.scalars(select(Project).where(Project.id.in_(project_ids)))
        names = {p.id: p.name for p in rows}

    return {
        "count": total,
        "results": [_run_json(r, names.get(r.project_id or 0)) for r in runs],
    }


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_training(payload: TrainRequest, db: DbSession, user: CurrentUser) -> dict:
    project = await get_visible_project(payload.project_id, db, user)
    try:
        run = await training.create_run(
            db,
            project=project,
            user=user,
            params=training.TrainParams(
                base_model=payload.base_model,
                epochs=payload.epochs,
                imgsz=payload.imgsz,
                batch=payload.batch,
                device=payload.device,
                name=payload.name,
            ),
        )
    except training.TrainingError as exc:
        raise api_error_from(status.HTTP_400_BAD_REQUEST, exc) from exc
    return _run_json(run, project.name)


@router.get("/{run_id}")
async def get_training(run_id: int, db: DbSession, user: CurrentUser) -> dict:
    run = await _get_visible_run(db, user, run_id)
    await training.sync_run(db, run)
    project = await db.get(Project, run.project_id) if run.project_id else None
    return _run_json(run, project.name if project else None)


@router.post("/{run_id}/cancel")
async def cancel_training(run_id: int, db: DbSession, user: CurrentUser) -> dict:
    run = await _get_visible_run(db, user, run_id)
    await training.cancel_run(db, run)
    return _run_json(run)


@router.get("/{run_id}/log", response_class=PlainTextResponse)
async def training_log(run_id: int, db: DbSession, user: CurrentUser) -> str:
    await _get_visible_run(db, user, run_id)
    path = training.run_dir(run_id) / "train.log"
    if not path.is_file():
        return translate("training.no_log")
    text = path.read_text(encoding="utf-8", errors="replace")
    return "\n".join(text.splitlines()[-400:])


@router.get("/{run_id}/weights")
async def download_weights(run_id: int, db: DbSession, user: CurrentUser) -> FileResponse:
    run = await _get_visible_run(db, user, run_id)
    if not run.weights_ref or not Path(run.weights_ref).is_file():
        raise api_error(status.HTTP_404_NOT_FOUND, "training.no_weights")
    return FileResponse(
        run.weights_ref,
        filename=f"{Path(run.weights_ref).parent.parent.name}_{run.id}_best.pt",
        media_type="application/octet-stream",
    )


@router.delete("/{run_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_training(run_id: int, db: DbSession, user: CurrentUser) -> None:
    run = await _get_visible_run(db, user, run_id)
    if run.status in ("queued", "running"):
        raise api_error(status.HTTP_400_BAD_REQUEST, "training.in_progress")
    await db.delete(run)
    await db.commit()
