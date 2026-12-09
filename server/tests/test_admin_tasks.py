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


def test_background_tasks_reflects_heartbeat():
    task_state.TASKS.clear()
    task_state.mark("training_watch", detail="")
    tasks = admin._background_tasks()
    assert tasks["training_watch"]["runs"] == 1
    assert tasks["training_watch"]["last_run_at"]
    task_state.TASKS.clear()


def test_structured_detail_replaces_free_text():
    """阶段 7：请求清理的 detail 改由前端 t() 渲染，后端只给 key + 参数。

    旧的成文 detail（异常信息等）仍要能原样保留 —— 前端会直接显示它。
    """
    task_state.TASKS.clear()
    task_state.mark("request_cleanup", detail="清理 3 条")
    assert task_state.TASKS["request_cleanup"]["detail"] == "清理 3 条"

    task_state.mark(
        "request_cleanup",
        detail_key="admin.request_cleanup_detail",
        detail_params={"count": 3},
    )
    item = task_state.TASKS["request_cleanup"]
    assert item["detail_key"] == "admin.request_cleanup_detail"
    assert item["detail_params"] == {"count": 3}
    # 切换成结构化后不能同时留着上一轮的成文 detail（否则前端不知道该显示哪个）
    assert "detail" not in item

    task_state.mark("request_cleanup", ok=False, detail="boom")
    item = task_state.TASKS["request_cleanup"]
    assert item["detail"] == "boom"
    assert "detail_key" not in item and "detail_params" not in item
    task_state.TASKS.clear()
