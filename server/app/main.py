"""AIHUB 后端入口（FastAPI）。"""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.api.v1.router import api_router
from app.core.config import settings
from app.core.i18n import LocaleMiddleware
from app.db.base import async_session_factory
from app.services import base_models, builtin_models, cache_cleanup, request_cleanup, training

# 内置权重预热前的静默期（秒）：先让首页请求把列表/GPU 提示拉完，
# 别让 import ultralytics 抢在前面把事件循环饿死（详见 lifespan 里的注释）。
WARM_DELAY_SECONDS = 15


async def _warm_builtin_later() -> None:
    """延迟启动内置权重预热；取消时直接退出（进程在关）。"""
    try:
        await asyncio.sleep(WARM_DELAY_SECONDS)
    except asyncio.CancelledError:
        raise
    await asyncio.to_thread(base_models.warm_builtin)


@asynccontextmanager
async def lifespan(_: FastAPI):
    # 内置模型补种：库重建后 SAM2 卡片会消失（models.source='builtin' 一直没人写），
    # 这里每次启动幂等补齐，见 services/builtin_models.py。
    try:
        async with async_session_factory() as db:
            await builtin_models.ensure_builtin_models(db)
    except Exception as exc:  # noqa: BLE001 表还没建（未执行 aihub init）时不该拦住启动
        logging.getLogger(__name__).warning("内置模型补种跳过：%s", exc)

    # 训练进度守护：每 3 秒把子进程 state.json 同步到数据库，
    # 顺带发现「进程已死但状态还在 running」的任务并标记失败。
    training_task = asyncio.create_task(training.watch_loop())
    # 请求淘汰：等价 CVAT 里 Redis 按 TTL 删除 RQ job（见 services/request_cleanup）。
    cleanup_task = asyncio.create_task(request_cleanup.watch_loop())
    # 导出缓存清理：等价 CVAT 的 cron "0 0,12 * * *"（见 services/cache_cleanup）。
    cache_task = asyncio.create_task(cache_cleanup.schedule_loop())
    # 内置基座权重预热：YOLO11 全家属于「系统内置」，第一次启动时补到 data/models。
    # 丢进线程池是为了不卡启动（几十 MB），失败只记日志——离线环境照样能打开页面，
    # 只是下拉框里那些项显示成「未下载」。见 services/base_models.py::warm_builtin。
    #
    # 刻意晚 15 秒再开始：预热第一步是 `import ultralytics`（连带 import torch），
    # 冷启动在 Windows 上要几十秒且吃满 CPU，抢在首页请求前面会把事件循环饿死
    # （nginx 60s 超时 → 训练页报 504）。先让页面把列表和 GPU 提示拉完再干活。
    warm_task = asyncio.create_task(_warm_builtin_later())
    try:
        yield
    finally:
        for task in (training_task, cleanup_task, cache_task, warm_task):
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass


app = FastAPI(
    title=settings.app_name,
    openapi_url=f"{settings.api_prefix}/openapi.json",
    lifespan=lifespan,
)

# 请求语言（X-Locale → Accept-Language → zh），见 core/i18n.py。
# 必须在 include_router 之前加：Starlette 的中间件栈在第一次请求前构建，
# 这里写在模块级，顺序上天然满足，注释只是提醒后来者别把它挪到路由之后。
app.add_middleware(LocaleMiddleware)

app.include_router(api_router, prefix=settings.api_prefix)

# 静态资源：对应 CVAT 的 STATIC_URL = "/static/" + STATIC_ROOT（django.contrib.staticfiles 提供）。
# 前端通过 /server/about 的 logo_url 绝对地址直接引用，故不加认证。
app.mount("/static", StaticFiles(directory=settings.static_root), name="static")

# 品牌覆盖目录（管理后台上传的 logo / favicon）。目录必须先存在，
# 否则 StaticFiles 会在启动时报 check_dir。见 api/v1/server.py 的品牌资源段。
_branding_root = Path(settings.branding_root)
_branding_root.mkdir(parents=True, exist_ok=True)
app.mount("/branding", StaticFiles(directory=_branding_root), name="branding")


@app.get(f"{settings.api_prefix}/health", tags=["health"])
async def health() -> dict[str, str]:
    """运维探活 / 负载均衡健康检查（**刻意保留**）。

    只证明「进程活着、能接 HTTP」，不查数据库、不查磁盘（那些在 /admin/overview）。
    部署脚本与 nginx 反代前的自检、以及浏览器排查「502 还是 500」都靠它，
    因此不要因为前端不调它而删除。返回体保持稳定：{"status": "ok", ...}。
    """
    return {"status": "ok", "service": settings.app_name}
