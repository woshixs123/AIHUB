"""FIFO dispatcher. Called under the watchdog advisory lock across API workers."""

import asyncio
import json
import logging
import os
import shutil
import threading
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

import psutil
from sqlalchemy import select, text

from app.core.config import settings
from app.core.i18n import LocalizedError, translate
from app.db.base import async_session_factory as session
from app.models import Dataset, Project
from app.models import TrainingRun as Run
from app.services import gpu, training, training_slot, yolo
from app.services.workers import lock

logger = logging.getLogger(__name__)


async def claim(db):
    if not await lock(db, "claim"):
        return None
    if await db.scalar(select(Run.id).where(Run.status == "running")):
        return None
    # Do not use SKIP LOCKED. A locked head must never be overtaken.
    head = await db.scalar(
        select(Run.id).where(Run.status == "queued").order_by(Run.created_at, Run.id).limit(1)
    )
    if head is None:
        return None
    run = await db.scalar(
        select(Run).where(Run.id == head, Run.status == "queued").with_for_update()
    )
    if not run:
        return None
    run.status = "running"
    run.phase = "preparing"
    run.message = ""
    run.started_at = datetime.now(UTC)
    run.config = {**run.config, "token": uuid.uuid4().hex, "queue_version": 1}
    await db.commit()
    return run


