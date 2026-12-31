"""模型管理：列出 / 导入 ONNX、pt 权重 / 删除 / 封面。

导入的模型直接进 `models` 表，随后会出现在自动标注的模型下拉里
（`/api/lambda/functions`），不需要重启服务。SAM 权重会按 interactor
收下，出现在标注页的「交互器」页签里。

封面（cover）对齐 CVAT 的预览协议：模型页卡片调 `GET /models/{id}/preview`
取图，没有封面时返回 204，前端退回空占位。

系统自带模型的判定：`models.source == 'builtin'`。这个字段本来就在 CHECK 约束里
（`ck_models_source`），且只有 `services/builtin_models.py` 会写它；导入 / 训练产物
分别是 `import` / `training`。因此不新增布尔列（见 decisions.md 阶段 4）。
"""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, File, Form, Response, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from app.api.deps import CurrentUser, DbSession
from app.core.config import settings
from app.core.i18n import api_error, translate
from app.models import Model, Request, TrainingRun, User
from app.services import model_paths
from app.services.yolo_runtime import runtime

logger = logging.getLogger(__name__)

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


def _is_system(model: Model) -> bool:
    """系统自带模型（界面上的 AIHUB 卡片）：`source='builtin'`。

    不用 `owner_id is None` 判断：那只是内置模型的**结果**，不是语义标记；
    将来若允许「无属主的公共模型」，owner 判据会把它们一起保护起来。
    """
    return (model.source or "") == "builtin"


def _model_json(model: Model, owner_name: str = "") -> dict:
    system = _is_system(model)
    return {
        "id": model.id,
        "name": model.name,
        "model_type": model.model_type,
        "kind": getattr(model, "kind", None) or "detector",
        "version": model.version,
        "source": model.source,
        # 卡片与弹窗上的第一个标签：系统自带 → AIHUB；用户上传 → 上传者用户名
        # （多人共用一套部署时，一眼看出这份权重是谁传的）。
        # 语义照 CVAT 的 provider（谁提供这份模型），前端直接展示，不再二次判断。
        "provider": "AIHUB" if system else (owner_name or "AIHUB"),
        # CVAT 的形状：在前端是 `model.owner`（取值 `owner.username`）
        "owner": {"username": owner_name or ""},
        # 卡片上的型号标签（yolo11n-seg / sam2.1_t）；空则前端退回 provider
        "family": getattr(model, "family", "") or "",
        # 前端据此隐藏「删除」入口（后端另有 403 兜底，双重保护）
        "is_system": system,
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
    """cover 字段只存文件名，按「用户数据 → 镜像内置」两级查找，杜绝目录穿越。

    用户那份在前：管理后台上传的新封面写 `covers_root`，能盖掉镜像里的出厂封面；
    内置模型不传封面时就用镜像自带那张（`builtin_models_root/covers`）。
    """
    return model_paths.find_cover(cover)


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


async def _get_model(
    db: DbSession, user: CurrentUser, model_ref: int | str, *, owner_check: bool = True
) -> Model:
    """按主键或函数 id 取模型。

    前端 MLModel.id 是 `/api/lambda/functions` 下发的函数 id（形如
    `segment-anything-2-0-7`，末尾是主键），预览接口必须两种都认，否则
    卡片取封面会 422，永远显示占位。

    ``owner_check=False`` 供删除接口使用：删除要区分「不存在（404）」与
    「别人的模型（403）」，不能像读接口那样把越权伪装成 404（见阶段 4 测试）。
    """
    if isinstance(model_ref, str):
        from app.services.inference import parse_function_id

        model_id = parse_function_id(model_ref)
    else:
        model_id = model_ref
    if model_id is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "model.not_found")

    model = await db.get(Model, model_id)
    if model is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "model.not_found")
    if owner_check and user.role != "superuser" and model.owner_id not in (None, user.id):
        raise api_error(status.HTTP_404_NOT_FOUND, "model.not_found")
    return model


