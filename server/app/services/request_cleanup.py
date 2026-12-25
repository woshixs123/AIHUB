"""请求清理：等价于 RQ / Redis 对过期 job 的自动删除。

CVAT 的请求就是 RQ job，到期后 Redis 直接删 key，请求接口再也 fetch 不到它。
这里只做这一件事——**不碰产物文件**：导出缓存由
``app/services/cache_cleanup.py`` 按 ``ExportCacheDirectoryCleaner`` 的规则
（mtime + export cache ttl，每天 0 点/12 点）单独清理，与上游职责划分一致。

"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete

from app.core import request_ttl
from app.models import Request
from app.services import sam, task_state

logger = logging.getLogger(__name__)

# RQ 的 TTL 由 Redis 秒级生效；这里按分钟轮询，观感一致。
CLEANUP_INTERVAL = 600


class RequestCleaner:
    async def cron_cleanup(self) -> int:
        """只删除终态且已经到期的请求，返回数据库实际删除的行数。"""
        from sqlalchemy import select

        from app.db.base import async_session_factory
        from app.services.workers import lock

        total = 0
        async with async_session_factory() as session:
            while await lock(session, "requests"):
                batch = (
                    select(Request.id)
                    .where(request_ttl.expired_condition(datetime.now(UTC)))
                    .order_by(Request.ended_at)
                    .limit(1000)
                    .with_for_update(skip_locked=True)
                )
                result = await session.execute(
                    delete(Request)
                    .where(Request.id.in_(batch))
                    .execution_options(synchronize_session=False)
                )
                await session.commit()
                total += result.rowcount
                if result.rowcount < 1000:
                    break
                await asyncio.sleep(0)
        return total


async def watch_loop() -> None:
    """后台循环：定期淘汰过期请求（等价 Redis 对 RQ job 的 TTL 淘汰）。"""
    cleaner = RequestCleaner()
    while True:
        try:
            await asyncio.sleep(CLEANUP_INTERVAL)
            # 每个 API 进程都要释放本地特征，不能受数据库清理锁影响。
            try:
                expired = await asyncio.to_thread(sam.expire_frames)
                if expired:
                    logger.info("Expired %d SAM frames", expired)
            except Exception:
                logger.exception("SAM cache cleanup failed")
            try:
                from app.services.yolo_runtime import runtime
                await runtime.clear("idle")
            except Exception:
                logger.exception("YOLO cache cleanup failed")
            started = time.monotonic()
            removed = await cleaner.cron_cleanup()
            if removed:
                logger.info("已清理 %d 条过期请求", removed)
            task_state.mark(
                "request_cleanup",
                duration_ms=round((time.monotonic() - started) * 1000),
                next_run=datetime.now(UTC) + timedelta(seconds=CLEANUP_INTERVAL),
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("清理过期请求失败")
            task_state.mark(
                "request_cleanup", ok=False, detail=str(exc),
                duration_ms=round((time.monotonic() - started) * 1000),
                next_run=datetime.now(UTC) + timedelta(seconds=CLEANUP_INTERVAL),
            )
