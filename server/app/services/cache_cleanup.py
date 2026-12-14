"""缓存目录清理：移植自 ``cvat/apps/dataset_manager/cron.py``。

CVAT 里有两套彼此独立的生命周期，本项目照此拆开：

1. 请求本体（RQ job）由 Redis 按 ``result_ttl`` / ``failure_ttl`` 删除
   → ``app/services/request_cleanup.py``；
2. 导出产物文件由 cron 任务按「文件 mtime + export cache ttl」删除
   → 本文件，对应 ``ExportCacheDirectoryCleaner``。

也就是说，删 job **不会**删文件，两者到点时间相近但互不依赖。

对照的 CVAT 源码：

- ``cvat/apps/dataset_manager/cron.py``：``_BaseCronCleaner`` /
  ``ExportCacheDirectoryCleaner`` / ``cleanup()`` / ``cleanup_export_cache_directory()``
- ``cvat/settings/base.py`` 的 ``CRON_JOBS``：``"cron_export_cache_directory_cleanup"``，
  ``cron_string = "0 0,12 * * *"``（每天 0 点与 12 点各一次）
- ``cvat/apps/dataset_manager/views.py::get_export_cache_ttl``

与上游的映射关系（仅此三处适配，没有新增逻辑）：

- ``ExportCacheManager.ROOT``（``<DATA_ROOT>/export_cache``）→ ``settings.datasets_root``。
  本项目该目录同时是"数据集库"（``datasets.export_dir`` 指向其中的子目录），
  因此 ``owned_path_globs`` 只匹配可重新导出的 ``*.zip``，不碰目录；
- ``parse_filename()`` / ``CacheFileOrDirPathParseError``：上游按文件名里的实例类型
  取分档 ttl，本项目 zip 名为 ``<slug>_<UTC 时间戳>.zip`` 且只有单一 ttl，故不需要解析；
- ``get_export_cache_lock()``：上游为避免与写入/读取竞争而上文件锁。本项目清理只看
  mtime（新写的文件不可能过期），锁不参与判断，故省略。
"""

from __future__ import annotations

import asyncio
import glob
import logging
import os
import shutil
import time
from abc import ABCMeta, abstractmethod
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import ClassVar

from app.core import request_ttl
from app.core.config import settings

logger = logging.getLogger(__name__)

# ``cvat/settings/base.py::CRON_JOBS`` 中 cron_export_cache_directory_cleanup 的
# ``cron_string = "0 0,12 * * *"``：每天 0 点、12 点各跑一次（服务器本地时间）。
CRON_HOURS = (0, 12)


class BaseCleaner(metaclass=ABCMeta):
    @property
    @abstractmethod
    def owned_path_globs(self) -> Iterator[str]:
        """Absolute glob patterns matching every file/directory this cleaner may remove"""


class _BaseCronCleaner(BaseCleaner):
    """``cvat/apps/dataset_manager/cron.py::_BaseCronCleaner`` 的原样移植。

    默认按 atime 判断过期；子类可通过覆写 ``_is_outdated`` / ``_remove_if_outdated``
    改用别的判据（导出缓存用的是 mtime）。
    """

    task_description: ClassVar[str]

    # 对应 TmpDirManager.TMP_FILE_OR_DIR_RETENTION_DAYS（天）
    RETENTION: ClassVar[timedelta] = timedelta(days=7)

    def _is_outdated(self, path: Path) -> bool:
        return path.stat().st_atime + self.RETENTION.total_seconds() < time.time()

    def _remove_if_outdated(self, path: Path) -> bool:
        """Remove the file/directory if it is outdated. Returns whether it has been removed."""
        # we do not use locks here when handling objects from tmp directory
        # because undesired race conditions are not possible here:
        # 1. A temporary file/directory can be removed while checking access time.
        #    In that case an exception is expected and is handled by the cron process.
        # 2. A temporary file/directory can be removed by the cron job only when it is outdated.
        # 3. Each temporary file/directory has a unique name, so the race condition when one process is creating an object
        #    and another process is removing it - impossible.
        if not self._is_outdated(path):
            return False

        if path.is_dir():
            shutil.rmtree(path)
        else:
            os.remove(path)

        logger.debug("The %s was successfully removed", path)
        return True

    def cron_cleanup(self) -> int:
        """
        Remove every outdated object from the paths this cleaner is responsible for.
        Returns the number of removed objects.
        """
        removed = 0

        for pattern in self.owned_path_globs:
            for path in map(Path, glob.iglob(pattern)):
                try:
                    removed += int(self._remove_if_outdated(path))
                except FileNotFoundError:
                    # file or directory has been removed by another process
                    continue
                except Exception:
                    logger.exception("清理 %s 失败", path)

        return removed


