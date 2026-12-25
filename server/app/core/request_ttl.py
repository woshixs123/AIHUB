"""请求生命周期（TTL / 到期时间），对照 CVAT v2.86.0。

CVAT 的请求本体就是 Redis 里的一个 RQ job：

- 入队时按请求类型给 job 设 ``result_ttl`` / ``failure_ttl``；
- 到期后 Redis 把整个 job 删掉，请求接口自然就查不到它了（不是置灰，是消失）；
- 序列化时用 ``ended_at + ttl`` 算出 ``expiry_date``，前端卡片据此显示
  "Expires on"（中文界面为"有效期至"）。

本项目没有 RQ / Redis，``requests`` 表就是 job 的存储，所以这里照抄同样的
常量与公式，由 ``app/services/request_cleanup.py`` 承担"Redis 到期删除"的角色
（只删行）。导出产物文件另由 ``app/services/cache_cleanup.py`` 按
``ExportCacheDirectoryCleaner`` 的规则（mtime + export cache ttl）清理，与上游分工一致。

对照的 CVAT 源码：

- ``cvat/apps/lambda_manager/views.py::LambdaQueue.RESULT_TTL / FAILED_TTL``
- ``cvat/apps/redis_handler/background.py::AbstractRequestManager.job_result_ttl / job_failed_ttl``
  及其子类 ``ExportRQMeta`` / ``ImportRQMeta`` / ``TaskCreator``
- ``cvat/settings/base.py::IMPORT_CACHE_SUCCESS_TTL / IMPORT_CACHE_FAILED_TTL``
- ``cvat/apps/engine/default_settings.py::default_export_cache_ttl``
- ``rq 1.16.0``（见 ``cvat/requirements/base.txt``）``rq/defaults.py``
- ``cvat/apps/redis_handler/serializers.py::RequestSerializer.get_expiry_date``
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, or_
from sqlalchemy.sql.elements import ColumnElement

from app.core.config import settings

# 与 cvat/apps/engine/models.py::RequestAction 同名
AUTOANNOTATE = "autoannotate"
CREATE = "create"
IMPORT = "import"
EXPORT = "export"
# AIHUB 自有请求类型，CVAT 无对应动作（请求表的 ck_requests_action 里有）
TRAIN = "train"

# 与 requests 表的 status 约束同名（cvat/apps/redis_handler/serializers.py::RequestStatus）
FINISHED = "finished"
FAILED = "failed"


class LambdaQueue:
    """``cvat/apps/lambda_manager/views.py::LambdaQueue`` 的 TTL 部分。

    CVAT 在 ``enqueue()`` 里写死：

        result_ttl=self.RESULT_TTL.total_seconds(),
        failure_ttl=self.FAILED_TTL.total_seconds(),
    """

    RESULT_TTL = timedelta(minutes=30)
    FAILED_TTL = timedelta(hours=3)


# ``cvat/settings/base.py``：导入缓存的存活期
IMPORT_CACHE_FAILED_TTL = timedelta(days=30)
IMPORT_CACHE_SUCCESS_TTL = timedelta(hours=1)

# ``rq/defaults.py``（rq 1.16.0）：job 未显式指定 TTL 时的默认值
DEFAULT_RESULT_TTL = 500
DEFAULT_FAILURE_TTL = 31536000  # 1 year in seconds


def get_export_cache_ttl() -> timedelta:
    """``cvat/apps/dataset_manager/views.py::get_export_cache_ttl``。

    CVAT 的 ``TTL_CONSTS`` 里 project / task / job 三档都指向
    ``DEFAULT_CACHE_TTL = timedelta(seconds=settings.EXPORT_CACHE_TTL)``，
    而 ``EXPORT_CACHE_TTL`` 默认 ``60 * 60 * 24``，可用环境变量覆盖。
    """
    return timedelta(seconds=settings.export_cache_ttl)


def get_job_ttl(action: str) -> tuple[int | None, int | None]:
    """返回 ``(result_ttl, failure_ttl)``，单位秒；``None`` 表示交给 RQ 默认值。

    对应 CVAT 各请求管理器在 ``enqueue_call()`` 时写入 job 的属性：

    - autoannotate → ``LambdaQueue`` 显式传入两档
    - import       → ``ImportRQMeta.job_result_ttl / job_failed_ttl``
    - export       → ``ExportRQMeta``：成功与失败都取导出缓存期
    - create       → TaskCreator 定义的是 job_failure_ttl，入队读取 job_failed_ttl，走默认值
    """
    if action == AUTOANNOTATE:
        return (
            int(LambdaQueue.RESULT_TTL.total_seconds()),
            int(LambdaQueue.FAILED_TTL.total_seconds()),
        )
    if action == IMPORT:
        return (
            int(IMPORT_CACHE_SUCCESS_TTL.total_seconds()),
            int(IMPORT_CACHE_FAILED_TTL.total_seconds()),
        )
    if action == EXPORT:
        ttl = int(get_export_cache_ttl().total_seconds())
        return ttl, ttl
    if action == CREATE:
        return None, None

    # TRAIN：CVAT 没有训练请求。训练产物与导出产物同性质（落盘、可下载），
    # 因此按 ExportRQMeta 的缓存期处理。
    ttl = int(get_export_cache_ttl().total_seconds())
    return ttl, ttl


def get_expiry_date(action: str, status: str, ended_at: datetime | None) -> datetime | None:
    """``RequestSerializer.get_expiry_date`` 的等价实现。

    CVAT 原文：

        delta = None
        if rq_job.is_finished:
            delta = rq_job.result_ttl or rq_defaults.DEFAULT_RESULT_TTL
        elif rq_job.is_failed:
            delta = rq_job.failure_ttl or rq_defaults.DEFAULT_FAILURE_TTL

        if rq_job.ended_at and delta:
            expiry_date = rq_job.ended_at + timedelta(seconds=delta)
            return expiry_date.replace(tzinfo=timezone.utc)

        return None
    """
    delta = None
    if status == FINISHED or (action == AUTOANNOTATE and status == "canceled"):
        result_ttl, _ = get_job_ttl(action)
        delta = result_ttl or DEFAULT_RESULT_TTL
    elif status == FAILED:
        _, failure_ttl = get_job_ttl(action)
        delta = failure_ttl or DEFAULT_FAILURE_TTL

    if ended_at and delta:
        if ended_at.tzinfo is None:
            # RQ 存的是 naive UTC，CVAT 在返回前才 replace(tzinfo=utc)
            ended_at = ended_at.replace(tzinfo=UTC)
        return ended_at + timedelta(seconds=delta)

    return None


def is_expired(
    action: str, status: str, ended_at: datetime | None, now: datetime | None = None
) -> bool:
    """请求是否已过 TTL。

    CVAT 里 job 到期后 Redis 直接删 key，``queue.fetch_job()`` 得到 None，
    列表里也就没有它了；这里用同一个 expiry_date 判断"已消失"。
    """
    expiry_date = get_expiry_date(action, status, ended_at)
    if expiry_date is None:
        return False
    return (now or datetime.now(UTC)) >= expiry_date


def expired_condition(now: datetime) -> ColumnElement[bool]:
    """列表、后台统计和删除使用同一到期边界，避免加载全表及逐行删除。"""
    from app.models import Request

    predicates = []
    for action in (AUTOANNOTATE, CREATE, IMPORT, EXPORT, TRAIN):
        for status in (FINISHED, FAILED, "canceled"):
            # 用同一份有效期算法反推截止时间，包含恰好到期的请求。
            expiry = get_expiry_date(action, status, now)
            if expiry is not None:
                predicates.append(and_(
                    Request.action == action,
                    Request.status == status,
                    Request.ended_at <= now - (expiry - now),
                ))
    return and_(Request.ended_at.is_not(None), or_(*predicates))
