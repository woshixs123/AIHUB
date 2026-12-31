"""训练闭环服务：准备数据集 → 起训练子进程 → 同步进度 → 回收训练产物。"""

from __future__ import annotations

import asyncio
import csv
import hashlib
import json
import logging
import os
import subprocess
import sys
import threading
import time
import weakref
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.i18n import LocalizedError, get_locale, translate
from app.models import Project, TrainingRun, User
from app.services import (
    base_models,
    mailer,
    model_paths,
    reclaim,
    system_settings,
    task_state,
    yolo,
)
from app.services.system_monitor import monitor
from app.services.training_metrics import COLUMNS as _METRIC_COLUMNS
from app.services.workers import exports, lock, offload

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


_BUILTIN_TTL = 5.0
_builtin_checks: dict[str, tuple[Path, Path, float]] = {}
_builtin_locks = {item.name: threading.Lock() for item in base_models.CATALOG if item.builtin}


def _submission_weights(name: str) -> tuple[Path, int | None]:
    """仅在提交时短暂复用内置文件的成功检查，执行训练时仍直接调用 _resolve_weights。"""
    from app.services.weights import run_id_in_training_root

    guard = _builtin_locks.get(name)
    if guard is None:
        path = _resolve_weights(name)
        return path, run_id_in_training_root(path)

    with guard:
        builtin = model_paths.builtin_weights(name).absolute()
        root = Path(settings.training_root)
        cached = _builtin_checks.get(name)
        if cached and cached[:2] == (builtin, root) and time.monotonic() < cached[2]:
            return builtin, None

        path = _resolve_weights(name)
        origin = run_id_in_training_root(path)
        # 同名用户权重、指向其他位置的链接和训练产物均不缓存。
        if path == builtin and origin is None:
            _builtin_checks[name] = (builtin, root, time.monotonic() + _BUILTIN_TTL)
        return path, origin


# 权重文件名后缀 → 训练任务类型。ultralytics 的任务名就是 detect/segment/pose/obb/classify。
_TASK_BY_SUFFIX = {
    "-seg": "segment",
    "-pose": "pose",
    "-obb": "obb",
    "-cls": "classify",
}

# 现在能真正训起来的任务（= 有对应数据集导出格式）。
SUPPORTED_TASKS = ("detect", "segment", "obb", "pose", "classify")


def _task_of(weights: Path) -> str:
    """Fallback for catalog-compatible names without stored metadata."""
    stem = weights.stem.lower()
    for suffix, task in _TASK_BY_SUFFIX.items():
        if stem.endswith(suffix):
            return task
    return "detect"


async def _spawn(config_path: Path) -> int:
    return await asyncio.to_thread(_start_child, config_path, asyncio.get_running_loop())


def _start_child(config_path, loop):
    token = json.loads(config_path.read_text(encoding="utf8"))["token"]
    flags = 0
    if os.name == "nt":
        flags = subprocess.CREATE_NEW_PROCESS_GROUP  # 允许单独发 Ctrl-Break / taskkill /T
    process = subprocess.Popen(  # noqa: S603 参数列表固定，无 shell
        [sys.executable, "-m", "app.services.trainer_worker", "--config", str(config_path), "--token", token],
        cwd=str(BACKEND_DIR),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=flags,
        start_new_session=os.name != "nt",
    )

    def observe_exit():
        process.wait()
        if not loop.is_closed():
            loop.call_soon_threadsafe(wakeup.set)

    threading.Thread(target=observe_exit, daemon=True).start()
    return process.pid


async def _existing_submission(db, project_id, owner_id, key, digest):
    active = (await db.execute(
        select(TrainingRun.id, TrainingRun.status, TrainingRun.phase).where(
            TrainingRun.project_id == project_id,
            TrainingRun.status.in_(("queued", "running")),
        ).limit(1)
    )).first()
    # Check the key after the active row so a concurrent replay gets the original ID.
    if key:
        previous = await db.scalar(select(TrainingRun).where(
            TrainingRun.owner_id == owner_id, TrainingRun.idempotency_key == key
        ))
        if previous:
            if previous.request_hash != digest:
                raise TrainingError("training.key_conflict")
            return previous
    if active:
        state = {
            "preparing": "training.project_preparing",
            "stopping": "training.project_stopping",
            "finalizing": "training.project_finalizing",
        }.get(active.phase, "training.project_running")
        if active.status == "queued":
            state = "training.queued"
        raise TrainingError("training.project_busy", id=active.id, state=translate(state))
    return None


