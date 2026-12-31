"""训练闭环接口：建训练、看进度、取消、下载权重、看日志。"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Header, Query, status
from fastapi.responses import FileResponse, PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import func, or_, select, update
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool

from app.api.deps import CurrentUser, DbSession, SuperUser
from app.api.list_query import ListQueryParam, paginate, training_spec
from app.core.constants import TRAINING_LAST_PARAMS_KEY
from app.core.i18n import api_error, api_error_from
from app.db.base import async_session_factory
from app.models import Project, TrainingRun, User
from app.services import base_models, retention, system_settings, training
from app.services.access import get_visible_project
from app.services.training_log import tail_log
from app.services.workers import lock

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/trainings", tags=["trainings"])


# 允许透传给 ultralytics 的高级参数（白名单）。键名与训练参数同名，
# 值为 None 表示「不传，用 ultralytics 默认」，避免 null 覆盖掉它的默认值。
ADVANCED_ARGS = (
    "optimizer", "lr0", "lrf", "momentum", "weight_decay", "warmup_epochs", "patience",
    "cos_lr", "close_mosaic", "dropout", "seed", "cache", "amp", "deterministic",
    "single_cls", "rect",
    "hsv_h", "hsv_s", "hsv_v", "degrees", "translate", "scale", "shear", "perspective",
    "flipud", "fliplr", "mosaic", "mixup", "copy_paste", "pose", "kobj",
)

# 「记住上次参数」用的键（system_settings 里的一条配置，定义在 core.constants）
LAST_PARAMS_KEY = TRAINING_LAST_PARAMS_KEY

# 需要被记住 / 回填的字段 = 表单里填过的全部参数。
# 刻意不含三个：
#   name       —— 每次训练的名字都不同，回填反而要改；
#   project_id —— 也就是「数据集」，换个项目就该重选，不能沿用；
#   device     —— 前端硬编码 "0"，用户改不了。
PERSISTED_FIELDS = (
    "base_model", "epochs", "imgsz", "batch", "val_split", "include_empty", *ADVANCED_ARGS,
)


class UpdateTrainingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str | None = Field(default=None, min_length=1, max_length=128, pattern=r"^[^\x00-\x1f\x7f]+$")
    assignee_id: int | None = Field(default=None, gt=0, le=2**63 - 1, strict=True)

    @model_validator(mode="after")
    def validate_patch(self) -> UpdateTrainingRequest:
        if not self.model_fields_set or ("name" in self.model_fields_set and self.name is None):
            raise ValueError("Expected a training name or assignee_id")
        return self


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
    include_empty: bool = True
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
    pose: float | None = Field(default=None, ge=0, le=100)
    kobj: float | None = Field(default=None, ge=0, le=100)
    copy_paste: float | None = Field(default=None, ge=0, le=1)

    def to_train_args(self) -> dict:
        """只取显式给过值的白名单键。"""
        data = self.model_dump()
        return {key: data[key] for key in ADVANCED_ARGS if data.get(key) is not None}


def _persisted_params(payload: TrainRequest) -> dict:
    """写进 ``training.last_params`` 的快照。

    只留用户真的给过值的字段：高级参数为 None 表示「用 ultralytics 默认」，
    存成 null 与不存等价，去掉能让这条配置小一半。
    """
    data = payload.model_dump()
    return {key: data[key] for key in PERSISTED_FIELDS if data.get(key) is not None}


def _merge_defaults(stored: dict | None) -> dict:
    """已存参数 + 内置默认值 → 完整参数（创建页预填用）。

    兼容口径由产品定：**缺字段用默认值、多余字段忽略**。越界/类型不对的值
    视同没存（只丢那一项，不整份丢弃），因此这里用「逐轮剔除报错字段」的写法，
    而不是一次性全盘校验——否则一行脏数据会让所有参数都回到出厂值。

    「内置默认值」不再单独维护一份常量：`TrainRequest(project_id=0)` 的字段默认
    就是它，两处若各写一遍迟早对不上。
    """
    candidate = {
        key: value
        for key, value in (stored or {}).items()
        if key in PERSISTED_FIELDS and value is not None
    }
    while True:
        try:
            model = TrainRequest(project_id=0, **candidate)
            break
        except ValidationError as exc:
            bad = {str(err["loc"][0]) for err in exc.errors() if err["loc"]} & set(candidate)
            if not bad:
                # 报错不指向任何字段（例如整体不是对象）→ 整份不可信，回默认值
                candidate = {}
                model = TrainRequest(project_id=0)
                break
            for key in bad:
                candidate.pop(key, None)
    return {key: getattr(model, key) for key in PERSISTED_FIELDS}


def _require_run_owner(run: TrainingRun, user: User) -> None:
    """改名 / 停止 / 删除的额外一档校验：只有发起人或管理员能干预。

    可见性（services/access.py）回答的是「能不能看到」——同项目的其他成员
    可以看进度、看日志、下权重，但不能停别人的训练，更不能删。
    """
    if user.role == "superuser" or run.owner_id == user.id:
        return
    raise api_error(status.HTTP_403_FORBIDDEN, "training.not_owner")


def _run_json(
    run: TrainingRun,
    project_name: str | None = None,
    owner_name: str | None = None,
    assignee_name: str | None = None,
) -> dict:
    config = run.config or {}
    return {
        "id": run.id,
        "name": run.name,
        "project_id": run.project_id,
        # 项目还在就用库里的名字（改名后立刻生效），项目删了就用建训练时存的快照
        "project_name": project_name or run.project_name or None,
        # 列表卡片上「Started by <谁>」用；形状对齐 CVAT 的 `owner.username`
        "owner": {"username": owner_name or ""},
        "assignee": {"id": run.assignee_id, "username": assignee_name} if assignee_name else None,
        "status": run.status,
        "phase": run.phase,
        "termination_reason": run.termination_reason,
        "progress": run.progress,
        "message": run.message,
        "cancelled": run.termination_reason == "cancelled"
        or (run.message or "").strip() == training.CANCELLED_MESSAGE,
        "metrics": run.metrics or {},
        "resource_peaks": run.resource_peaks or {},
        "config": {
            k: config.get(k)
            for k in (
                "epochs",
                "imgsz",
                "batch",
                "val_split",
                "include_empty",
                "device",
                "classes",
                "frames",
                "storage",
                "copy_warning",
                "task",
                "base_model",
            )
        },
        # 训练时实际生效的高级参数（回显用；None 的键在写库时就被剔掉了）
        "train_args": config.get("train_args") or {},
        "base_model": run.base_model,
        "has_weights": bool(run.weights_ref),
        "onnx_status": run.onnx_status,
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
        # 项目已被删除（project_id → NULL）：只留发起人自己能看到这次训练。
        # 对其他人保持 404，不暴露「这里曾经有过一个项目」。
        if run.owner_id == user.id:
            return run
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
    items = [item for item in await run_in_threadpool(base_models.catalog_json) if item["builtin"]]
    return {
        "base_models": [{"name": item["name"], "label": item["label"]} for item in items],
        "gpu": await run_in_threadpool(_gpu_hint),
    }


@router.get("/base-models")
async def list_base_models(_: CurrentUser) -> dict:
    """下拉框用的基座权重目录（含本地是否已下载）。

    只读、只要求登录：目录是全局的，不含任何用户数据。
    """
    return {"items": await run_in_threadpool(base_models.catalog_json)}


@router.post("/base-models/{name}/download")
async def download_base_model(name: str, _: CurrentUser) -> dict:
    """下载一个基座权重到 models_root。已存在时直接返回（幂等）。"""
    try:
        path = await run_in_threadpool(base_models.download, name)
    except base_models.BaseModelError as exc:
        raise api_error_from(status.HTTP_400_BAD_REQUEST, exc) from exc
    return {
        "name": name,
        "available": True,
        "size_bytes": (await run_in_threadpool(path.stat)).st_size,
    }


@router.get("/defaults")
async def training_defaults(db: DbSession, _: SuperUser) -> dict:
    """创建训练页的预填参数（仅管理员）。

    返回「上次成功创建时提交的参数」与内置默认值合并后的**完整**参数：
    缺字段已经由这里补齐，前端不做缺字段回退，只负责赋值。
    从未创建过训练时就是一份内置默认值。

    路径必须排在 ``/{run_id}`` 之前，否则会被当成 run_id 解析成 422。
    """
    stored = await system_settings.get(db, LAST_PARAMS_KEY)
    return {"params": _merge_defaults(stored)}


def _gpu_hint() -> dict:
    """给前端一个轻量提示：有没有 CUDA 可用。

    本项目只允许 GPU（见 app/services/gpu.py），前端据 cuda 字段直接禁用
    「新建训练」按钮，而不是让用户提交后再吃一个 400。这里只查询不抛异常，
    否则页面上的训练列表也会打不开。

    阻塞函数（会 `import torch`），调用方必须 `run_in_threadpool`。
    """
    from app.services.gpu import device_hint

    return device_hint()


async def _usernames(db: DbSession, ids: set[int]) -> dict[int, str]:
    if not ids:
        return {}
    rows = await db.execute(select(User.id, User.username).where(User.id.in_(ids)))
    return dict(rows.all())


@router.get("")
async def list_trainings(
    db: DbSession,
    user: CurrentUser,
    params: ListQueryParam,
    project_id: int | None = Query(default=None),
) -> dict:
    """训练列表：分页 / 搜索 / JSONLogic 过滤 / 排序对齐 list_query 契约。"""
    # 必须 outerjoin：superuser 也要用项目当前名字覆盖快照（改名立刻生效），
    # 而项目删掉后 project_id 为 NULL 的行仍要出现，退回 project_name 快照。
    stmt = select(TrainingRun).outerjoin(Project, Project.id == TrainingRun.project_id)
    if project_id is not None:
        await get_visible_project(project_id, db, user)
        stmt = stmt.where(TrainingRun.project_id == project_id)
    elif user.role != "superuser":
        # 可见性 = 「项目对我可见」（owner / assignee，与 access.py 同口径）
        #       或「这次训练是我发起的」。
        # 必须是 outerjoin：项目删掉后 project_id 为 NULL 的行也得出现，
        # 否则「删项目保留训练记录」对发起人等于没保留。
        stmt = stmt.where(
            or_(
                Project.owner_id == user.id,
                Project.assignee_id == user.id,
                TrainingRun.owner_id == user.id,
            )
        )

    visible = stmt
    total, runs = await paginate(db, visible, params, training_spec())
    # Queue counts and ranks ignore table filters, as before, but respect project and access scope.
    queue = visible.where(TrainingRun.status == "queued")
    waiting = await db.scalar(queue.with_only_columns(func.count(TrainingRun.id)))
    positions = {}
    queued_ids = [r.id for r in runs if r.status == "queued"]
    if queued_ids:
        ranked = queue.with_only_columns(
            TrainingRun.id,
            func.row_number().over(order_by=(TrainingRun.created_at, TrainingRun.id)).label("pos"),
        ).subquery()
        positions = dict((await db.execute(
            select(ranked.c.id, ranked.c.pos).where(ranked.c.id.in_(queued_ids))
        )).all())
    current = (await db.execute(
        stmt.outerjoin(User, User.id == TrainingRun.owner_id).where(TrainingRun.status == "running")
        .with_only_columns(TrainingRun.id, TrainingRun.name, TrainingRun.phase,
                           Project.name.label("project"), User.username.label("owner"), TrainingRun.created_at)
    )).mappings().first()
    running = {**current, "created_at": current["created_at"].isoformat()} if current else None

    project_ids = {r.project_id for r in runs if r.project_id}
    names: dict[int, str] = {}
    if project_ids:
        rows = await db.scalars(select(Project).where(Project.id.in_(project_ids)))
        names = {p.id: p.name for p in rows}

    user_ids = {uid for r in runs for uid in (r.owner_id, r.assignee_id) if uid}
    users = await _usernames(db, user_ids)

    return {
        "count": total,
        "queue": {"waiting": waiting, "running": running},
        "results": [
            {**_run_json(r, names.get(r.project_id or 0), users.get(r.owner_id), users.get(r.assignee_id)),
             "queue_position": positions.get(r.id)} for r in runs
        ],
    }


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_training(
    payload: TrainRequest, db: DbSession, user: SuperUser,
    idempotency_key: str | None = Header(None, min_length=1, max_length=128, pattern=r"^[!-~]+$"),
) -> dict:
    """建训练：**仅管理员**。

    `SuperUser` 依赖在解析 body 之前就抛 403（auth.admin_required），所以非管理员
    即使送了不合法的参数也只会拿到 403，且不会产生任何 training_runs 行。
    """
    project = await get_visible_project(payload.project_id, db, user)
    try:
        run = await training.create_run(
            db,
            project=project,
            user=user,
            params=training.TrainParams(
                base_model=payload.base_model,
                epochs=payload.epochs,
                imgsz=224 if "imgsz" not in payload.model_fields_set and payload.base_model.endswith("-cls.pt") else payload.imgsz,
                batch=payload.batch,
                device=payload.device,
                name=payload.name,
                val_split=payload.val_split,
                include_empty=payload.include_empty,
                train_args=payload.to_train_args(),
            ),
            # 与创建训练同一个事务：训练没建成就不会写（见 services/training.py）
            last_params=_persisted_params(payload),
            idempotency_key=idempotency_key,
        )
    except training.TrainingError as exc:
        conflict = exc.key in {"training.key_conflict", "training.project_busy", "training.queue_changed"}
        raise api_error_from(409 if conflict else 400, exc) from exc
    users = await _usernames(db, {run.assignee_id} if run.assignee_id else set())
    return _run_json(run, project.name, user.username, users.get(run.assignee_id))


@router.get("/preview")
async def preview(db: DbSession, user: SuperUser, project_id: int,
                  task: Literal["detect","segment","obb","pose","classify"]) -> dict:
    """Summarize project annotations without writing files. Export rechecks the snapshot."""
    from app.core.i18n import translate
    from app.services import skeleton, yolo
    await get_visible_project(project_id,db,user)
    result=dict(images=0,annotations=0,skipped=0,distribution={},keypoints=0,flip=False)
    try:
        tasks,jobs,_=await yolo._resolve_scope(db,"project",project_id)
        rows=await yolo._frame_rows(db,tasks,jobs)
        labels=await yolo._labels_for(db,tasks)
        if task=="pose":
            labels=[x for x in labels if x.type=="skeleton"]
            schema=await skeleton.pose_schema(db,labels)
            result.update(keypoints=schema["yaml"]["kpt_shape"][0],flip=bool(schema["yaml"].get("flip_idx")))
        by_id={x.id:x.name for x in labels}
        samples={}
        owners={}
        for row in rows:
            asset=row["asset"]
            if task=="classify":
                matched=list(row["tags"])
                if matched:
                    digest=asset.sha256 or asset.id
                    if len(matched)>1 or owners.setdefault(digest,matched[0])!=matched[0]:
                        raise yolo.DatasetError("dataset.cls_conflict",task=row["task_id"],frame=row["frame"])
                    samples.setdefault(matched[0],set()).add(digest)
            else:
                matched=[x.label_id for x in row["shapes"] if not x.outside and x.label_id in by_id and
                         (x.type=="skeleton" if task=="pose" else x.type in ("rectangle","polygon","ellipse","mask"))]
            if not matched:
                result["skipped"]+=1
                continue
            result["images"]+=1
            result["annotations"]+=len(matched)
            for lid in set(matched):
                name=by_id[lid]
                result["distribution"][name]=result["distribution"].get(name,0)+1
        if not result["annotations"]:
            result["error"]=translate("training.no_annotations")
        for lid,hashes in samples.items():
            if len(hashes)<2:
                result["error"]=translate("dataset.cls_samples",name=by_id[lid])
                break
    except yolo.DatasetError as exc:
        result["error"]=translate(exc.key,**exc.params)
    return result


@router.get("/projects")
async def training_projects(
    db: DbSession, _: SuperUser,
    search: str = Query("", max_length=256),
    project_id: int | None = Query(None, gt=0),
) -> dict:
    """训练选择器只读当前十个项目，不加载任务、图像、标签或历史记录。"""
    candidates = select(Project.id, Project.name)
    if project_id is not None:
        candidates = candidates.where(Project.id == project_id)
    elif search.strip():
        candidates = candidates.where(Project.name.icontains(search.strip(), autoescape=True))
    projects = candidates.order_by(Project.id.desc()).limit(10).subquery()
    rows = await db.execute(
        select(projects.c.id, projects.c.name, TrainingRun.status, TrainingRun.phase)
        .outerjoin(TrainingRun, (TrainingRun.project_id == projects.c.id)
                   & TrainingRun.status.in_(("queued", "running")))
        .order_by(projects.c.id.desc())
    )
    return {"results": [dict(row) for row in rows.mappings()]}


@router.get("/active")
async def active_trainings(db: DbSession, user: CurrentUser) -> dict:
    visible = select(TrainingRun).outerjoin(Project, Project.id == TrainingRun.project_id)
    if user.role != "superuser":
        visible = visible.where(
            or_(
                TrainingRun.owner_id == user.id,
                Project.owner_id == user.id,
                Project.assignee_id == user.id,
            )
        )
    active = await db.scalar(visible.where(TrainingRun.status.in_(("running", "queued")))
        .order_by((TrainingRun.status == "running").desc(), TrainingRun.created_at, TrainingRun.id).limit(1))
    count, latest = (
        await db.execute(
            visible.with_only_columns(func.count(TrainingRun.id), func.max(TrainingRun.id))
        )
    ).one()
    return {
        "revision": f"{count}:{latest}",
        "active": {
            "id": active.id,
            "progress": active.progress,
            "metrics": active.metrics,
            "resource_peaks": active.resource_peaks or {},
            "message": active.message,
            "status": active.status,
            "phase": active.phase,
            "copy_warning": bool((active.config or {}).get("copy_warning")),
        }
        if active
        else None,
    }


@router.get("/{run_id}")
async def get_training(run_id: int, db: DbSession, user: CurrentUser) -> dict:
    run = await _get_visible_run(db, user, run_id)
    project = await db.get(Project, run.project_id) if run.project_id else None
    users = await _usernames(db, {uid for uid in (run.owner_id, run.assignee_id) if uid})
    return _run_json(
        run, project.name if project else None, users.get(run.owner_id), users.get(run.assignee_id)
    )


@router.patch("/{run_id}")
async def update_training(
    run_id: int, payload: UpdateTrainingRequest, db: DbSession, user: CurrentUser
) -> dict:
    run = await _get_visible_run(db, user, run_id)
    _require_run_owner(run, user)
    fields = payload.model_dump(exclude_unset=True)
    result = {}
    if "assignee_id" in fields:
        result["assignee"] = None
        if payload.assignee_id is not None:
            username = await db.scalar(
                select(User.username)
                .where(User.id == payload.assignee_id, User.is_active.is_(True))
                .with_for_update(read=True, key_share=True)
            )
            if not username:
                raise api_error(status.HTTP_400_BAD_REQUEST, "engine.assignee_not_found")
            result["assignee"] = {"id": payload.assignee_id, "username": username}
    if "name" in fields:
        result["name"] = fields["name"]
    updated = await db.scalar(
        update(TrainingRun).where(TrainingRun.id == run_id).values(**fields).returning(TrainingRun.id)
    )
    if updated is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "training.not_found")
    await db.commit()
    return result


@router.post("/{run_id}/cancel")
async def cancel_training(run_id: int, db: DbSession, user: CurrentUser) -> dict:
    run = await _get_visible_run(db, user, run_id)
    _require_run_owner(run, user)
    try:
        await training.cancel_run(db, run)
    except training.TrainingError as exc:
        raise api_error_from(409, exc) from exc
    users = await _usernames(db, {run.assignee_id} if run.assignee_id else set())
    return _run_json(run, assignee_name=users.get(run.assignee_id))


@router.get("/{run_id}/log", response_class=PlainTextResponse)
async def training_log(run_id: int, db: DbSession, user: CurrentUser) -> str:
    await _get_visible_run(db, user, run_id)
    path = training.run_dir(run_id) / "train.log"
    result = await run_in_threadpool(tail_log, path)
    return "\n".join(result["text"].splitlines())


@router.get("/{run_id}/log/tail")
async def training_tail(
    run_id: int,
    db: DbSession,
    user: CurrentUser,
    offset: int | None = Query(None, ge=0),
    generation: str | None = None,
) -> dict:
    await _get_visible_run(db, user, run_id)
    return await run_in_threadpool(
        tail_log, training.run_dir(run_id) / "train.log", offset, generation
    )


@router.get("/{run_id}/weights")
async def download_weights(run_id: int, db: DbSession, user: CurrentUser) -> FileResponse:
    run = await _get_visible_run(db, user, run_id)
    if (
        not await lock(db, f"run:{run_id}", shared=True)
        or not run.weights_ref
        or not await run_in_threadpool(Path(run.weights_ref).is_file)
    ):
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
    return await run_in_threadpool(training.cached_metrics, run)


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
    lease = async_session_factory()
    try:
        path = await training.export_onnx_async(
            db, run, allow_retry_failed=True, run_lease=lease
        )
        assert path is not None
        size_bytes = (await run_in_threadpool(path.stat)).st_size
    except training.TrainingError as exc:
        raise api_error_from(status.HTTP_400_BAD_REQUEST, exc) from exc
    finally:
        await lease.close()
    return {
        "format": "onnx",
        "file": path.name,
        "size_bytes": size_bytes,
    }


@router.get("/{run_id}/onnx")
async def download_onnx(run_id: int, db: DbSession, user: CurrentUser) -> FileResponse:
    run = await _get_visible_run(db, user, run_id)
    lease = async_session_factory()
    try:
        path = await training.export_onnx_async(
            db, run, allow_retry_failed=True, run_lease=lease
        )
        assert path is not None
    except training.TrainingError as exc:
        await lease.close()
        raise api_error_from(status.HTTP_400_BAD_REQUEST, exc) from exc
    except BaseException:
        await lease.close()
        raise
    try:
        return FileResponse(
            path,
            filename=f"{run.name}_{run.id}.onnx",
            media_type="application/octet-stream",
            background=BackgroundTask(lease.close),
        )
    except BaseException:
        await lease.close()
        raise


@router.delete("/{run_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_training(run_id: int, db: DbSession, user: CurrentUser) -> None:
    run = await _get_visible_run(db, user, run_id)
    _require_run_owner(run, user)
    if run.status in ("queued", "running"):
        # 409 而不是 400：请求本身没毛病，是对象当前状态不允许删（训练还在写 run_<id>/）
        raise api_error(status.HTTP_409_CONFLICT, "training.in_progress")
    reason = await retention.remove(db, run, automatic=False)
    if reason:
        logger.warning("Refused deletion run=%s reason=%s", run_id, reason)
        raise api_error(409, "training.in_progress")
