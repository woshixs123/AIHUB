"""One removal path for explicit deletes and retention, with durable file retries."""

import asyncio
import logging
from pathlib import Path

from sqlalchemy import func, select, text

from app.core.config import settings
from app.db.base import async_session_factory
from app.models import TrainingRun
from app.services import reclaim, weights
from app.services.workers import lock, maintenance, offload

logger = logging.getLogger(__name__)
pending = set()
changed = asyncio.Event()


def schedule(project_id):
    if settings.training_retention_enabled and project_id is not None:
        pending.add(project_id)
        changed.set()


async def referenced(db, run_id):
    # Model imports live under models_root. Only live trainers may need a run's files.
    paths = (
        await db.execute(
            select(TrainingRun.base_model, TrainingRun.weights_ref).where(
                TrainingRun.id != run_id, TrainingRun.status.in_(("queued", "running"))
            )
        )
    ).all()
    return await offload(
        maintenance,
        lambda: any(
            weights.path_in_run_dir(p, run_id)
            for pair in paths
            for p in pair
            if p and ("/" in p or "\\" in p)
        ),
    )


async def retry_directory(db, run_id):
    path = Path(settings.training_root) / f"run_{run_id}"
    if not await lock(db, f"run:{run_id}"):
        return 0
    row = await db.scalar(
        text("SELECT path FROM cleanup_work WHERE kind='run' AND run_id=:id FOR UPDATE"),
        {"id": run_id},
    )
    if row != str(path) or await db.get(TrainingRun, run_id) or await referenced(db, run_id):
        logger.warning("Protected training directory %s", run_id)
        return 0
    result = await offload(maintenance, reclaim.remove_dir, path, Path(settings.training_root))
    if result is None:
        await db.execute(
            text(
                "UPDATE cleanup_work SET due=now()+interval '30 minutes',retries=retries+1,error='remove failed' WHERE path=:p"
            ),
            {"p": row},
        )
        logger.warning("Retry pending for %s", row)
    else:
        await db.execute(text("DELETE FROM cleanup_work WHERE path=:p"), {"p": row})
        logger.info("Removed run %d, %d files, %d bytes", run_id, *result)
    await db.commit()
    return result[1] if result else 0


def over_limit_projects(after=0, limit=128):
    return (
        select(TrainingRun.project_id)
        .where(
            TrainingRun.project_id > after,
            TrainingRun.status.in_(("finished", "failed")),
        )
        .group_by(TrainingRun.project_id)
        .having(func.count() > settings.training_retention_count)
        .order_by(TrainingRun.project_id)
        .limit(limit)
    )


def older(project_id):
    # A cancelled wait has no output. Discard those first within the same five slots.
    empty_cancel = TrainingRun.started_at.is_(None) & (TrainingRun.phase == "cancelled")
    return (
        select(TrainingRun.id)
        .where(TrainingRun.project_id == project_id, TrainingRun.status.in_(("finished", "failed")))
        .order_by(empty_cancel.asc(), TrainingRun.created_at.desc(), TrainingRun.id.desc())
        .offset(max(1, settings.training_retention_count))
    )


async def remove(db, run, *, automatic, stats: reclaim.CleanupStats | None = None):
    if automatic and not settings.training_retention_enabled:
        return "disabled"
    rid, project = run.id, run.project_id
    if not await lock(db, f"retention:{project}") or not await lock(db, f"run:{rid}"):
        return "busy"
    current = await db.scalar(
        select(TrainingRun)
        .where(TrainingRun.id == rid)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if not current or current.status not in ("finished", "failed"):
        return "active"
    if automatic and (
        not project
        or current.project_id != project
        or not await db.scalar(
            select(TrainingRun.id).where(TrainingRun.id == rid, TrainingRun.id.in_(older(project)))
        )
    ):
        return "retained"
    if await referenced(db, rid):
        return "referenced"
    if not await reclaim._await_child_exit(current, 0):
        return "process"
    path = Path(settings.training_root) / f"run_{rid}"
    if not await offload(maintenance, reclaim.resolve_inside, path, Path(settings.training_root)):
        return "unsafe"
    if current.dataset_id:
        shared = await db.scalar(
            select(TrainingRun.id)
            .where(TrainingRun.id != rid, TrainingRun.dataset_id == current.dataset_id)
            .limit(1)
        )
        if not shared:
            await reclaim.cleanup_run_export(db, current, wait_seconds=0, commit=False, stats=stats)
            if current.dataset_id:
                return "export"
    await db.execute(
        text(
            "INSERT INTO cleanup_work(path,kind,run_id) VALUES (:path,'run',:id) ON CONFLICT DO NOTHING"
        ),
        {"path": str(path), "id": rid},
    )
    await db.delete(current)
    await db.commit()
    logger.info("Removed training project=%s id=%s automatic=%s", project, rid, automatic)
    freed = await retry_directory(db, rid)
    if stats is not None:
        stats.freed_bytes += freed
    return None


async def prune_project(project_id, *, stats: reclaim.CleanupStats | None = None):
    if not settings.training_retention_enabled:
        return 0
    removed = 0
    while True:
        async with async_session_factory() as db:
            ids = list(await db.scalars(older(project_id).limit(128)))
        if not ids:
            return removed
        batch_removed = 0
        for rid in ids:
            async with async_session_factory() as db:
                run = await db.get(TrainingRun, rid)
                if not run:
                    batch_removed += 1
                    continue
                reason = await remove(db, run, automatic=True, stats=stats)
                if reason:
                    logger.info("Skipped project=%s run=%s reason=%s", project_id, rid, reason)
                else:
                    removed += 1
                    batch_removed += 1
        if batch_removed == 0:
            return removed


async def watch_loop():
    while True:
        await changed.wait()
        changed.clear()
        while pending:
            project = pending.pop()
            try:
                await prune_project(project)
            except Exception:
                logger.exception("Retention failed for project %s, retry at daily sweep", project)
