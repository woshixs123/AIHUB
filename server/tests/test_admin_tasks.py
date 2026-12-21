"""后台任务心跳接口（``GET /api/admin/tasks``）的契约测试。

为什么单独有这个端点：概览页要每 5 秒刷新「上次运行」，但 ``/admin/overview``
每次都查 8 张表的 count + 磁盘 + GPU，拿来轮询会把轻量刷新变成持续负载。
所以拆出一个只回 ``task_state.snapshot()`` 的端点。

这里断言三件事：
1. 必须超管才能访问（未带凭据 401，不依赖数据库 —— 取不到 token 时直接拒绝）；
2. 三个常驻/定时循环即使一次都没跑过也要列出来（否则重启后页面"少一项"）；
3. 返回值是快照副本：``/overview`` 与 ``/tasks`` 共用的辅助函数会补
   ``setdefault`` 和 ``schedule``，不能因此污染 ``task_state.TASKS``。
"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.v1 import admin
from app.services import task_state


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(admin.router, prefix="/api")
    return TestClient(app)


def test_tasks_endpoint_requires_auth():
    """没带 token / cookie 时直接 401，不落到"返回空任务列表"这种伪成功。"""
    response = _client().get("/api/admin/tasks")
    assert response.status_code == 401


def test_background_tasks_lists_all_three_loops():
    tasks = admin._background_tasks()
    for name in admin._TASK_NAMES:
        assert name in tasks, f"{name} 即使没跑过也要出现在列表里"
    # 导出缓存清理是 cron 语义，必须带 schedule 文案，前端靠它区分"没在跑"和"定时跑"
    assert tasks["export_cache_cleanup"]["schedule"]


def test_background_tasks_does_not_pollute_snapshot():
    """返回的是副本：补字段不能写回进程内的 TASKS。"""
    task_state.TASKS.clear()
    admin._background_tasks()
    assert task_state.TASKS == {}, f"快照被污染: {task_state.TASKS}"


def test_background_tasks_reflect_only_latest_heartbeat():
    task_state.TASKS.clear()
    task_state.mark("training_watch", duration_ms=32, interval_seconds=5)
    task_state.mark("training_watch", duration_ms=2, interval_seconds=60)
    tasks = admin._background_tasks()
    assert tasks["training_watch"]["last_run_at"]
    assert tasks["training_watch"]["duration_ms"] == 2
    assert tasks["training_watch"]["interval_seconds"] == 60
    assert tasks["request_cleanup"]["interval_seconds"] == 600
    assert tasks["image_cleanup"]["interval_seconds"] == 1800
    assert tasks["upload_cleanup"]["interval_seconds"] == 3600
    assert "02:00" in tasks["storage_reclaim"]["schedule"]
    assert "03:00" in tasks["image_scan"]["schedule"]
    assert all("runs" not in state and "count" not in state for state in tasks.values())
    task_state.TASKS.clear()


def test_failed_cleanup_does_not_reuse_previous_results():
    task_state.TASKS.clear()
    task_state.mark("image_cleanup", freed_bytes=128, duration_ms=7)
    assert admin._background_tasks()["image_cleanup"]["freed_bytes"] == 128
    task_state.mark("image_cleanup", ok=False, detail="boom", interval_seconds=60)
    item = admin._background_tasks()["image_cleanup"]
    assert item["detail"] == "boom" and not item["ok"]
    assert item["interval_seconds"] == 60
    assert "duration_ms" not in item and "freed_bytes" not in item
    task_state.TASKS.clear()
