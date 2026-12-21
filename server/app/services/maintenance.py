"""Durable, mutually exclusive maintenance. All paths are server-derived."""

import asyncio
import logging
import re
import time
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select, text

from app.core.config import settings
from app.db.base import async_session_factory
from app.models import Dataset, Request, TrainingRun
from app.services import reclaim, retention, task_state
from app.services.workers import image_locks, lock, maintenance, offload

logger = logging.getLogger(__name__)
BATCH = 500
HALF_HOUR = timedelta(minutes=30)


def zone():
    try:
        return ZoneInfo(settings.business_timezone)
    except ZoneInfoNotFoundError:
        if settings.business_timezone == "Asia/Shanghai":
            return timezone(timedelta(hours=8))
        raise


def following(name, now):
    local = now.astimezone(zone())
    if name == "image_cleanup":
        return now + HALF_HOUR
    hours = {"export_cache_cleanup": (0, 12), "storage_reclaim": (2,), "image_scan": (3,)}[name]
    for d in range(8):
        day = local + timedelta(days=d)
        if name == "image_scan" and day.weekday() != 6:
            continue
        for hour in hours:
            candidate = day.replace(hour=hour, minute=0, second=0, microsecond=0)
            if candidate > local:
                return candidate.astimezone(UTC)
    raise ValueError(name)


def batches(cursor):
    # At most one SHA shard plus the current SQL batch. Stable resume by relative path.
    root = Path(settings.data_root)
    images = root / "images"
    if not images.is_dir() or images.is_symlink():
        return
    batch = []
    for shard in sorted(images.iterdir()):
        if not re.fullmatch("[0-9a-f]{2}", shard.name) or shard.is_symlink() or not shard.is_dir():
            continue
        if cursor and shard.name < cursor.split("/")[1]:
            continue
        for path in sorted(shard.iterdir()):
            rel = path.relative_to(root).as_posix()
            if cursor and rel <= cursor:
                continue
            match = reclaim.IMAGE_NAME_RE.fullmatch(path.name)
            if match and not path.is_symlink() and path.is_file():
                batch.append((rel, match["sha"]))
            if len(batch) == BATCH:
                yield batch
                batch = []
    if batch:
        yield batch


async def scan(db, cursor):
    count = 0
    iterator = batches(cursor)
    while True:
        if await db.scalar(
            select(TrainingRun.id).where(TrainingRun.status.in_(reclaim.ACTIVE_STATUSES)).limit(1)
        ):
            return count, True
        batch = await offload(maintenance, next, iterator, None)
        if not batch:
            return count, False
        refs = await reclaim._collect_referenced(db, [sha for _, sha in batch])
        missing = [{"path": p, "sha": sha} for p, sha in batch if sha not in refs]
        if missing:
            await db.execute(
                text("""INSERT INTO cleanup_work(path,kind,sha,due)
                VALUES (:path,'image',:sha,now()+interval '1 hour') ON CONFLICT DO NOTHING"""),
                missing,
            )
        await db.execute(
            text("UPDATE cleanup_schedule SET cursor_key=:p WHERE name='image_scan'"),
            {"p": batch[-1][0]},
        )
        await db.commit()
        count += len(batch)
        await asyncio.sleep(0)


def verified_image(row, apply):
    path = Path(settings.data_root) / row.path
    root = Path(settings.data_root) / "images"
    match = reclaim.IMAGE_NAME_RE.fullmatch(path.name)
    if (
        not match
        or match["sha"] != row.sha
        or path.parent != root / row.sha[:2]
        or root.is_symlink()
        or path.parent.is_symlink()
        or not reclaim.resolve_inside(path, root)
    ):
        raise ValueError("unsafe image path")
    try:
        st = path.lstat()
    except FileNotFoundError:
        return 0
    if time.time() - st.st_mtime < settings.storage_gc_grace_seconds:
        return None
    if not apply:
        return st.st_size if st.st_nlink == 1 else 0
    current = path.lstat()
    if (st.st_ino, st.st_dev, st.st_mtime_ns) != (
        current.st_ino,
        current.st_dev,
        current.st_mtime_ns,
    ):
        return None
    freed = reclaim.remove_file(path, root)
    if freed is None:
        raise OSError("unlink failed")
    return freed


