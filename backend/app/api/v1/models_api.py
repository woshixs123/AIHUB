"""模型管理：列出 / 导入 ONNX、pt 权重 / 删除。

导入的模型直接进 `models` 表，随后会出现在自动标注的模型下拉里
（`/api/lambda/functions`），不需要重启服务。
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, UploadFile, status
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from app.api.deps import CurrentUser, DbSession
from app.core.config import settings
from app.models import Model, TrainingRun

router = APIRouter(prefix="/models", tags=["models"])

ALLOWED_SUFFIXES = {".onnx", ".pt"}
MAX_BYTES = 2 * 1024 * 1024 * 1024  # 2GB，够放最大的 YOLO 权重


def _safe_stem(name: str) -> str:
    stem = Path(name).stem
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", stem).strip("-.")
    return cleaned or "model"


def _model_json(model: Model) -> dict:
    return {
        "id": model.id,
        "name": model.name,
        "model_type": model.model_type,
        "version": model.version,
        "source": model.source,
        "status": model.status,
        "labels": model.labels or [],
        "metrics": model.metrics or {},
        "weights_ref": model.weights_ref,
        "training_run_id": model.training_run_id,
        "owner_id": model.owner_id,
        "created_at": model.created_at.isoformat() if model.created_at else None,
    }


def _read_names(path: str) -> list[str]:
    """从权重里读类别名：Ultralytics 会把 names 写进 ONNX 的 metadata。"""
    from ultralytics import YOLO

    model = YOLO(path, task="detect")
    names = model.names or {}
    if isinstance(names, dict):
        return [str(names[key]) for key in sorted(names)]
    return [str(name) for name in names]


@router.get("")
async def list_models(db: DbSession, user: CurrentUser) -> dict:
    stmt = select(Model)
    if user.role != "superuser":
        stmt = stmt.where((Model.owner_id == user.id) | (Model.owner_id.is_(None)))
    models = list(await db.scalars(stmt.order_by(Model.id.desc())))
    return {"count": len(models), "results": [_model_json(m) for m in models]}


@router.post("", status_code=status.HTTP_201_CREATED)
async def import_model(
    db: DbSession,
    user: CurrentUser,
    file: Annotated[UploadFile, File()],
    name: Annotated[str, Form()] = "",
) -> dict:
    filename = file.filename or "model.onnx"
    suffix = Path(filename).suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"只支持 {', '.join(sorted(ALLOWED_SUFFIXES))}，收到的是 {suffix or '无后缀'}",
        )

    data = await file.read()
    if not data:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "文件是空的")
    if len(data) > MAX_BYTES:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "文件超过 2GB")

    root = Path(settings.models_root)
    root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    target = root / f"{stamp}_{_safe_stem(filename)}{suffix}"
    target.write_bytes(data)

    try:
        labels = await run_in_threadpool(_read_names, str(target))
    except Exception as exc:  # noqa: BLE001 权重坏了要给出可读的原因
        target.unlink(missing_ok=True)
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, f"读不出这个权重的类别信息：{exc}"
        ) from exc

    if not labels:
        # 没有类别信息也能存，但自动标注的映射表会是空的，提前说清楚
        labels = []

    model = Model(
        name=(name.strip() or Path(filename).stem)[:128],
        model_type="yolo",
        version="1.0.0",
        source="import",
        status="ready",
        labels=labels,
        metrics={},
        weights_ref=str(target),
        owner_id=user.id,
    )
    db.add(model)
    await db.commit()
    await db.refresh(model)
    return _model_json(model)


@router.delete("/{model_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_model(model_id: int, db: DbSession, user: CurrentUser) -> None:
    model = await db.get(Model, model_id)
    if model is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "模型不存在")
    if user.role != "superuser" and model.owner_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "模型不存在")
    running = await db.scalar(
        select(TrainingRun).where(
            TrainingRun.status.in_(("queued", "running")),
            TrainingRun.id == model.training_run_id,
        )
    )
    if running is not None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "训练还在跑，先等它结束")
    await db.delete(model)
    await db.commit()