async def create_run(
    db: AsyncSession,
    *,
    project: Project,
    user: User,
    params: TrainParams,
    last_params: dict | None = None,
    idempotency_key: str | None = None,
) -> TrainingRun:
    """建一次训练。

    ``last_params``：接口层算好的「本次参数快照」，写完在**同一个事务**里落到
    ``system_settings['training.last_params']``——训练没建成（下面任何一步抛
    TrainingError）就不会写；写了就会跟着这次 commit 一起生效。
    """
    digest = hashlib.sha256(json.dumps(
        {"project": project.id, **asdict(params)}, sort_keys=True, separators=(",", ":")
    ).encode()).hexdigest()
    if params.epochs < 1 or params.epochs > 1000:
        raise TrainingError("training.epochs_range")
    if params.imgsz < 64 or params.imgsz > 2048 or params.imgsz % 32 != 0:
        raise TrainingError("training.imgsz_rule")

    identity = (project.id, user.id, idempotency_key, digest)
    previous = await _existing_submission(db, *identity)
    if previous:
        return previous

    # 鉴权、项目可见性和幂等查询共用请求会话。结束只读事务，文件检查期间归还连接。
    # 会话配置了 expire_on_commit=False，后续仍可读取项目和用户快照。
    if db.in_transaction():
        await db.commit()
    weights, origin = await asyncio.to_thread(_submission_weights, params.base_model)
    if origin is not None:
        if not await lock(db, f"run:{origin}", shared=True) or not await db.get(
            TrainingRun, origin
        ):
            raise TrainingError("training.base_unknown", name=params.base_model)
    if weights.suffix.lower() != ".pt":
        raise TrainingError("training.base_unknown", name=params.base_model)
    catalog = base_models.BY_NAME.get(params.base_model)
    source = await db.get(TrainingRun, origin) if origin is not None else None
    task = (source.config or {}).get("task") if source else None
    task = task or (catalog.task if catalog else None)
    if not task:
        from app.models import Model
        registered = await db.scalar(select(Model).where(Model.weights_ref == str(weights)))
        task = ((registered.metrics or {}).get("task") if registered else None)
    if not task:
        from ultralytics import YOLO
        try:
            task = await asyncio.to_thread(lambda: YOLO(str(weights)).task)
        except Exception as exc:
            raise TrainingError("training.base_unknown", name=params.base_model) from exc
    if task not in SUPPORTED_TASKS:
        raise TrainingError("training.task_unsupported", task=task)

    # clock_timestamp is evaluated after the admission lock, unlike now() which
    # reflects the start of the request transaction. Commit order defines FIFO.
    admitted = select(func.clock_timestamp()).select_from(
        text("pg_advisory_xact_lock(hashtextextended('aihub:admit',0))")
    ).scalar_subquery()
    submission = insert(TrainingRun).values(
        project_id=project.id,
        created_at=admitted,
        idempotency_key=idempotency_key,
        request_hash=digest if idempotency_key else None,
        phase="waiting",
        name=params.name.strip() or f"{project.name}-train",
        base_model=params.base_model,
        model_type="yolo",
        config={
            "epochs": params.epochs,
            "train_args": {k: v for k,v in params.train_args.items() if v is not None},
            "locale": get_locale(),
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
    # Both project and request-key conflicts must leave the defaults CTE empty.
    inserted = submission.on_conflict_do_nothing().returning(TrainingRun).cte("submitted")
    stmt = select(TrainingRun).from_statement(select(inserted))
    if last_params is not None:
        # Only the INSERT winner writes defaults. A replay cannot undo another
        # administrator's newer parameter snapshot.
        persist = system_settings.training_defaults_insert(inserted, last_params, user.id)
        stmt = select(TrainingRun).from_statement(select(inserted).add_cte(persist.cte()))
    try:
        run = await db.scalar(stmt)
        if run is None:
            previous = await _existing_submission(db, *identity)
            if previous:
                return previous
            # The winning row may already have ended or been removed.
            raise TrainingError("training.queue_changed")
    except IntegrityError as exc:
        detail = str(getattr(exc, "orig", exc))
        # 竞态：检查项目可见 + 建 run 之间，另一个请求把项目删了。
        # 删项目那边对 projects 行加了 FOR UPDATE，插入会等它提交，然后在这里撞外键。
        # 只有 project_id 的外键违例才翻译成业务错误，别把唯一约束之类也吞成「项目没了」。
        if "fk_training_runs_project_id" in detail:
            await db.rollback()
            raise TrainingError("training.project_gone") from exc
        raise

    from app.services.yolo_runtime import runtime

    async with runtime.admission:
        await db.commit()
        runtime.block(True)
    wakeup.set()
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
        args = proc.cmdline()
        if config.get("queue_version") and config["token"] not in args:
            return "unknown"
        if birth is None or "app.services.trainer_worker" not in args:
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


_ONNX_TASKS: dict[int, asyncio.Task] = {}
_ONNX_GATES: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()
_ONNX_GATES_GUARD = threading.Lock()


def _onnx_export_gate() -> asyncio.Lock:
    """Bound exports per process without making waiting tasks hold DB connections."""
    loop = asyncio.get_running_loop()
    with _ONNX_GATES_GUARD:
        gate = _ONNX_GATES.get(loop)
        if gate is None:
            gate = asyncio.Lock()
            _ONNX_GATES[loop] = gate
        return gate


def _schedule_onnx_export(run_id: int) -> None:
    existing = _ONNX_TASKS.get(run_id)
    if existing and not existing.done():
        return
    task = asyncio.create_task(_auto_export_onnx(run_id))
    _ONNX_TASKS[run_id] = task

    def clear(completed: asyncio.Task, ident: int = run_id) -> None:
        if _ONNX_TASKS.get(ident) is completed:
            _ONNX_TASKS.pop(ident, None)

    task.add_done_callback(clear)


async def _auto_export_onnx(run_id: int) -> None:
    from app.db.base import async_session_factory
    from app.services.retention import schedule

    project_id = None
    settled = False
    try:
        async with async_session_factory() as db:
            run = await db.get(TrainingRun, run_id)
            if not run or run.status != "finished":
                return
            project_id = run.project_id
            if run.onnx_status in ("ready", "failed", "not_applicable"):
                settled = True
                return
            try:
                await export_onnx_async(db, run, allow_retry_failed=False)
                settled = True
            except TrainingError as exc:
                logger.warning("Automatic ONNX export failed for training %s: %s", run_id, exc)
                await db.refresh(run)
                settled = run.onnx_status in ("ready", "failed", "not_applicable")
    except Exception:
        logger.exception("Automatic ONNX export interrupted for training %s", run_id)
    finally:
        # Only settled attempts release the run to retention. An interrupted task
        # leaves its durable pending marker for the next worker to resume.
        if settled and project_id is not None:
            schedule(project_id)


async def resume_pending_onnx_exports() -> None:
    """Resume queued automatic exports after a server restart, in small batches."""
    from app.db.base import async_session_factory

    async with async_session_factory() as db:
        ids = list(await db.scalars(
            select(TrainingRun.id)
            .where(TrainingRun.status == "finished", TrainingRun.onnx_status == "pending")
            .order_by(TrainingRun.id)
            .limit(16)
        ))
    for run_id in ids:
        _schedule_onnx_export(run_id)


async def export_onnx_async(
    db: AsyncSession,
    run: TrainingRun,
    *,
    allow_retry_failed: bool = False,
    run_lease: AsyncSession | None = None,
) -> Path | None:
    """Serialize ONNX exports across workers and protect files from retention.

    Automatic completion uses the default one-attempt policy. Explicit downloads
    pass ``allow_retry_failed=True`` so a user can retry a failed automatic export.
    """
    run_id = run.id
    # Callers may have opened a read transaction to resolve visibility. Release it
    # before waiting on the local export gate so concurrent requests do not pin
    # the database pool while a CPU-bound export is running.
    await db.commit()
    async with _onnx_export_gate():
        # A single cross-process lock bounds Ultralytics CPU/RAM demand. Waiting
        # workers hold no DB connection because the process-local gate comes first.
        await lock(db, "onnx-export:global", wait=True)
        # A download keeps a separate shared lock through file streaming. Acquire
        # it only after the global gate so concurrent browsers do not pin DB
        # connections while waiting for an export slot.
        if run_lease is not None:
            await lock(run_lease, f"run:{run_id}", shared=True, wait=True)
        if not await lock(db, f"run:{run_id}", shared=True, wait=True):
            raise TrainingError("training.in_progress")
        current = await db.scalar(
            select(TrainingRun)
            .where(TrainingRun.id == run_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if current is None:
            raise TrainingError("training.not_found")
        if current.status != "finished":
            raise TrainingError("training.in_progress")
        if current.onnx_status == "failed" and not allow_retry_failed:
            await db.commit()
            return None
        path = onnx_path(current)
        if path.is_file() and path.stat().st_size > 0:
            current.onnx_status = "ready"
            await db.commit()
            return path
        try:
            path = await offload(exports, export_onnx, current)
            if not path.is_file() or path.stat().st_size == 0:
                raise TrainingError("training.onnx_failed", error="empty ONNX artifact")
        except TrainingError:
            await asyncio.to_thread(_discard_partial_onnx, path)
            current.onnx_status = "failed"
            await db.commit()
            raise
        except Exception as exc:
            await asyncio.to_thread(_discard_partial_onnx, path)
            current.onnx_status = "failed"
            await db.commit()
            raise TrainingError("training.onnx_failed", error=str(exc)) from exc
        current.onnx_status = "ready"
        await db.commit()
        return path


_MAIL_TASKS: set[asyncio.Task[None]] = set()


def _notify_assignee(run: TrainingRun) -> None:
    if run.assignee_id is None:
        return
    config, metrics = run.config or {}, run.metrics or {}
    run_id = run.id
    task = asyncio.create_task(mailer.send_training_finished(
        assignee_id=run.assignee_id,
        name=run.name,
        epoch=metrics.get("epoch"),
        epochs=metrics.get("epochs") or config.get("epochs"),
        seconds=int((run.ended_at - run.started_at).total_seconds()) if run.started_at else None,
        locale=config.get("locale") or "zh",
    ))
    _MAIL_TASKS.add(task)

    def done(completed: asyncio.Task[None]) -> None:
        _MAIL_TASKS.discard(completed)
        if not completed.cancelled() and (error := completed.exception()):
            logger.warning("Training %s notification failed (%s)", run_id, type(error).__name__)

    task.add_done_callback(done)


async def _finish(db, run, reason=None, *, reported_at=None):
    run.phase = "cancelled" if reason == "cancelled" else (
        "done" if run.status == "finished" else "error"
    )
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
    if run.started_at:
        run.resource_peaks = monitor.for_run(run, cutoff)
    succeeded = run.status == "finished"
    run.onnx_status = "pending" if succeeded else "not_applicable"
    await db.commit()
    wakeup.set()
    from app.services.yolo_runtime import runtime

    await db.connection()
    async with runtime.admission:
        await runtime.refresh(db)
    await db.commit()
    if succeeded:
        _notify_assignee(run)
    # A retained dataset_id is also a durable retry marker.
    try:
        await reclaim.cleanup_run_export(db, run, wait_seconds=10 if reason == "cancelled" else 3)
    except Exception:
        logger.exception("Training export cleanup deferred for %s", run.id)
    if succeeded:
        _schedule_onnx_export(run.id)
    else:
        from app.services.retention import schedule

        schedule(run.project_id)


async def sync_run(db: AsyncSession, run: TrainingRun) -> TrainingRun:
    if run.status != "running":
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
    if config.get("queue_version"):
        from app.services.training_queue import reconcile
        if await reconcile(db, run, state):
            return run
        config = run.config
    if config.get("queue_version") and not state:
        if monitor.checkpoint(run) or db.is_modified(run):
            await db.commit()
        return run
    if status not in ("finished", "failed") and not config.get("queue_version"):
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
    if config.get("stop_requested") and not config.get("queue_version"):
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
    if run.status == "queued":
        run.cancel_requested_at = datetime.now(UTC)
        run.status = "failed"
        run.message = CANCELLED_MESSAGE
        await _finish(db, run, "cancelled")
        return run
    if config.get("queue_version"):
        if run.cancel_requested_at or run.phase == "finalizing":
            return run
        run.cancel_requested_at = datetime.now(UTC)
        run.phase = "stopping"
        run.config = {**config, "stop_requested": True}
        await db.commit()
        wakeup.set()
        return run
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


def _discard_partial_onnx(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        logger.warning("Could not remove partial ONNX artifact %s", path, exc_info=True)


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
            from app.services.training_queue import tick
            async with async_session_factory() as session:
                if await lock(session, "watch"):
                    await resume_pending_onnx_exports()
                    delay = await tick()
                    task_state.mark(
                        "training_watch",
                        interval_seconds=delay,
                        next_run=datetime.now(UTC) + timedelta(seconds=delay),
                        duration_ms=round((time.monotonic() - start) * 1000),
                    )
        except Exception as exc:
            logger.exception("Training watchdog")
            task_state.mark(
                "training_watch", ok=False, detail=str(exc), interval_seconds=delay,
                duration_ms=round((time.monotonic() - start) * 1000),
                next_run=datetime.now(UTC) + timedelta(seconds=delay),
            )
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
