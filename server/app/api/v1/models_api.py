"""模型管理：列出 / 导入 ONNX、pt 权重 / 删除 / 封面。

导入的模型直接进 `models` 表，随后会出现在自动标注的模型下拉里
（`/api/lambda/functions`），不需要重启服务。SAM 权重会按 interactor
收下，出现在标注页的「交互器」页签里。

封面（cover）对齐 CVAT 的预览协议：模型页卡片调 `GET /models/{id}/preview`
取图，没有封面时返回 204，前端退回空占位。
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, File, Form, Response, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from app.api.deps import CurrentUser, DbSession
from app.core.config import settings
from app.core.i18n import api_error, translate
from app.models import Model, TrainingRun

router = APIRouter(prefix="/models", tags=["models"])

ALLOWED_SUFFIXES = {".onnx", ".pt"}
MAX_BYTES = 2 * 1024 * 1024 * 1024  # 2GB，够放最大的 YOLO 权重和 sam2.1_l

# 封面只收浏览器能直接显示的位图；8MB 足够放一张 3:2 的高清截图
COVER_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}
MAX_COVER_BYTES = 8 * 1024 * 1024
_COVER_MEDIA = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}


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
        # 是否有封面；图片本身走 GET /models/{id}/preview
        "cover": bool(model.cover),
        "training_run_id": model.training_run_id,
        "owner_id": model.owner_id,
        "created_at": model.created_at.isoformat() if model.created_at else None,
    }


def _covers_root() -> Path:
    root = Path(settings.covers_root)
    root.mkdir(parents=True, exist_ok=True)
    return root


def _cover_path(cover: str) -> Path | None:
    """cover 字段只存文件名，落盘位置固定在 covers_root，杜绝目录穿越。"""
    if not cover:
        return None
    name = Path(cover).name
    path = _covers_root() / name
    return path if path.is_file() else None


async def _store_cover(model_id: int, cover: UploadFile) -> str:
    suffix = Path(cover.filename or "").suffix.lower()
    if suffix not in COVER_SUFFIXES:
        raise api_error(
            status.HTTP_400_BAD_REQUEST,
            "model.cover_suffix",
            allowed=", ".join(sorted(COVER_SUFFIXES)),
            suffix=suffix or translate("common.no_suffix"),
        )
    data = await cover.read()
    if not data:
        raise api_error(status.HTTP_400_BAD_REQUEST, "model.cover_empty")
    if len(data) > MAX_COVER_BYTES:
        raise api_error(status.HTTP_400_BAD_REQUEST, "model.cover_too_large")

    name = f"{model_id}{suffix}"
    (_covers_root() / name).write_bytes(data)
    # 换格式时把同一个模型的旧文件清掉，避免 7.png 和 7.jpg 同时存在
    for old in _covers_root().glob(f"{model_id}.*"):
        if old.name != name:
            old.unlink(missing_ok=True)
    return name


async def _get_model(db: DbSession, user: CurrentUser, model_ref: int | str) -> Model:
    """按主键或函数 id 取模型。

    前端 MLModel.id 是 `/api/lambda/functions` 下发的函数 id（形如
    `segment-anything-2-0-7`，末尾是主键），预览接口必须两种都认，否则
    卡片取封面会 422，永远显示占位。
    """
    if isinstance(model_ref, str):
        from app.services.inference import parse_function_id

        model_id = parse_function_id(model_ref)
    else:
        model_id = model_ref
    if model_id is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "model.not_found")

    model = await db.get(Model, model_id)
    if model is None or (user.role != "superuser" and model.owner_id not in (None, user.id)):
        raise api_error(status.HTTP_404_NOT_FOUND, "model.not_found")
    return model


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
    cover: Annotated[UploadFile | None, File()] = None,
) -> dict:
    filename = file.filename or "model.onnx"
    suffix = Path(filename).suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        raise api_error(
            status.HTTP_400_BAD_REQUEST,
            "model.weight_suffix",
            allowed=", ".join(sorted(ALLOWED_SUFFIXES)),
            suffix=suffix or translate("common.no_suffix"),
        )

    data = await file.read()
    if not data:
        raise api_error(status.HTTP_400_BAD_REQUEST, "model.file_empty")
    if len(data) > MAX_BYTES:
        raise api_error(status.HTTP_400_BAD_REQUEST, "model.file_too_large")

    root = Path(settings.models_root)
    root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    target = root / f"{stamp}_{_safe_stem(filename)}{suffix}"
    target.write_bytes(data)

    try:
        model_type, kind, labels = await run_in_threadpool(_inspect_weights, str(target))
    except Exception as exc:  # noqa: BLE001 权重坏了要给出可读的原因
        target.unlink(missing_ok=True)
        raise api_error(
            status.HTTP_400_BAD_REQUEST, "model.weight_unreadable", error=exc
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
    await db.flush()  # 先拿主键，封面文件名用 {id}.{ext}
    if cover is not None and cover.filename:
        model.cover = await _store_cover(model.id, cover)
    await db.commit()
    await db.refresh(model)
    return _model_json(model)


@router.get("/{model_id}/preview")
async def model_preview(model_id: str, db: DbSession, user: CurrentUser) -> Response:
    """卡片封面。协议对齐 CVAT 的 `functions/{id}/preview`：

    - 有封面：200 + 图片字节
    - 没封面：204，前端退回空占位（灰底大图标）

    `model_id` 可以是主键 `7`，也可以是函数 id `segment-anything-2-0-7`
    （前端 MLModel.id 就是后者）。
    """
    model = await _get_model(db, user, model_id)
    path = _cover_path(model.cover)
    if path is None:
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    return FileResponse(
        path,
        media_type=_COVER_MEDIA.get(path.suffix.lower(), "application/octet-stream"),
        headers={"Cache-Control": "private, max-age=60"},
    )


@router.put("/{model_id}/cover")
async def set_model_cover(
    model_id: str,
    db: DbSession,
    user: CurrentUser,
    cover: Annotated[UploadFile, File()],
) -> dict:
    model = await _get_model(db, user, model_id)
    model.cover = await _store_cover(model.id, cover)
    await db.commit()
    await db.refresh(model)
    return _model_json(model)


@router.delete("/{model_id}/cover", status_code=status.HTTP_204_NO_CONTENT)
async def clear_model_cover(model_id: str, db: DbSession, user: CurrentUser) -> None:
    model = await _get_model(db, user, model_id)
    path = _cover_path(model.cover)
    if path is not None:
        path.unlink(missing_ok=True)
    model.cover = ""
    await db.commit()


@router.delete("/{model_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_model(model_id: str, db: DbSession, user: CurrentUser) -> None:
    model = await _get_model(db, user, model_id)
    running = await db.scalar(
        select(TrainingRun).where(
            TrainingRun.status.in_(("queued", "running")),
            TrainingRun.id == model.training_run_id,
        )
    )
    if running is not None:
        raise api_error(status.HTTP_400_BAD_REQUEST, "model.training_running")
    weights = model.weights_ref
    cover = _cover_path(model.cover)
    await db.delete(model)
    await db.commit()

    if cover is not None:
        cover.unlink(missing_ok=True)
    if weights:
        from app.services import sam

        sam.forget(weights)  # 顺手把常驻的 SAM 引擎和显存放掉