async def reap_images(db):
    # Writers hold this lock in shared mode before landing bytes until asset commit.
    if not await lock(db, "image-writers"):
        return 0, 0, "图片写入中，稍后重试"
    rows = (
        await db.execute(
            text("""SELECT path,sha FROM cleanup_work WHERE kind='image'
             AND due<=now() ORDER BY due LIMIT 500 FOR UPDATE SKIP LOCKED""")
        )
    ).all()
    if not rows:
        return 0, 0, ""
    await image_locks(db, [r.sha for r in rows], shared=False)
    refs = await reclaim._collect_referenced(db, [r.sha for r in rows])
    count = freed = 0
    for row in rows:
        error = None
        try:
            if row.sha not in refs:
                size = await offload(
                    maintenance, verified_image, row, settings.storage_cleanup_apply
                )
                if size is None:
                    error = "grace"
                else:
                    count += 1
                    freed += size
                    if not settings.storage_cleanup_apply:
                        error = "preview"
        except (OSError, ValueError) as exc:
            logger.warning("Image cleanup %s: %s", row.path, exc)
            error = str(exc)
        if error:
            await db.execute(
                text(
                    "UPDATE cleanup_work SET retries=retries+1,error=:e,due=now()+interval '30 minutes' WHERE path=:p"
                ),
                {"e": error, "p": row.path},
            )
        else:
            await db.execute(text("DELETE FROM cleanup_work WHERE path=:p"), {"p": row.path})
    await db.commit()
    return count, freed if settings.storage_cleanup_apply else 0, ""


def zip_paths():
    root = Path(settings.datasets_root)
    return [
        p
        for p in root.glob("*.zip")
        if not p.is_symlink()
        and p.is_file()
        and p.stat().st_mtime + settings.export_cache_ttl < time.time()
    ]


async def archives(db):
    count = freed = 0
    preview = False
    root = Path(settings.datasets_root)
    for path in await offload(maintenance, zip_paths):
        if not await lock(db, f"zip:{path.name}"):
            continue
        if await db.scalar(
            select(Request.id)
            .where(
                Request.output_path == str(path),
                Request.ended_at > datetime.now(UTC) - timedelta(seconds=settings.export_cache_ttl),
            )
            .limit(1)
        ):
            await db.rollback()
            continue
        if await db.scalar(
            select(TrainingRun.id)
            .join(Dataset, Dataset.id == TrainingRun.dataset_id)
            .where(Dataset.archive_path == str(path))
            .limit(1)
        ):
            await db.rollback()
            continue

        def expire(p=path):
            st = p.lstat()
            if p.is_symlink() or st.st_mtime + settings.export_cache_ttl >= time.time():
                return None
            return reclaim.remove_file(p, root)

        size = await offload(maintenance, expire)
        if size is not None:
            count += 1
            freed += size
        await db.commit()
    ids = list(
        await db.scalars(
            select(Dataset.id).where(
                Dataset.purpose == "download",
                Dataset.expires_at <= datetime.now(UTC),
                Dataset.request_id.is_not(None),
            )
        )
    )
    for dsid in ids:
        ds = await db.get(Dataset, dsid, with_for_update=True)
        if not ds or not ds.archive_path or not ds.export_dir:
            continue
        path = Path(ds.export_dir)
        archive = Path(ds.archive_path)
        if (
            archive.parent != root
            or path.parent != root
            or not reclaim.EXPORT_DIR_RE.fullmatch(path.name)
            or not await lock(db, f"zip:{archive.name}")
            or await offload(maintenance, archive.exists)
            or await db.scalar(
                select(TrainingRun.id).where(TrainingRun.dataset_id == ds.id).limit(1)
            )
            or await db.scalar(
                select(Dataset.id)
                .where(Dataset.export_dir == ds.export_dir, Dataset.id != ds.id)
                .limit(1)
            )
        ):
            await db.rollback()
            continue
        if settings.storage_cleanup_apply:
            result = await offload(maintenance, reclaim.remove_dir, path, root)
            if result is not None:
                freed += result[1]
                await db.delete(ds)
        else:
            preview = True
            logger.info("Preview expired export %s", path)
        await db.commit()
    return count, freed, "过期导出目录仅预览" if preview else ""