async def current(db, claim):
    return await db.scalar(
        select(Run)
        .where(
            Run.id == claim.id,
            Run.status == "running",
            Run.config["token"].astext == claim.config["token"],
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )


async def fail(db, run, reason, message):
    run.status = "failed"
    if run.cancel_requested_at:
        reason, message = "cancelled", training.CANCELLED_MESSAGE
    run.message = message
    await training._finish(db, run, reason)


async def check_cancel(run, stop):
    try:
        while True:
            await asyncio.sleep(0.5)
            async with session() as db:
                if not await db.scalar(
                    select(Run.id).where(
                        Run.id == run.id,
                        Run.phase == "preparing",
                        Run.status == "running",
                        Run.config["token"].astext == run.config["token"],
                    )
                ):
                    stop.set()
                    return
    except Exception:
        stop.set()
        logger.exception("Unable to check cancellation for %s", run.id)


async def publish_copy_warning(run):
    async with session() as db:
        row = await current(db, run)
        if row and row.phase == "preparing":
            row.config = {**row.config, "copy_warning": True}
            row.message = translate("training.copy_notice")
            await db.commit()


async def export(run, directory):
    loop = asyncio.get_running_loop()

    def warn():
        asyncio.run_coroutine_threadsafe(publish_copy_warning(run), loop)

    stop = threading.Event()
    poll = asyncio.create_task(check_cancel(run, stop))
    try:
        async with session() as db:
            await db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
            if not run.project_id or not await db.get(Project, run.project_id):
                raise training.TrainingError("training.project_gone")
            c = run.config
            return await yolo.export_dataset(
                db,
                source_type="project",
                source_id=run.project_id,
                scheme=c["task"],
                val_ratio=c["val_split"],
                include_empty=c.get("include_empty", True),
                save_images=False,
                build_archive=False,
                training_dir=directory,
                on_copy=warn,
                stop=stop,
            )
    finally:
        poll.cancel()
        await asyncio.gather(poll, return_exceptions=True)


def write_inputs(run, result, weights):
    directory = training.run_dir(run.id)
    directory.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(result.export_dir / "manifest.json", directory / "manifest.json")
    path = directory / "config.json"
    training._write_state(
        path,
        {
            **run.config,
            "run_id": run.id,
            "base_model": str(weights),
            "run_dir": str(directory),
            "device": "0",
            "data": str(result.export_dir if run.config.get("task") == "classify" else result.export_dir / "data.yaml"),
            "seed": run.config.get("train_args", {}).get("seed", 0),
            "workers": 0 if result.image_count < 500 else 4,
        },
    )
    return path


def release_idle_cuda():
    """Best effort, once per launch in the dispatching API process."""
    try:
        import torch

        cuda = torch.cuda
        if not cuda.is_initialized():
            return
        started = time.monotonic()
        allocated, reserved = cuda.memory_allocated(), cuda.memory_reserved()
        cuda.empty_cache()
        logger.info(
            "Pre-training CUDA bytes allocated %d -> %d, reserved %d -> %d (%.1f ms)",
            allocated,
            cuda.memory_allocated(),
            reserved,
            cuda.memory_reserved(),
            (time.monotonic() - started) * 1000,
        )
    except Exception:
        logger.warning("Could not release idle CUDA memory before training", exc_info=True)


async def prepare(run):
    weights = await asyncio.to_thread(training._resolve_weights, run.base_model)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    directory = Path(settings.datasets_root) / f"yolo_project_{run.project_id}_{stamp}"
    # Persist the temporary owner before writing any files, even for interrupted exports.
    async with session() as db:
        row = await current(db, run)
        if not row:
            return
        if row.cancel_requested_at:
            return await fail(db, row, "cancelled", "")
        dataset = Dataset(
            name=directory.name,
            source_type="project",
            source_id=run.project_id,
            purpose="training",
            export_dir=str(directory),
            status="running",
        )
        db.add(dataset)
        await db.flush()
        row.dataset_id = dataset.id
        await db.commit()

    result = await export(run, directory)
    if not result.image_count:
        raise training.TrainingError("training.no_frames")
    if not result.classes:
        raise training.TrainingError("training.no_labels")
    if not result.shape_count:
        raise training.TrainingError("training.no_annotations")
    path = await asyncio.to_thread(write_inputs, run, result, weights)
    async with session() as db:
        row = await current(db, run)
        if not row:
            return
        if row.cancel_requested_at:
            return await fail(db, row, "cancelled", "")
        data = await db.get(Dataset, row.dataset_id)
        data.classes = result.classes
        data.image_count = result.image_count
        data.split = result.split
        data.status = "finished"
        row.output_dir = str(path.parent / "train")
        row.config = {
            **row.config,
            "frames": result.image_count,
            "storage": getattr(result, "storage_stats", {}),
            "copy_warning": bool(getattr(result, "storage_stats", {}).get("copied_images")) or row.config.get("copy_warning", False),
            "classes": result.classes,
            "launch_at": datetime.now(UTC).isoformat(),
        }
        row.phase = "starting"
        await db.commit()

    # A new process must also lock the slot and validate the token against PostgreSQL.
    await asyncio.to_thread(release_idle_cuda)
    pid = await training._spawn(path)
    born = await asyncio.to_thread(training._birth, pid)
    async with session() as db:
        row = await current(db, run)
        if row and not row.config.get("pid"):
            # Windows virtualenv launchers can fork the real interpreter.
            row.config = {**row.config, "launcher_pid": pid, "launcher_created": born}
            await db.commit()
    training.wakeup.set()


def recover_identity(run):
    cfg = run.config
    try:
        identity = json.loads((training.run_dir(run.id) / "identity.json").read_text("utf8"))
        if (
            identity["token"] == cfg["token"]
            and isinstance(identity["pid"], int)
            and identity["pid"] > 0
        ):
            return {**cfg, "pid": identity["pid"], "pid_created": identity["pid_created"]}
    except (FileNotFoundError, KeyError, ValueError, TypeError):
        pass
    return cfg


def drained(config):
    if os.name != "nt" and config.get("pid"):
        try:
            os.killpg(config["pid"], 0)
        except ProcessLookupError:
            pass
        else:
            # A container init may delay reaping zombies. Only live members
            # of this dedicated process group can still access training data.
            for proc in psutil.process_iter(["pid", "status"]):
                try:
                    if (
                        os.getpgid(proc.pid) == config["pid"]
                        and proc.status() != psutil.STATUS_ZOMBIE
                    ):
                        return False
                except (ProcessLookupError, psutil.NoSuchProcess):
                    continue
    return training_slot.available(Path(settings.training_root))


def terminate(config, force):
    if training._identity(config) != "alive":
        return
    proc = psutil.Process(config["pid"])
    if proc.create_time() != config["pid_created"]:
        return
    for child in reversed(proc.children(recursive=True)):
        try:
            child.kill() if force else child.terminate()
        except psutil.NoSuchProcess:
            pass
    proc.kill() if force else proc.terminate()


async def reconcile(db, run, state):
    """Return True if the usual state-file synchronization must be deferred."""
    config = run.config
    if not config.get("pid_created"):
        run.config = config = await asyncio.to_thread(recover_identity, run)
    if not config.get("pid"):
        if config.get("launcher_pid"):
            launcher = {
                **config,
                "pid": config["launcher_pid"],
                "pid_created": config.get("launcher_created"),
            }
            status = await asyncio.to_thread(training._identity, launcher)
            if status == "unknown":
                raise RuntimeError(f"Training {run.id}: cannot verify launcher identity")
            if status == "alive":
                return True
            if await asyncio.to_thread(drained, launcher):
                await fail(db, run, "start_failed", translate("training.process_gone"))
                return True
        launched = config.get("launch_at")
        if launched and (datetime.now(UTC) - datetime.fromisoformat(launched)).total_seconds() < 30:
            return True
        if not await asyncio.to_thread(drained, config):
            raise RuntimeError(f"Training {run.id}: unknown process holds the slot")
        await fail(db, run, "start_failed", translate("training.process_gone"))
        return True
    identity = await asyncio.to_thread(training._identity, config)
    if identity == "unknown":
        raise RuntimeError(f"Training {run.id}: cannot verify process identity")
    terminal = state.get("status") in ("finished", "failed")
    if identity == "alive":
        if run.cancel_requested_at:
            force = (datetime.now(UTC) - run.cancel_requested_at).total_seconds() > 15
            await asyncio.to_thread(terminate, config, force)
            return True
        if terminal:
            if run.phase != "finalizing":
                run.phase = "finalizing"
                await db.commit()
            return True
        return False
    if not await asyncio.to_thread(drained, config):
        raise RuntimeError(f"Training {run.id}: waiting for child processes")
    if run.cancel_requested_at or not terminal:
        await fail(db, run, "process_gone", translate("training.process_gone"))
        return True
    return False


async def tick():
    from app.services.yolo_runtime import runtime

    async with session() as db:
        active = await db.scalar(select(Run).where(Run.status == "running"))
        if active:
            runtime.block(True)
            if active.phase == "preparing":
                # No other preparer can hold the watchdog lock. Fail the interrupted
                # attempt and keep the rest of the queue, without launching twice.
                row = await current(db, active)
                if row:
                    await fail(db, row, "interrupted", translate("training.process_gone"))
            else:
                await training.sync_run(db, active)
            return 5
        async with runtime.admission:
            await runtime.refresh(db)
            if not runtime.blocked:
                return 60
            queued = await db.scalar(
                select(Run).where(Run.status == "queued").order_by(Run.created_at, Run.id).limit(1)
            )
            if not queued:
                return 5
            if runtime.current or runtime.active:
                queued.message = translate("inference.waiting")
                await db.commit()
                return 5
            generation = runtime.generation
    queued_id = queued.id
    try:
        await runtime.clear("training")
    except Exception:
        async with session.begin() as db:
            row = await db.get(Run, queued_id, with_for_update=True)
            if row and row.status == "queued":
                row.message = translate("inference.handoff")
        raise
    await asyncio.to_thread(gpu.require_cuda)
    if not await asyncio.to_thread(training_slot.available, Path(settings.training_root)):
        raise RuntimeError("Waiting for previous training process to release the slot")
    async with session() as db:
        await db.connection()
        async with runtime.admission:
            if (
                generation != runtime.generation
                or not runtime.blocked
                or runtime.active
                or runtime.current
            ):
                return 5
            run = await claim(db)
    if run:
        try:
            await prepare(run)
        except Exception as exc:
            logger.exception("Training %s preparation interrupted", run.id)
            async with session() as db:
                row = await current(db, run)
                if (
                    row
                    and row.phase in ("preparing", "stopping")
                    and not row.config.get("launch_at")
                ):
                    msg = (
                        translate(exc.key, **exc.params)
                        if isinstance(exc, LocalizedError)
                        else translate("training.failed", error=type(exc).__name__)
                    )
                    await fail(db, row, "prepare_failed", msg)
                else:
                    # Spawn may have succeeded even if the following commit failed.
                    raise
    return 5
