"""API v1 路由聚合。"""

from __future__ import annotations

from fastapi import APIRouter

from app.api.v1 import annotations, auth, data, jobs, labels, projects, tasks, users

api_router = APIRouter()
api_router.include_router(auth.router)
api_router.include_router(users.router)
api_router.include_router(projects.router)
api_router.include_router(tasks.router)
api_router.include_router(jobs.router)
api_router.include_router(labels.router)
api_router.include_router(annotations.router)
api_router.include_router(data.router)
