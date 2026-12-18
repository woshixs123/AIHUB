"""API v1 路由聚合。"""

from __future__ import annotations

from fastapi import APIRouter

from app.api.v1 import (
    admin,
    annotations,
    auth,
    backup,
    data,
    datasets,
    guides,
    issues,
    jobs,
    labels,
    lambda_api,
    models_api,
    previews,
    projects,
    server,
    streams,
    tasks,
    tokens,
    trainings,
    users,
)

api_router = APIRouter()
api_router.include_router(auth.router)
# 个人访问令牌：路径是 /api/auth/access_tokens（CVAT 同前缀），
# 与 auth.router 的 /auth 前缀不冲突（子路径更长，先注册更安全）
api_router.include_router(tokens.router)
api_router.include_router(users.router)
# 管理后台（AIHUB 自建；CVAT 对应 Django admin）
api_router.include_router(admin.router)
# 备份要排在 projects/tasks 之前：/tasks/backup 与 /tasks/{task_id} 同形，
# 先注册的优先匹配，否则 "backup" 会被当成 task_id 解析成 422。
api_router.include_router(backup.router)
api_router.include_router(projects.router)
api_router.include_router(tasks.router)
api_router.include_router(jobs.router)
api_router.include_router(labels.router)
api_router.include_router(annotations.router)
api_router.include_router(issues.router)
# 标注指南（对齐 CVAT /api/guides、/api/assets）
api_router.include_router(guides.router)
api_router.include_router(data.router)
api_router.include_router(datasets.router)
api_router.include_router(streams.router)
api_router.include_router(trainings.router)
api_router.include_router(lambda_api.router)
api_router.include_router(models_api.router)
api_router.include_router(previews.router)
# CVAT 契约兼容端点（前端启动链路 + 长任务 + lambda 桩）
api_router.include_router(server.router)