def _inspect_weights(path: str) -> tuple[str, str, list[str], str, str]:
    """认权重是检测器还是交互式分割器（SAM）、读类别名、型号标签与任务类型。

    型号标签（`family`）取 ckpt 里的 `train_args.model`——Ultralytics 在那里记的是
    训练用的 yaml 名，比如 `yolo11n-seg.yaml`，去掉扩展名正好是用户认得的
    `yolo11n-seg`。ONNX 没有这个字段，退回文件名 stem（`best` 之类就只好留空）。

    第五项是 ultralytics 的 `task`（detect / segment / obb / classify）：`labels_v2` 靠它
    决定输出形状或图像标签。必须显式存下来——onnx 导出件既没有
    `train_args`、stem 又常常叫 `best`，只靠 family 猜不出是不是分割模型。

    SAM 权重没有类别概念，labels 留空；它走的是标注页「交互器」页签，
    不参与自动标注的标签映射。
    """
    stem = Path(path).stem
    from app.services.yolo_outputs import onnx_metadata, output_type

    if Path(path).suffix.lower() == ".onnx":
        task, labels, _ = onnx_metadata(path)
        return "yolo", "detector", labels, stem, task
    if _SAM_STEM.match(stem.lower()):
        from ultralytics import SAM

        SAM(path)  # 只验证能不能加载，加载不了就交给下面的异常处理
        return "sam", "interactor", [], stem, ""

    from ultralytics import YOLO

    try:
        model = YOLO(path)
    except Exception as yolo_error:
        # 不是 YOLO 就再给 SAM 一次机会（文件名不规范时的兜底）
        from ultralytics import SAM

        try:
            SAM(path)
        except Exception:
            raise yolo_error from None
        return "sam", "interactor", [], stem, ""

    family = _family_of(model, stem)
    task = str(getattr(model, "task", ""))
    output_type(task)
    names = model.names or {}
    if isinstance(names, dict):
        return "yolo", "detector", [str(names[key]) for key in sorted(names)], family, task
    return "yolo", "detector", [str(name) for name in names], family, task


def _family_of(model: object, fallback_stem: str) -> str:
    """从 YOLO 对象里抠出 `yolo11n-seg` 这种型号名。

    优先 `ckpt['train_args']['model']`（训练时写进去的 yaml 名），
    其次文件 stem。取不到就返回空串——界面上会退回显示 provider，不会显示错东西。
    """
    ckpt = getattr(model, "ckpt", None) or {}
    args = ckpt.get("train_args") if isinstance(ckpt, dict) else None
    model_arg = (args or {}).get("model") if isinstance(args, dict) else None
    if isinstance(model_arg, str) and model_arg:
        candidate = Path(model_arg).stem
        if candidate and candidate.lower() not in {"best", "last", "model"}:
            return candidate
    if fallback_stem and fallback_stem.lower() not in {"best", "last", "model"}:
        return fallback_stem
    return ""



@router.get("")
async def list_models(db: DbSession, user: CurrentUser) -> dict:
    stmt = select(Model)
    if user.role != "superuser":
        stmt = stmt.where((Model.owner_id == user.id) | (Model.owner_id.is_(None)))
    models = list(await db.scalars(stmt.order_by(Model.id.desc())))

    owner_ids = {m.owner_id for m in models if m.owner_id}
    owners: dict[int, str] = {}
    if owner_ids:
        rows = await db.scalars(select(User).where(User.id.in_(owner_ids)))
        owners = {u.id: u.username for u in rows}

    return {
        "count": len(models),
        "results": [_model_json(m, owners.get(m.owner_id or 0, "")) for m in models],
    }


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

    # 只写**用户数据根**（随数据卷映射到宿主机），绝不写镜像层的内置目录：
    # 内置权重只由镜像构建期提供，运行期改它等于把系统模型变成用户数据。
    root = Path(settings.models_root)
    root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    target = root / f"{stamp}_{uuid4().hex}_{_safe_stem(filename)}{suffix}"
    target.write_bytes(data)

    try:
        model_type, kind, labels, family, task = await run_in_threadpool(_inspect_weights, str(target))
        if task=="pose":
            from app.services.yolo_outputs import pose_metadata
            keypoints=await run_in_threadpool(pose_metadata,str(target),labels)
    except Exception as exc:  # noqa: BLE001 权重坏了要给出可读的原因
        target.unlink(missing_ok=True)
        raise api_error(
            status.HTTP_400_BAD_REQUEST, "model.weight_unreadable", error=exc
        ) from exc

    metrics = {"task": task} if task else {}
    if task=="pose":
        metrics["keypoints"]=keypoints
    if suffix == ".onnx":
        metrics["onnx_metadata_version"] = 1
    model = Model(
        name=(name.strip() or Path(filename).stem)[:128],
        model_type=model_type,
        kind=kind,
        family=family,
        version="1.0.0",
        source="import",
        status="ready",
        labels=labels,
        metrics=metrics,
        weights_ref=str(target),
        owner_id=user.id,
    )
    db.add(model)
    await db.flush()  # 先拿主键，封面文件名用 {id}.{ext}
    if cover is not None and cover.filename:
        model.cover = await _store_cover(model.id, cover)
    await db.commit()
    await db.refresh(model)
    return _model_json(model, user.username)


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


