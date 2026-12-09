"""请求清理：等价于 RQ / Redis 对过期 job 的自动删除。

CVAT 的请求就是 RQ job，到期后 Redis 直接删 key，请求接口再也 fetch 不到它。
这里只做这一件事——**不碰产物文件**：导出缓存由
``app/services/cache_cleanup.py`` 按 ``ExportCacheDirectoryCleaner`` 的规则
（mtime + export cache ttl，每天 0 点/12 点）单独清理，与上游职责划分一致。

结构照 ``_BaseCronCleaner``：``cron_cleanup()`` 返回删除条数，
``_is_outdated()`` / ``_remove_if_outdated()`` 各管一段判断。
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime

from sqlalchemy import select

from app.core import request_ttl
from app.models import Request
from app.services import task_state

logger = logging.getLogger(__name__)

# RQ 的 TTL 由 Redis 秒级生效；这里按分钟轮询，观感一致。
CLEANUP_INTERVAL = 60


class RequestCleaner:
    """照 ``cvat/apps/dataset_manager/cron.py::_BaseCronCleaner`` 的结构。"""

    def _is_outdated(self, item: Request, now: datetime) -> bool:
        return request_ttl.is_expired(item.action, item.status, item.ended_at, now)

    def _remove_if_outdated(self, item: Request, now: datetime) -> bool:
        """过期则返回 True（由调用方删行）；否则返回 False。"""
        return self._is_outdated(item, now)

    async def cron_cleanup(self) -> int:
        """删除所有过期请求，返回删除条数。"""
        from app.db.base import async_session_factory

        removed = 0
        now = datetime.now(UTC)

        async with async_session_factory() as session:
            rows = list(await session.scalars(select(Request)))
            for item in rows:
                try:
                    if self._remove_if_outdated(item, now):
                        await session.delete(item)
                        removed += 1
                except Exception:
                    logger.exception("清理请求 #%s 失败", item.id)
            await session.commit()

        return removed


async def watch_loop() -> None:
    """后台循环：定期淘汰过期请求（等价 Redis 对 RQ job 的 TTL 淘汰）。"""
    cleaner = RequestCleaner()
    while True:
        try:
            await asyncio.sleep(CLEANUP_INTERVAL)
            removed = await cleaner.cron_cleanup()
            if removed:
                logger.info("已清理 %d 条过期请求", removed)
            # detail 不再拼中文：交给前端用 t('admin.request_cleanup_detail') 渲染，
            # 否则英文界面里会混进一句中文（见 stage 7）。异常路径仍传原文 detail。
            task_state.mark(
                "request_cleanup",
                detail_key="admin.request_cleanup_detail",
                detail_params={"count": removed},
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("清理过期请求失败")
            task_state.mark("request_cleanup", ok=False, detail=str(exc))
