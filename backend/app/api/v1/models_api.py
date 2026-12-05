"""模型管理：列出 / 导入 ONNX、pt 权重 / 删除。

导入的模型直接进 `models` 表，随后会出现在自动标注的模型下拉里
（`/api/lambda/functions`），不需要重启服务。SAM 权重会按 interactor
收下，出现在标注页的「交互器」页签里。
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
MAX_BYTES = 2 * 1024 * 1024 * 1024  # 2GB，够放最大的 YOLO 权重和 sam2.1_l

# sam_b / sam2.1_t / mobile_sam 这类命名；"sample.pt" 不会误判
_SAM_STEM = re.compile(r"^(mobile[_-]?sam|sam\d*([._-][a-z0-9]+)*)$")


def _safe_stem(name: str) -> str:
    stem = Path(name).stem
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", stem).strip("-.")
    return cleaned or "model"


def _model_json(model: Model) -> dict:
    return {
        "id": model.id,
        "name": model.name,
        "model_type": model.model_type,
        "kind": getattr(model, "kind", None) or "detector",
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


def _inspect_weights(path: str) -> tuple[str, str, list[str]]:
    """认权重是检测器还是交互式分割器（SAM），顺带读类别名。

    SAM 权重没有类别概念，labels 留空；它走的是标注页「交互器」页签，
    不参与自动标注的标签映射。
    """
    if _SAM_STEM.match(Path(path).stem.lower()):
        from ultralytics import SAM

        SAM(path)  # 只验证能不能加载，加载不了就交给下面的异常处理
        return "sam", "interactor", []

    from ultralytics import YOLO

    try:
        model = YOLO(path, task="detect")
    except Exception as yolo_error:
        # 不是 YOLO 就再给 SAM 一次机会（文件名不规范时的兜底）
        from ultralytics import SAM

        try:
            SAM(path)
        except Exception:
            raise yolo_error from None
        return "sam", "interactor", []

    names = model.names or {}
    if isinstance(names, dict):
        return "yolo", "detector", [str(names[key]) for key in sorted(names)]
    return "yolo", "detector", [str(name) for name in names]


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
        model_type, kind, labels = await run_in_threadpool(_inspect_weights, str(target))
    except Exception as exc:  # noqa: BLE001 权重坏了要给出可读的原因
        target.unlink(missing_ok=True)
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, f"读不出这个权重的类别信息：{exc}"
        ) from exc

    model = Model(
        name=(name.strip() or Path(filename).stem)[:128],
        model_type=model_type,
        kind=kind,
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
    weights = model.weights_ref
    await db.delete(model)
    await db.commit()

    if weights:
        from app.services import sam

        sam.forget(weights)  # 顺手把常驻的 SAM 引擎和显存放掉