@router.delete("/{model_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_model(model_id: str, db: DbSession, user: CurrentUser) -> None:
    """删除模型（仅属主或超管，系统自带模型不可删）。

    三种拒绝场景，状态码按语义区分：

    403 —— 系统自带模型（`source='builtin'`）；别人的模型
    409 —— 正被运行中的训练 / 自动标注引用（删了会把任务弄坏，不是权限问题）

    磁盘清理在数据库提交**之后**做，失败只记日志：宁可留下一个孤儿文件，
    也不能因为 unlink 报错把已删的行回滚成「删了一半」。
    """
    async with runtime.admission:
        model = await _get_model(db, user, model_id, owner_check=False)
        if _is_system(model):
            raise api_error(status.HTTP_403_FORBIDDEN, "model.system_undeletable")
        if user.role != "superuser" and model.owner_id != user.id:
            raise api_error(status.HTTP_403_FORBIDDEN, "model.not_owner")

        ident = model.id
        if runtime.uses(ident) or ident in runtime.deleting:
            raise api_error(409, "model.in_use_inference", name=model.name)
        runtime.deleting.add(ident)
    try:
        await _delete_model(model, db, user)
    finally:
        runtime.deleting.discard(ident)


async def _delete_model(model: Model, db: DbSession, user: CurrentUser) -> None:

    in_use = await _model_in_use(db, model)
    if in_use is not None:
        raise api_error(status.HTTP_409_CONFLICT, f"model.in_use_{in_use}", name=model.name)

    weights = model.weights_ref
    cover = _cover_path(model.cover)
    if model.kind != "interactor":
        await db.commit()
        await runtime.clear("delete", model.id)
    await db.delete(model)
    await db.commit()

    # 先放掉常驻引擎（SAM 在 Windows 上会占着权重文件句柄，不释放就删不掉）
    if weights:
        try:
            from app.services import sam

            sam.forget(weights)
        except Exception:  # noqa: BLE001 释放失败不影响删除结果
            logger.warning("删除模型 %s 时释放 SAM 引擎失败", model.id, exc_info=True)
        try:
            Path(weights).unlink(missing_ok=True)
        except OSError:
            logger.warning("删除模型 %s 的权重文件失败：%s", model.id, weights, exc_info=True)
    if cover is not None:
        try:
            cover.unlink(missing_ok=True)
        except OSError:
            logger.warning("删除模型 %s 的封面文件失败：%s", model.id, cover, exc_info=True)


async def _model_in_use(db: DbSession, model: Model) -> str | None:
    """模型是否正被运行中的任务引用；返回 ``"training"`` / ``"inference"`` / None。

    三种引用关系，都对应本项目真实存在的数据：

    1. 模型是某次训练的产物，训练还排着/跑着 —— ``models.training_run_id``
       （训练完成**不再自动注册模型**，这条只对历史数据与手工建的记录生效）
    2. 有训练把它的权重当预训练起点 —— ``training_runs.base_model``（可能是
       绝对路径，也可能只是文件名，两种都认）
    3. 有自动标注请求正在用它 —— ``requests.output_path`` 存的就是函数 id
       （见 ``services/inference.py`` 创建 Request 处）
    """
    active = ("queued", "running")

    if model.training_run_id is not None:
        running_product = await db.scalar(
            select(TrainingRun.id).where(
                TrainingRun.status.in_(active), TrainingRun.id == model.training_run_id
            )
        )
        if running_product is not None:
            return "training"

    weights = (model.weights_ref or "").strip()
    if weights:
        name = Path(weights).name
        for run in await db.scalars(select(TrainingRun).where(TrainingRun.status.in_(active))):
            base = (run.base_model or "").strip()
            if base and (base == weights or Path(base).name == name):
                return "training"

        # 模型权重仍被某条训练记录当作产物路径引用（不限状态）：删模型会顺手
        # unlink 权重文件，把训练页的下载也弄坏。共享关系要么删训练、要么先脱钩。
        from app.services import weights as weights_service

        if await weights_service.referencing_training_run(db, weights) is not None:
            return "weights"

    from app.services.inference import function_id

    # requests 表的状态枚举与 training_runs 不同（见 ck_requests_status）：排队是 queued、
    # 执行中是 started。这里不能复用上面的 active。
    running_inference = await db.scalar(
        select(Request.id).where(
            Request.action == "autoannotate",
            Request.status.in_(("queued", "started")),
            Request.output_path == function_id(model),
        )
    )
    return "inference" if running_inference is not None else None
