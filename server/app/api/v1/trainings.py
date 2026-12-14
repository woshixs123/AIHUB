"""训练闭环接口：建训练、看进度、取消、下载权重、看日志。"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Query, status
from fastapi.responses import FileResponse, PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from starlette.concurrency import run_in_threadpool

from app.api.deps import CurrentUser, DbSession
from app.core.config import settings
from app.core.i18n import api_error, api_error_from, translate
from app.models import Project, TrainingRun, User
from app.services import base_models, reclaim, training
from app.services.access import get_visible_project

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/trainings", tags=["trainings"])


# 允许透传给 ultralytics 的高级参数（白名单）。键名与训练参数同名，
# 值为 None 表示「不传，用 ultralytics 默认」，避免 null 覆盖掉它的默认值。
ADVANCED_ARGS = (
    "optimizer", "lr0", "lrf", "momentum", "weight_decay", "warmup_epochs", "patience",
    "cos_lr", "close_mosaic", "dropout", "seed", "cache", "amp", "deterministic",
    "single_cls", "rect",
    "hsv_h", "hsv_s", "hsv_v", "degrees", "translate", "scale", "shear", "perspective",
    "flipud", "fliplr", "mosaic", "mixup", "copy_paste",
)


class TrainRequest(BaseModel):
    """建训练请求。

    `extra="forbid"`：本接口是全仓库字段最多的一处，写错一个键名（比如 `epoch`
    少个 s）在默认配置下会被静默忽略、训练照原样跑完，用户只能从结果里发现不对。
    这里的取值全都能在界面上改回来，报 422 比「悄悄用默认值」更友好。
    """

    model_config = ConfigDict(extra="forbid")

    project_id: int
    name: str = Field(default="", max_length=128)
    base_model: str = Field(default="yolo11n.pt", max_length=200)
    epochs: int = Field(default=50, ge=1, le=1000)
    imgsz: int = Field(default=640, ge=64, le=2048)
    batch: int = Field(default=8, ge=1, le=512)
    # 验证集占比：按类别分布做多标签分层抽样（services/stratify.py）。
    # 0 = 不划验证集（data.yaml 的 val 指向 train），0.9 = 只留 10% 训练，上限卡在 0.9。
    val_split: float = Field(default=0.2, ge=0, le=0.9)
    # 保留这个字段只为兼容旧前端/旧脚本：服务端一律强制 GPU（device="0"），
    # 传 "" 或 "cpu" 都不会改变实际设备，见 app/services/gpu.py。
    device: str = Field(default="", max_length=32)

    # ---- 优化器 ----
    optimizer: Literal["auto", "SGD", "Adam", "AdamW", "NAdam", "RAdam", "RMSProp"] | None = None
    lr0: float | None = Field(default=None, gt=0, le=1)
    lrf: float | None = Field(default=None, gt=0, le=1)
    momentum: float | None = Field(default=None, ge=0, le=1)
    weight_decay: float | None = Field(default=None, ge=0, le=1)
    warmup_epochs: float | None = Field(default=None, ge=0, le=50)
    # ---- 训练控制 ----
    patience: int | None = Field(default=None, ge=0, le=1000)
    cos_lr: bool | None = None
    close_mosaic: int | None = Field(default=None, ge=0, le=100)
    dropout: float | None = Field(default=None, ge=0, le=1)
    seed: int | None = Field(default=None, ge=0, le=100000)
    cache: bool | None = None
    amp: bool | None = None
    deterministic: bool | None = None
    single_cls: bool | None = None
    rect: bool | None = None
    # ---- 数据增强 ----
    hsv_h: float | None = Field(default=None, ge=0, le=1)
    hsv_s: float | None = Field(default=None, ge=0, le=1)
    hsv_v: float | None = Field(default=None, ge=0, le=1)
    degrees: float | None = Field(default=None, ge=0, le=180)
    translate: float | None = Field(default=None, ge=0, le=1)
    scale: float | None = Field(default=None, ge=0, le=1)
    shear: float | None = Field(default=None, ge=0, le=90)
    perspective: float | None = Field(default=None, ge=0, le=1)
    flipud: float | None = Field(default=None, ge=0, le=1)
    fliplr: float | None = Field(default=None, ge=0, le=1)
    mosaic: float | None = Field(default=None, ge=0, le=1)
    mixup: float | None = Field(default=None, ge=0, le=1)
    copy_paste: float | None = Field(default=None, ge=0, le=1)

    def to_train_args(self) -> dict:
        """只取显式给过值的白名单键。"""
        data = self.model_dump()
        return {key: data[key] for key in ADVANCED_ARGS if data.get(key) is not None}


def _run_json(
    run: TrainingRun,
    project_name: str | None = None,
    owner_name: str | None = None,
) -> dict:
    config = run.config or {}
    return {
        "id": run.id,
        "name": run.name,
        "project_id": run.project_id,
        "project_name": project_name,
        # 列表卡片上「Started by <谁>」用；形状对齐 CVAT 的 `owner.username`
        "owner": {"username": owner_name or ""},
        "status": run.status,
        "progress": run.progress,
        "message": run.message,
        "cancelled": (run.message or "").strip() == training.CANCELLED_MESSAGE,
        "metrics": run.metrics or {},
        "config": {
            k: config.get(k)
            for k in (
                "epochs", "imgsz", "batch", "val_split", "device",
                "classes", "frames", "task", "base_model",
            )
        },
        # 训练时实际生效的高级参数（回显用；None 的键在写库时就被剔掉了）
        "train_args": config.get("train_args") or {},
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
    """内置基座简表 + GPU 提示。

    下拉框现在直接用 /base-models（含是否已下载），这里保留下来是为了让前端
    拿 CUDA 状态不用再开一个接口；base_models 只列「系统内置」的那几个。

    GPU 探测**必须走线程池**：`import torch` 在 Windows 冷启动要几十秒，
    直接在事件循环里调会把同一个 worker 上的其它请求（`GET /trainings` 就在
    旁边并行发）一起卡住，nginx 60s 到点回 504。gpu.py 那边另有 lru_cache，
    只有进程内第一次付这个成本。
    """
    items = [item for item in base_models.catalog_json() if item["builtin"]]
    return {
        "base_models": [{"name": item["name"], "label": item["label"]} for item in items],
        "gpu": await run_in_threadpool(_gpu_hint),
    }


@router.get("/base-models")
async def list_base_models(_: CurrentUser) -> dict:
    """下拉框用的基座权重目录（含本地是否已下载）。

    只读、只要求登录：目录是全局的，不含任何用户数据。
    """
    return {"items": base_models.catalog_json()}


@router.post("/base-models/{name}/download")
async def download_base_model(name: str, _: CurrentUser) -> dict:
    """下载一个基座权重到 models_root。已存在时直接返回（幂等）。"""
    try:
        path = await run_in_threadpool(base_models.download, name)
    except base_models.BaseModelError as exc:
        raise api_error_from(status.HTTP_400_BAD_REQUEST, exc) from exc
    return {"name": name, "available": True, "size_bytes": path.stat().st_size}


def _gpu_hint() -> dict:
    """给前端一个轻量提示：有没有 CUDA 可用。

    本项目只允许 GPU（见 app/services/gpu.py），前端据 cuda 字段直接禁用
    「新建训练」按钮，而不是让用户提交后再吃一个 400。这里只查询不抛异常，
    否则页面上的训练列表也会打不开。

    阻塞函数（会 `import torch`），调用方必须 `run_in_threadpool`。
    """
    from app.services.gpu import device_hint

    return device_hint()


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

    owner_ids = {r.owner_id for r in runs if r.owner_id}
    owners: dict[int, str] = {}
    if owner_ids:
        rows = await db.scalars(select(User).where(User.id.in_(owner_ids)))
        owners = {u.id: u.username for u in rows}

    return {
        "count": total,
        "results": [
            _run_json(r, names.get(r.project_id or 0), owners.get(r.owner_id or 0))
            for r in runs
        ],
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
                val_split=payload.val_split,
                train_args=payload.to_train_args(),
            ),
        )
    except training.TrainingError as exc:
        raise api_error_from(status.HTTP_400_BAD_REQUEST, exc) from exc
    return _run_json(run, project.name, user.username)


@router.get("/{run_id}")
async def get_training(run_id: int, db: DbSession, user: CurrentUser) -> dict:
    run = await _get_visible_run(db, user, run_id)
    await training.sync_run(db, run)
    project = await db.get(Project, run.project_id) if run.project_id else None
    owner = await db.get(User, run.owner_id) if run.owner_id else None
    return _run_json(run, project.name if project else None, owner.username if owner else None)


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


@router.get("/{run_id}/metrics")
async def training_metrics(run_id: int, db: DbSession, user: CurrentUser) -> dict:
    """逐 epoch 的 mAP / loss 曲线（解析 ultralytics 写的 results.csv）。"""
    run = await _get_visible_run(db, user, run_id)
    return training.read_metrics(run)


@router.post("/{run_id}/export")
async def export_training(
    run_id: int,
    db: DbSession,
    user: CurrentUser,
    fmt: str = Query(default="onnx", alias="format"),
) -> dict:
    """把 best.pt 导出成 onnx（落盘在权重旁边，幂等）。"""
    if fmt != "onnx":
        raise api_error(status.HTTP_400_BAD_REQUEST, "training.export_format")
    run = await _get_visible_run(db, user, run_id)
    try:
        path = await run_in_threadpool(training.export_onnx, run)
    except training.TrainingError as exc:
        raise api_error_from(status.HTTP_400_BAD_REQUEST, exc) from exc
    return {"format": "onnx", "file": path.name, "size_bytes": path.stat().st_size}


@router.get("/{run_id}/onnx")
async def download_onnx(run_id: int, db: DbSession, user: CurrentUser) -> FileResponse:
    run = await _get_visible_run(db, user, run_id)
    path = training.onnx_path(run)
    if not path.is_file():
        raise api_error(status.HTTP_404_NOT_FOUND, "training.no_onnx")
    return FileResponse(
        path,
        filename=f"{run.name}_{run.id}.onnx",
        media_type="application/octet-stream",
    )


@router.delete("/{run_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_training(run_id: int, db: DbSession, user: CurrentUser) -> None:
    run = await _get_visible_run(db, user, run_id)
    if run.status in ("queued", "running"):
        # 409 而不是 400：请求本身没毛病，是对象当前状态不允许删（训练还在写 run_<id>/）
        raise api_error(status.HTTP_409_CONFLICT, "training.in_progress")
    # 先删行再删目录：行是「有这条训练」的唯一真源，目录删失败只留孤儿，
    # 由 aihub prune / 定时兜底按 TTL 收掉；反过来会让「行没了但目录还在」变成常态。
    pid = (run.config or {}).get("pid")
    await db.delete(run)
    await db.commit()
    if pid and reclaim._process_alive(int(pid)):  # noqa: SLF001 - 同一包内的既有实现
        logger.warning("训练 %s 的进程 %s 仍在运行，暂不删运行目录", run_id, pid)
        return
    removed = reclaim.remove_dir(training.run_dir(run_id), Path(settings.training_root))
    if removed is not None:
        logger.info("删除训练 %s 的运行目录（%d 个文件）", run_id, removed[0])
