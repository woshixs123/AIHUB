"""训练闭环服务：准备数据集 → 起训练子进程 → 同步进度 → 注册模型。"""

from __future__ import annotations

import asyncio
import csv
import json
import logging
import os
import subprocess
import sys
import threading
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.constants import TRAINING_LAST_PARAMS_KEY
from app.core.i18n import LocalizedError, get_locale, translate
from app.models import Dataset, Project, TrainingRun, User
from app.services import base_models, reclaim, system_settings, task_state, yolo
from app.services.system_monitor import monitor
from app.services.workers import lock

logger = logging.getLogger(__name__)
wakeup = asyncio.Event()
BACKEND_DIR = Path(__file__).resolve().parents[2]

# 取消后仍落在 status="failed"（对外只有 4 种状态），用 message 区分。
# 前端不再按这句中文文案判断，改为读 API 的 cancelled 字段（见 api/v1/trainings.py）。
# 稳定的英文常量：只用于服务端判断（api/v1/trainings.py 的 cancelled 字段），不参与展示
CANCELLED_MESSAGE = "Cancelled"


class TrainingError(LocalizedError):
    """训练相关的业务错误，接口层转 400。"""


@dataclass
class TrainParams:
    base_model: str = "yolo11n.pt"
    epochs: int = 50
    imgsz: int = 640
    batch: int = 8
    device: str = ""
    name: str = ""
    # 验证集占比（多标签分层抽样，见 services/stratify.py）；0 = 不划验证集
    val_split: float = yolo.DEFAULT_VAL_RATIO
    include_empty: bool = True
    # ultralytics 的高级参数（优化器 / 学习率 / 数据增强），已在接口层按白名单校验。
    # 只有非 None 的键会进 config.json，避免用 None 覆盖 ultralytics 的默认值。
    train_args: dict = field(default_factory=dict)


def run_dir(run_id: int) -> Path:
    return Path(settings.training_root) / f"run_{run_id}"