async def daily(db):
    stats = reclaim.CleanupStats()
    count = 0
    if settings.training_retention_enabled:
        project_id = 0
        while True:
            projects = list(await db.scalars(retention.over_limit_projects(after=project_id)))
            await db.commit()
            if not projects:
                break
            project_id = projects[-1]
            for project in projects:
                count += await retention.prune_project(project, stats=stats)
    ids = list(
        await db.scalars(
            select(TrainingRun.id).where(
                TrainingRun.dataset_id.is_not(None), TrainingRun.status.in_(("finished", "failed"))
            )
        )
    )
    for rid in ids:
        run = await db.get(TrainingRun, rid)
        if run and run.status in ("finished", "failed"):
            await reclaim.cleanup_run_export(db, run, wait_seconds=0, stats=stats)
    freed = stats.freed_bytes
    retries = list(
        await db.scalars(text("SELECT run_id FROM cleanup_work WHERE kind='run' AND due<=now()"))
    )
    for rid in retries:
        freed += await retention.retry_directory(db, rid)
    # Orphans without an owning DB record. Never guess the purpose of a legacy dataset.
    for root, regex in (
        (Path(settings.datasets_root), reclaim.EXPORT_DIR_RE),
        (Path(settings.training_root), reclaim.RUN_DIR_RE),
    ):

        def candidates(folder=root, pattern=regex):
            ttl = timedelta(hours=settings.storage_orphan_ttl_hours)
            return (
                [
                    p
                    for p in folder.iterdir()
                    if pattern.fullmatch(p.name)
                    and not p.is_symlink()
                    and p.is_dir()
                    and reclaim._older_than(p, ttl)
                ]
                if folder.is_dir()
                else []
            )

        for path in await offload(maintenance, candidates):
            if regex == reclaim.RUN_DIR_RE:
                rid = int(regex.fullmatch(path.name)["id"])
                if (
                    await db.get(TrainingRun, rid)
                    or not await lock(db, f"run:{rid}")
                    or await retention.referenced(db, rid)
                ):
                    continue
                if await offload(maintenance, orphan_process, path):
                    logger.warning("Skipping unverified process in %s", path)
                    continue
            elif await db.scalar(
                select(Dataset.id).where(Dataset.export_dir == str(path)).limit(1)
            ):
                continue
            elif not await lock(db, "export-writers"):
                continue
            if settings.storage_cleanup_apply:
                result = await offload(maintenance, reclaim.remove_dir, path, root)
                if result:
                    freed += result[1]
            else:
                logger.info("Preview orphan %s", path)
            count += 1
            await db.commit()
    return count, freed, "" if settings.storage_cleanup_apply else "孤立目录仅预览"


def orphan_process(path):
    import json

    state = path / "state.json"
    if not state.exists():
        return False
    try:
        data = json.loads(state.read_text(encoding="utf-8"))
        return bool(data.get("pid") and reclaim._process_alive(int(data["pid"])))
    except (OSError, ValueError, AttributeError, TypeError):
        return True


async def scheduled(name):
    await asyncio.to_thread(zone)
    now = datetime.now(UTC)
    # A dedicated transaction holds the scheduling lock across small work commits.
    async with async_session_factory() as owner:
        if not await lock(owner, "schedule:" + name):
            return 30
        first = following(name, now)
        await owner.execute(
            text(
                "INSERT INTO cleanup_schedule(name,next_run) VALUES (:n,:t) ON CONFLICT DO NOTHING"
            ),
            {"n": name, "t": first},
        )
        row = (
            await owner.execute(text("SELECT * FROM cleanup_schedule WHERE name=:n"), {"n": name})
        ).one()
        if row.next_run > now:
            await owner.commit()
            task_state.TASKS.setdefault(name, {})["next_run_at"] = row.next_run.isoformat()
            return (row.next_run - now).total_seconds()
        start = time.monotonic()
        deferred = False
        detail = ""
        freed = 0
        async with async_session_factory() as db:
            if name == "image_scan":
                count, deferred = await scan(db, row.cursor_key)
                if deferred:
                    detail = "训练中，延后全图库扫描"
            else:
                count, freed, detail = await {
                    "storage_reclaim": daily,
                    "image_cleanup": reap_images,
                    "export_cache_cleanup": archives,
                }[name](db)
        now = datetime.now(UTC)
        overdue = bool(
            deferred and row.deferred_since and now - row.deferred_since > timedelta(days=1)
        )
        if overdue:
            detail += "，已延迟超过 24 小时"
        due = now + HALF_HOUR if deferred else following(name, now)
        await owner.execute(
            text("""UPDATE cleanup_schedule SET next_run=:due,
          cursor_key=CASE WHEN :pause THEN cursor_key ELSE NULL END,
          deferred_since=CASE WHEN :pause THEN coalesce(deferred_since,now()) ELSE NULL END
          WHERE name=:n"""),
            {"due": due, "pause": deferred, "n": name},
        )
        await owner.commit()
        preview = not settings.storage_cleanup_apply and name == "image_cleanup"
        task_state.mark(
            name,
            next_run=due,
            ok=not overdue,
            detail=("预览 " if preview else "") + detail,
            freed_bytes=None if preview or name == "image_scan" else freed,
            interval_seconds=int(HALF_HOUR.total_seconds()) if deferred else None,
            duration_ms=round((time.monotonic() - start) * 1000),
        )
        return (due - now).total_seconds()


async def loop(name):
    while True:
        start = time.monotonic()
        try:
            delay = await scheduled(name)
        except Exception as exc:
            logger.exception("Scheduled task %s", name)
            delay = 60
            task_state.mark(
                name, ok=False, detail=str(exc), interval_seconds=delay,
                duration_ms=round((time.monotonic() - start) * 1000),
                next_run=datetime.now(UTC) + timedelta(seconds=delay),
            )
        await asyncio.sleep(max(1, delay))


async def run():
    async with asyncio.TaskGroup() as group:
        for name in ("storage_reclaim", "image_scan", "image_cleanup", "export_cache_cleanup"):
            group.create_task(loop(name))
