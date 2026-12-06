"""请求清理：等价于 RQ / Redis 对过期 job 的自动删除。

CVAT 的请求就是 RQ job，到期后 Redis 直接删 key，请求接口再也 fetch 不到它；
导出产物文件另有 ``cvat/apps/dataset_manager/cron.py::ExportCacheDirectoryCleaner``
按「文件 mtime + export cache ttl」定期删除。本项目没有 Redis / RQ，因此：

- ``requests`` 行按同一个 ``expiry_date`` 规则删除（等价 job 消失）；
- 删除该行时顺带删掉它登记在 ``output_path`` 上的产物文件（等价缓存清理）。

结构照 ``_BaseCronCleaner``：``cron_cleanup()`` 返回删除条数，
``_is_outdated()`` / ``_remove_if_outdated()`` 各管一段判断。
"""

from __future__ import annotations

import asyncio
import logging
import os
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select

from app.core import request_ttl
from app.core.config import settings
from app.models import Request

logger = logging.getLogger(__name__)

# RQ 的 TTL 由 Redis 秒级生效；这里按分钟轮询，观感一致。
CLEANUP_INTERVAL = 60

# 允许清理的产物目录（等价 ExportCacheManager.ROOT 的边界，防误删）
_OUTPUT_ROOTS = ("datasets_root", "training_root", "models_root")


def _is_inside_output_roots(path: Path) -> bool:
    resolved = path.resolve()
    for name in _OUTPUT_ROOTS:
        root = Path(getattr(settings, name)).resolve()
        if resolved.is_relative_to(root):
            return True
    return False


def _remove_output(output_path: str) -> None:
    """删除请求登记的产物文件；不存在或不在产物目录内就跳过。"""
    if not output_path:
        return

    path = Path(output_path)
    try:
        if not path.is_file():
            return
        if not _is_inside_output_roots(path):
            logger.warning("跳过产物清理（不在产物目录内）：%s", path)
            return
        os.remove(path)
        logger.debug("已删除请求产物：%s", path)
    except FileNotFoundError:
        return


class RequestCleaner:
    """照 ``cvat/apps/dataset_manager/cron.py::_BaseCronCleaner`` 的结构。"""

    def _is_outdated(self, item: Request, now: datetime) -> bool:
        return request_ttl.is_expired(item.action, item.status, item.ended_at, now)

    def _remove_if_outdated(self, item: Request, now: datetime) -> bool:
        """过期则删行并返回 True；否则返回 False。"""
        if not self._is_outdated(item, now):
            return False

        _remove_output(item.output_path)
        return True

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
                except FileNotFoundError:
                    # 文件已被另一个进程删掉，行还是要删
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
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("清理过期请求失败")