def _write_state(path: Path, payload: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def _resolve_weights(name: str) -> Path:
    """把前端传来的基座标识解析成绝对路径。

    两种写法都支持：catalog 名（`yolo11n.pt`，落在 models_root 下）与直接给路径
    （离线环境手动放了权重，旧版本就是这个用法）。裸文件名绝对不能原样交给
    `YOLO()`——它找不到就会下载到进程 cwd。
    """
    # 先查 catalog：否则 cwd 里残留的同名 .pt（旧版本下载到进程工作目录留下的）
    # 会被优先命中，用户以为在用 data/models 里那份，其实用的是另一份。
    if name in base_models.BY_NAME:
        try:
            return base_models.resolve(name)
        except base_models.BaseModelError as exc:
            raise TrainingError(exc.key, **exc.params) from exc
    candidate = Path(name)
    if candidate.is_file():
        return candidate.resolve()
    raise TrainingError("training.base_unknown", name=name)


# 权重文件名后缀 → 训练任务类型。ultralytics 的任务名就是 detect/segment/pose/obb/classify。
_TASK_BY_SUFFIX = {
    "-seg": "segment",
    "-pose": "pose",
    "-obb": "obb",
    "-cls": "classify",
}

# 现在能真正训起来的任务（= 有对应数据集导出格式）。
# pose 缺骨架标签、classify 缺图级类别目录，等格式做完再加。
SUPPORTED_TASKS = ("detect", "segment", "obb")


def _task_of(weights: Path) -> str:
    """从权重文件名推任务类型（`yolo11n-seg.pt` → segment）。

    后缀决定标签怎么写：分割要多边形、OBB 要旋转四点、检测只要框。
    目前只有 detect / segment 有数据集导出格式（见 services/yolo.py::SCHEMES），
    pose / classify 会在导出阶段被拒——创建页已按这个把这两类置灰，
    正常流程走不到这里。
    """
    stem = weights.stem.lower()
    for suffix, task in _TASK_BY_SUFFIX.items():
        if stem.endswith(suffix):
            return task
    return "detect"


async def _prepare_dataset(
    db: AsyncSession,
    project: Project,
    run: TrainingRun,
    task: str,
    val_split: float,
) -> tuple[Path, list[str], int, int]:
    """导出 YOLO 数据集，返回 (目录, 类别, 帧数, 标注数)。

    `save_images=False`：图片在导出目录里仍然存在，但那是硬链接（同卷零字节），
    只是**不打进 zip**。训练子进程直接读导出目录，读不到也无所谓——它要的就是
    磁盘上那份 `images/`（ultralytics 靠把 `/images/` 换成 `/labels/` 找标签路径）。
    用户那句「导出数据集只要 txt」落在这里：下载到的包里只有标签和数据清单。
    """
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    # 训练任务的 task 与导出 scheme 同名（detect / segment / obb），直接透传
    try:
        result = await yolo.export_dataset(
            db,
            source_type="project",
            source_id=project.id,
            save_images=False,
            build_archive=False,
            scheme=task,
            filename=f"train_p{project.id}_{stamp}.zip",
            val_ratio=val_split,
            include_empty=run.config["include_empty"],
        )
    except yolo.DatasetError as exc:
        raise TrainingError(exc.key, **exc.params) from exc
    dataset = Dataset(
        name=result.name,
        purpose="training",
        source_type="project",
        source_id=project.id,
        export_dir=str(result.export_dir),
        classes=result.classes,
        image_count=result.image_count,
        status="finished",
        message=translate(
            "dataset.preview_frames",
            frames=result.image_count,
            shapes=result.shape_count,
        ),
        split=result.split,
    )
    db.add(dataset)
    await db.flush()
    run.dataset_id = dataset.id
    return result.export_dir, result.classes, result.image_count, result.shape_count


async def _spawn(config_path: Path) -> int:
    return await asyncio.to_thread(_start_child, config_path, asyncio.get_running_loop())


def _start_child(config_path, loop):
    flags = 0
    if os.name == "nt":
        flags = subprocess.CREATE_NEW_PROCESS_GROUP  # 允许单独发 Ctrl-Break / taskkill /T
    process = subprocess.Popen(  # noqa: S603 参数列表固定，无 shell
        [sys.executable, "-m", "app.services.trainer_worker", "--config", str(config_path)],
        cwd=str(BACKEND_DIR),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=flags,
    )

    def observe_exit():
        process.wait()
        if not loop.is_closed():
            loop.call_soon_threadsafe(wakeup.set)

    threading.Thread(target=observe_exit, daemon=True).start()
    return process.pid


async def create_run(
    db: AsyncSession,
    *,
    project: Project,
    user: User,
    params: TrainParams,
    last_params: dict | None = None,
) -> TrainingRun:
    """建一次训练。

    ``last_params``：接口层算好的「本次参数快照」，写完在**同一个事务**里落到
    ``system_settings['training.last_params']``——训练没建成（下面任何一步抛
    TrainingError）就不会写；写了就会跟着这次 commit 一起生效。
    """
    # 强制 CUDA：本项目不做 CPU 兜底（见 app/services/gpu.py）。
    # 放在最前面，是因为建 run → 导出数据集都是重活，没卡时不该白做一遍。
    from app.services.gpu import GpuUnavailable, require_cuda

    try:
        await asyncio.to_thread(require_cuda)
    except GpuUnavailable as exc:
        raise TrainingError(exc.key, **exc.params) from exc

    # 单机单卡：全局同时只允许一条活跃训练（不按项目区分，否则两个项目会抢同一张
    # GPU 的显存）。数据库层另有部分唯一索引 uq_training_runs_single_active 兜底
    # 并发创建的竞态，见下面的 IntegrityError 分支。
    active = await db.scalar(
        select(TrainingRun)
        .where(TrainingRun.status.in_(("queued", "running")))
        .order_by(TrainingRun.id.desc())
    )
    if active is not None:
        raise TrainingError("training.active_exists", id=active.id)

    if params.epochs < 1 or params.epochs > 1000:
        raise TrainingError("training.epochs_range")
    if params.imgsz < 64 or params.imgsz > 2048 or params.imgsz % 32 != 0:
        raise TrainingError("training.imgsz_rule")

    # 放在建 run 之前：基座权重没下载 / 名字拼错，不该先白导出一遍数据集
    weights = await asyncio.to_thread(_resolve_weights, params.base_model)
    from app.services.weights import run_id_in_training_root

    origin = await asyncio.to_thread(run_id_in_training_root, weights)
    if origin is not None:
        if not await lock(db, f"run:{origin}", shared=True) or not await db.get(
            TrainingRun, origin
        ):
            raise TrainingError("training.base_unknown", name=params.base_model)
    task = _task_of(weights)
    # 只有这三类任务有对应的数据集标签格式（见 services/yolo.py::SCHEMES）。
    # pose 需要骨架标签、classify 需要图级类别目录，两者都还没做，
    # 与其导出一份语义错的标签，不如在入口就拒绝（创建页已按同样口径置灰）。
    if task not in SUPPORTED_TASKS:
        raise TrainingError("training.task_unsupported", task=task)

    run = TrainingRun(
        name=params.name.strip() or f"{project.name}-train",
        base_model=params.base_model,
        model_type="yolo",
        config={
            "epochs": params.epochs,
            "imgsz": params.imgsz,
            "batch": params.batch,
            # 不走 params.device：平台只允许 GPU，这里落库也固定成 0 便于审计
            "device": "0",
            "task": task,
            "base_model": params.base_model,
            "val_split": params.val_split,
            "include_empty": params.include_empty,
        },
        status="queued",
        progress=0,
        owner_id=user.id,
        # 项目名快照：项目被删（project_id → NULL）之后，训练卡与详情仍要显示它
        project_name=project.name,
    )
    # project_id 列在 initial schema 里已有，走 ORM 属性
    run.project_id = project.id  # type: ignore[attr-defined]
    db.add(run)
    try:
        await db.flush()
    except IntegrityError as exc:
        detail = str(getattr(exc, "orig", exc))
        # 竞态：检查活跃训练 + 建 run 之间，另一个请求先提交了一条活跃训练。
        # 部分唯一索引在 INSERT 时拦下，回滚后查出胜出的那条返回给前端。
        if "uq_training_runs_single_active" in detail:
            await db.rollback()
            active = await db.scalar(
                select(TrainingRun)
                .where(TrainingRun.status.in_(("queued", "running")))
                .order_by(TrainingRun.id.desc())
            )
            raise TrainingError("training.active_exists", id=active.id if active else 0) from exc
        # 竞态：检查项目可见 + 建 run 之间，另一个请求把项目删了。
        # 删项目那边对 projects 行加了 FOR UPDATE，插入会等它提交，然后在这里撞外键。
        # 只有 project_id 的外键违例才翻译成业务错误，别把唯一约束之类也吞成「项目没了」。
        if "fk_training_runs_project_id" in detail:
            await db.rollback()
            raise TrainingError("training.project_gone") from exc
        raise

    export_dir, classes, image_count, shape_count = await _prepare_dataset(
        db, project, run, task, params.val_split
    )
    if image_count == 0:
        raise TrainingError("training.no_frames")
    if not classes:
        raise TrainingError("training.no_labels")
    if shape_count == 0:
        raise TrainingError("training.no_annotations")

    directory = run_dir(run.id)
    await asyncio.to_thread(directory.mkdir, parents=True, exist_ok=True)
    run.output_dir = str(directory / "train")
    config = {
        "token": uuid.uuid4().hex,
        "data": str(export_dir / "data.yaml"),
        # 绝对路径：旧版这里是裸文件名，YOLO() 找不到会下载到进程 cwd（仓库根）
        "base_model": str(weights),
        "task": task,
        "epochs": params.epochs,
        "imgsz": params.imgsz,
        "batch": params.batch,
        # 强制 GPU（见 app/services/gpu.py）：历史 run 的 config.json 里可能是 "" 或
        # "cpu"，子进程那边也会再兜一次，这里写死避免新 run 再产生 CPU 记录。
        "device": "0",
        "run_dir": str(directory),
        "seed": 0,
        # Windows 上每轮都要重建 dataloader 进程，小数据集用 0（主进程加载）反而快；
        # 数据量大时才值得开多 worker 预取。
        "workers": 0 if image_count < 500 else 4,
        # 高级参数只带非 None 的键（接口层已白名单校验），子进程原样透传给 model.train
        "train_args": {k: v for k, v in (params.train_args or {}).items() if v is not None},
        # 子进程写 state.json 的 message 用哪种语言（它没有请求上下文，只能由父进程告诉它）
        "locale": get_locale(),
    }
    config_path = directory / "config.json"
    await asyncio.to_thread(
        config_path.write_text, json.dumps(config, ensure_ascii=False), encoding="utf-8"
    )
    await asyncio.to_thread(
        _write_state,
        directory / "state.json",
        {
            "status": "queued",
            "token": config["token"],
            "epoch": 0,
            "epochs": params.epochs,
            "progress": 0.0,
            "metrics": {},
            "message": translate("training.queued"),
            "weights": "",
            "updated_at": datetime.now(UTC).isoformat(),
        },
    )

    run.status = "running"
    run.started_at = datetime.now(UTC)
    run.message = translate("training.starting")
    import inspect

    spawned = _spawn(config_path)
    pid = await spawned if inspect.isawaitable(spawned) else spawned
    run.config = {
        **run.config,
        "token": config["token"],
        "pid_created": await asyncio.to_thread(_birth, pid),
    }
    run.config = {**run.config, "pid": pid, "classes": classes, "frames": image_count}
    db.add(run)
    if last_params is not None:
        # 最后一次成功创建时的参数，供创建页预填（键定义见 api/v1/trainings.py）。
        # 放在 commit 之前的最后一步：前面任何失败都不会留下这条记录。
        await system_settings.update(db, {TRAINING_LAST_PARAMS_KEY: last_params}, user.id)
    await db.commit()
    wakeup.set()
    await db.refresh(run)
    return run


def read_state(run: TrainingRun) -> dict:
    path = run_dir(run.id) / "state.json"
    if not path.is_file():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {}


def _birth(pid):
    import psutil

    try:
        return psutil.Process(pid).create_time()
    except psutil.Error:
        return None


def _identity(config):
    """Return alive, gone, or unknown. Never signal a PID of ambiguous origin."""
    import psutil

    pid = config.get("pid")
    if not pid:
        return "unknown"
    try:
        proc = psutil.Process(int(pid))
        if proc.status() == psutil.STATUS_ZOMBIE:
            return "gone"
        birth = config.get("pid_created")
        if birth is not None and proc.create_time() != birth:
            return "gone"
        if birth is None or "app.services.trainer_worker" not in proc.cmdline():
            return "unknown"
        return "alive"
    except psutil.NoSuchProcess:
        return "gone"
    except (psutil.Error, ValueError, TypeError):
        return "unknown"


def _signal(config):
    import psutil

    if _identity(config) == "gone":
        return
    if _identity(config) != "alive":
        raise TrainingError("training.in_progress")
    try:
        proc = psutil.Process(int(config["pid"]))
        if proc.create_time() == config["pid_created"]:
            proc.terminate()
    except psutil.NoSuchProcess:
        pass


async def _locked(db, run):
    return await db.scalar(
        select(TrainingRun)
        .where(TrainingRun.id == run.id, TrainingRun.status.in_(("running", "queued")))
        .with_for_update()
        .execution_options(populate_existing=True)
    )


async def _finish(db, run, reason=None, *, reported_at=None):
    run.ended_at = datetime.now(UTC)
    run.termination_reason = reason
    # A restart can delay terminal reconciliation. Do not count unrelated GPU
    # work after the worker published its final state.
    cutoff = run.ended_at
    if reported_at:
        try:
            reported = datetime.fromisoformat(reported_at)
            if run.started_at and run.started_at <= reported <= cutoff:
                cutoff = reported
        except (TypeError, ValueError):
            pass
    run.resource_peaks = monitor.for_run(run, cutoff)
    await db.commit()
    wakeup.set()
    # A retained dataset_id is also a durable retry marker.
    try:
        await reclaim.cleanup_run_export(db, run, wait_seconds=10 if reason == "cancelled" else 3)
    except Exception:
        logger.exception("Training export cleanup deferred for %s", run.id)
    from app.services.retention import schedule

    schedule(run.project_id)


async def sync_run(db: AsyncSession, run: TrainingRun) -> TrainingRun:
    if run.status not in ("running", "queued"):
        return run
    if not await _locked(db, run):
        await db.refresh(run)
        return run
    state = await asyncio.to_thread(read_state, run)
    config = run.config or {}
    if not isinstance(state.get("metrics", {}), dict) or not isinstance(
        state.get("progress", 0), (float, int)
    ):
        state = {}
    if config.get("token") and state.get("token") != config["token"]:
        state = {}
    status = state.get("status")
    if status not in ("finished", "failed"):
        started = run.started_at or run.created_at
        stale = _state_stale(state) if state else (datetime.now(UTC) - started).total_seconds() > 20
        if stale or config.get("stop_requested"):
            identity = await asyncio.to_thread(_identity, config)
            if identity == "gone":
                cancelled = config.get("stop_requested")
                run.status = "failed"
                run.message = CANCELLED_MESSAGE if cancelled else translate("training.process_gone")
                await _finish(db, run, "cancelled" if cancelled else "process_gone")
                return run
            if not state or identity == "unknown":
                logger.warning(
                    "Training %s stale heartbeat, process %s, holding slot", run.id, identity
                )
        if not state:
            if monitor.checkpoint(run):
                await db.commit()
            return run
    if config.get("stop_requested"):
        if await asyncio.to_thread(_identity, config) != "gone":
            return run
        run.status = "failed"
        run.message = CANCELLED_MESSAGE
        await _finish(db, run, "cancelled")
        return run
    run.progress = float(state.get("progress") or 0)
    run.metrics = {
        **(state.get("metrics") or {}),
        "epoch": state.get("epoch"),
        "epochs": state.get("epochs"),
    }
    run.message = str(state.get("message") or "")
    if status in ("finished", "failed"):
        # Do not release the global slot before the trainer has closed its outputs.
        if config.get("pid") and await asyncio.to_thread(_identity, config) != "gone":
            return run
        run.status = status
        if status == "finished":
            run.progress = 1.0
            weights = state.get("weights") or ""
            if weights and await asyncio.to_thread(Path(weights).is_file):
                run.weights_ref = weights
        await _finish(
            db, run, None if status == "finished" else "error", reported_at=state.get("updated_at")
        )
    elif monitor.checkpoint(run) or db.is_modified(run):
        await db.commit()
    return run


async def cancel_run(db: AsyncSession, run: TrainingRun) -> TrainingRun:
    if not await _locked(db, run):
        await db.refresh(run)
        return run
    config = run.config or {}
    if config.get("pid"):
        if config.get("stop_requested"):
            return run
        if await asyncio.to_thread(_identity, config) == "gone":
            return await sync_run(db, run)
        await asyncio.to_thread(_signal, config)
        run.config = {**config, "stop_requested": True}
        await db.commit()
        wakeup.set()
        return await sync_run(db, run)
    run.status = "failed"
    run.message = CANCELLED_MESSAGE
    await _finish(db, run, "cancelled")
    return run


# 每个 run 一把导出锁：连点「导出 onnx」不该同时起两个 ultralytics 导出
_EXPORT_LOCKS: dict[int, threading.Lock] = {}
_EXPORT_GUARD = threading.Lock()


def _export_lock(run_id: int) -> threading.Lock:
    with _EXPORT_GUARD:
        return _EXPORT_LOCKS.setdefault(run_id, threading.Lock())


def onnx_path(run: TrainingRun) -> Path:
    return run_dir(run.id) / "train" / "weights" / "best.onnx"


def best_weights(run: TrainingRun) -> Path | None:
    """训练产出的 best.pt：优先用已登记到库里的路径，没有就看运行目录。

    看运行目录是给「刚跑完、还没 synchronize 完」与「旧 run 的 weights_ref 为空」
    留的后路；两者都没有就是真的没有产物。
    """
    if run.weights_ref and Path(run.weights_ref).is_file():
        return Path(run.weights_ref)
    candidate = run_dir(run.id) / "train" / "weights" / "best.pt"
    return candidate if candidate.is_file() else None


def export_onnx(run: TrainingRun) -> Path:
    """把 best.pt 导出成 best.onnx（同目录），返回路径。阻塞，调用方放线程池。"""
    target = onnx_path(run)
    if target.is_file() and target.stat().st_size > 0:
        return target

    weights = best_weights(run)
    if weights is None:
        raise TrainingError("training.no_weights")

    with _export_lock(run.id):
        if target.is_file() and target.stat().st_size > 0:
            return target
        try:
            from ultralytics import YOLO
        except ImportError as exc:
            raise TrainingError("training.deps_missing") from exc
        try:
            # device="cpu"：导出只是跑一遍前向做 ONNX tracing，不需要占 GPU，
            # 也不该和正在跑的其它训练抢显存。
            exported = YOLO(str(weights)).export(
                format="onnx",
                imgsz=int((run.config or {}).get("imgsz") or 640),
                device="cpu",
                verbose=False,
            )
        except Exception as exc:  # noqa: BLE001 导出失败统一转业务错误
            raise TrainingError("training.onnx_failed", error=str(exc)) from exc
        produced = Path(str(exported))
        if produced.resolve() != target.resolve() and produced.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            produced.replace(target)
        if not target.is_file():
            raise TrainingError("training.onnx_failed", error=str(exported))
        return target


# results.csv 里的列名 → 前端曲线用的短名。分割模型只有 (B) 与 (M) 两套指标，
# 检测模型只有 (B)，所以每个指标都给一组候选列，取第一个存在的。
_METRIC_COLUMNS: dict[str, tuple[str, ...]] = {
    "mAP50": ("metrics/mAP50(B)", "metrics/mAP50(M)"),
    "mAP50-95": ("metrics/mAP50-95(B)", "metrics/mAP50-95(M)"),
    "precision": ("metrics/precision(B)", "metrics/precision(M)"),
    "recall": ("metrics/recall(B)", "metrics/recall(M)"),
    "box_loss": ("train/box_loss",),
    "cls_loss": ("train/cls_loss",),
    "dfl_loss": ("train/dfl_loss",),
    "seg_loss": ("train/seg_loss",),
}


def _to_float(value: str | None) -> float | None:
    if value is None:
        return None
    text = value.strip()
    if not text or text.lower() in ("nan", "none"):
        return None
    try:
        return round(float(text), 6)
    except ValueError:
        return None


def read_metrics(run: TrainingRun) -> dict:
    """逐 epoch 的曲线数据，来自 ultralytics 写在运行目录的 results.csv。

    state.json 只保留最新一轮，画不出趋势，所以必须读 csv。文件不存在（刚开始
    训练 / 训练直接失败）时退回 state.json 的单点，前端至少能画一个点。
    """
    path = run_dir(run.id) / "train" / "results.csv"
    epochs: list[int] = []
    series: dict[str, list[float | None]] = {key: [] for key in _METRIC_COLUMNS}
    source = "state"

    if path.is_file():
        try:
            # 表头历史上带过前导空格（「    epoch,   train/box_loss」），统一 strip
            with path.open("r", encoding="utf-8", newline="") as handle:
                reader = csv.reader(handle)
                header = [cell.strip() for cell in next(reader, [])]
                indexes = {name: header.index(name) for name in header}
                for row in reader:
                    if not row:
                        continue
                    epoch_index = indexes.get("epoch")
                    epoch = _to_float(row[epoch_index]) if epoch_index is not None else None
                    if epoch is None:
                        continue
                    epochs.append(int(epoch))
                    for key, candidates in _METRIC_COLUMNS.items():
                        column = next((c for c in candidates if c in indexes), None)
                        series[key].append(_to_float(row[indexes[column]]) if column else None)
            source = "csv"
        except (OSError, ValueError, StopIteration):
            epochs, series = [], {key: [] for key in _METRIC_COLUMNS}

    if not epochs:
        state = read_state(run)
        metrics = state.get("metrics") or {}
        epoch = state.get("epoch")
        if epoch is not None:
            epochs = [int(epoch)]
            for key in _METRIC_COLUMNS:
                series[key] = [metrics.get(key)]
        source = "state"

    return {
        "epochs": epochs,
        "series": series,
        "source": source,
        "epochs_total": int(
            (run.config or {}).get("epochs") or (run.metrics or {}).get("epochs") or 0
        ),
    }


@lru_cache(maxsize=32)
def _metrics_version(run_id, mtime, size, total):
    return read_metrics(SimpleNamespace(id=run_id, config={"epochs": total}, metrics={}))


def cached_metrics(run):
    try:
        st = (run_dir(run.id) / "train" / "results.csv").stat()
    except OSError:
        return read_metrics(run)
    return _metrics_version(run.id, st.st_mtime_ns, st.st_size, (run.config or {}).get("epochs"))


async def watch_loop() -> None:
    import time
    from datetime import timedelta

    from app.db.base import async_session_factory

    while True:
        delay = 5
        wakeup.clear()
        try:
            start = time.monotonic()
            async with async_session_factory() as session:
                if await lock(session, "watch"):
                    run = await session.scalar(
                        select(TrainingRun).where(TrainingRun.status.in_(("queued", "running")))
                    )
                    if run:
                        await sync_run(session, run)
                    else:
                        delay = 60
                    task_state.mark(
                        "training_watch",
                        next_run=datetime.now(UTC) + timedelta(seconds=delay),
                        duration_ms=round((time.monotonic() - start) * 1000),
                    )
        except Exception as exc:
            logger.exception("Training watchdog")
            task_state.mark("training_watch", ok=False, detail=str(exc))
        try:
            await asyncio.wait_for(wakeup.wait(), timeout=delay)
        except TimeoutError:
            pass


def _state_stale(state: dict, seconds: int = 20) -> bool:
    """state.json 里的 updated_at 是否已经超过 seconds 秒没更新。"""
    stamp = state.get("updated_at")
    if not stamp:
        return True
    try:
        updated = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except (ValueError, AttributeError, TypeError):
        return True
    if updated.tzinfo is None:
        updated = updated.replace(tzinfo=UTC)
    return (datetime.now(UTC) - updated).total_seconds() > seconds


def _pid_alive(pid: int) -> bool:
    """判断进程是否还活着。

    Windows 的 tasklist 输出是本机 ANSI 编码（中文系统为 GBK），而 venv 里开了
    PYTHONUTF8 后 subprocess 按 UTF-8 解码会直接抛 UnicodeDecodeError，
    stdout 变成 None——于是活着的训练进程被判成「已退出」。
    这里优先用 psutil（走系统调用，不碰文本解码），退回时才按字节比较。
    """
    try:
        import psutil  # ultralytics 的依赖，训练环境一定有

        # Linux 的僵尸进程仍有 PID，但已经退出，不再读写训练导出目录。
        try:
            return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
        except psutil.NoSuchProcess:
            return False
        except psutil.AccessDenied:
            return True
    except ImportError:
        pass
    if os.name == "nt":
        result = subprocess.run(  # noqa: S603, S607
            ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
            capture_output=True,
            check=False,
        )
        return str(pid).encode() in (result.stdout or b"")
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False