class ExportCacheDirectoryCleaner(_BaseCronCleaner):
    """
    Cleans export cache files whose TTL has expired
    """

    task_description: ClassVar[str] = "export cache directory cleanup"

    @property
    def owned_path_globs(self) -> Iterator[str]:
        # 上游是 f"{ExportCacheManager.ROOT}/*"；本项目只清理可重新导出的 zip，
        # 同目录下的 <slug>/ 是数据集库实体（datasets.export_dir），不能删。
        yield f"{settings.datasets_root}/*.zip"

    def _remove_if_outdated(self, path: Path) -> bool:
        cache_ttl = request_ttl.get_export_cache_ttl()  # 上游：get_export_cache_ttl()

        if datetime.now().timestamp() <= path.stat().st_mtime + cache_ttl.total_seconds():
            logger.debug("Export cache file %r was recently accessed", path.name)
            return False

        os.remove(path)
        logger.debug("Export cache file %r was successfully removed", path.name)
        return True


def cleanup(cleaner_class: type[_BaseCronCleaner]) -> None:
    assert issubclass(cleaner_class, _BaseCronCleaner)
    started_at = datetime.now()

    cleaner = cleaner_class()
    removed = cleaner.cron_cleanup()

    finished_at = datetime.now()
    logger.info(
        "The %r process has been successfully completed after %d seconds. %d elements have been removed",
        cleaner.task_description,
        int((finished_at - started_at).total_seconds()),
        removed,
    )


def cleanup_export_cache_directory() -> None:
    cleanup(ExportCacheDirectoryCleaner)


def _seconds_until_next_run(now: datetime | None = None) -> float:
    """距离下一个 ``CRON_HOURS`` 整点的秒数（服务器本地时间，等价 crontab 语义）。"""
    now = now or datetime.now()
    for day_offset in (0, 1):
        for hour in CRON_HOURS:
            candidate = (now + timedelta(days=day_offset)).replace(
                hour=hour, minute=0, second=0, microsecond=0
            )
            if candidate > now:
                return (candidate - now).total_seconds()
    return 86400.0  # 不可达：至少命中明天的 0 点


async def schedule_loop() -> None:
    """按 ``"0 0,12 * * *"`` 定时触发导出缓存清理（CVAT 由 cron 进程调起）。"""
    from app.services import reclaim, task_state

    while True:
        try:
            delay = _seconds_until_next_run()
            await asyncio.sleep(delay)
            await asyncio.to_thread(cleanup_export_cache_directory)
            task_state.mark("export_cache_cleanup")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("导出缓存清理失败")
            task_state.mark("export_cache_cleanup", ok=False, detail=str(exc))

        # 磁盘回收（导出目录 / 孤儿 run / 孤儿图片，见 services/reclaim.py）与
        # zip 清理同一时刻跑，但状态分开记：zip 清理失败不该让回收被跳过，反之亦然。
        try:
            summary = await reclaim.run_reclaim(apply=True)
            task_state.mark("storage_reclaim", detail=summary.brief())
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("磁盘回收失败")
            task_state.mark("storage_reclaim", ok=False, detail=str(exc))
