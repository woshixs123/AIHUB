"""标签列表与预览图的可见性契约测试（全仓库 list 接口排查的副产品）。

两个都是「按关联 id 取资源」时绕过了可见性判定：

- ``GET /labels``：``?project_id=`` / ``?task_id=`` 直接按列过滤，``task_id`` 只校验
  任务存在；无参时返回全站标签。另外后端不认 ``?job_id=``（cvat-core 打开作业时
  发的正是它），请求落到无参分支 —— 既是越权也是功能错误。
- ``GET /{tasks,jobs,projects}/{id}/preview``：只判断对象是否存在，任何登录用户
  猜到 id 就能把别人数据集的首帧拉走。
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1 import labels as labels_api
from app.api.v1 import previews as previews_api
from app.core.security import create_access_token
from app.db.base import get_db
from app.models import Job, Label, Project, Task, User


@dataclass
class Harness:
    client: httpx.AsyncClient
    session: AsyncSession
    alice: User  # 无关用户
    bob: User  # 项目 / 任务负责人
    project: Project
    task: Task
    job: Job
    project_label: Label
    task_label: Label

    def auth(self, user: User) -> dict[str, str]:
        return {"Authorization": f"Bearer {create_access_token(user.id, user.role)}"}


@pytest.fixture
async def harness(db_session: AsyncSession) -> AsyncIterator[Harness]:
    session = db_session
    alice = User(username=f"lbl-alice-{uuid.uuid4().hex[:8]}", password_hash="x", role="user")
    bob = User(username=f"lbl-bob-{uuid.uuid4().hex[:8]}", password_hash="x", role="user")
    session.add_all([alice, bob])
    await session.commit()

    project = Project(name="p-labels", owner_id=bob.id)
    session.add(project)
    await session.commit()
    task = Task(name="t-labels", project_id=project.id, owner_id=bob.id)
    session.add(task)
    await session.commit()
    job = Job(task_id=task.id, start_frame=0, stop_frame=4)
    session.add(job)
    await session.commit()

    project_label = Label(project_id=project.id, name="车", color="#ff0000", type="rectangle")
    task_label = Label(task_id=task.id, name="人", color="#00ff00", type="rectangle")
    session.add_all([project_label, task_label])
    await session.commit()

    app = FastAPI()
    app.include_router(labels_api.router)
    app.include_router(previews_api.router)

    async def _db() -> AsyncIterator[AsyncSession]:
        yield session

    app.dependency_overrides[get_db] = _db

    harness = Harness(
        client=httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test"),
        session=session,
        alice=alice,
        bob=bob,
        project=project,
        task=task,
        job=job,
        project_label=project_label,
        task_label=task_label,
    )
    try:
        yield harness
    finally:
        await harness.client.aclose()


# --------------------------------------------------------------------------- #
# labels
# --------------------------------------------------------------------------- #


async def test_labels_by_project_rejects_foreign_project(harness: Harness):
    response = await harness.client.get(
        f"/labels?project_id={harness.project.id}", headers=harness.auth(harness.alice)
    )
    assert response.status_code == 404, response.text


async def test_labels_by_task_rejects_foreign_task(harness: Harness):
    response = await harness.client.get(
        f"/labels?task_id={harness.task.id}", headers=harness.auth(harness.alice)
    )
    assert response.status_code == 404, response.text


async def test_labels_by_job_rejects_foreign_job(harness: Harness):
    response = await harness.client.get(
        f"/labels?job_id={harness.job.id}", headers=harness.auth(harness.alice)
    )
    assert response.status_code == 404, response.text


async def test_labels_unfiltered_list_is_scoped_to_visible(harness: Harness):
    """无参不再返回全站标签。"""
    response = await harness.client.get("/labels", headers=harness.auth(harness.alice))
    assert response.status_code == 200, response.text
    assert response.json()["results"] == []


async def test_labels_by_job_returns_task_and_project_labels(harness: Harness):
    """cvat-core 打开作业发的就是 ?job_id=，必须拿到「任务的 + 所属项目的」标签。"""
    response = await harness.client.get(
        f"/labels?job_id={harness.job.id}", headers=harness.auth(harness.bob)
    )
    assert response.status_code == 200, response.text
    names = {item["name"] for item in response.json()["results"]}
    assert names == {"车", "人"}


async def test_labels_unfiltered_list_shows_own_labels(harness: Harness):
    response = await harness.client.get("/labels", headers=harness.auth(harness.bob))
    assert response.status_code == 200, response.text
    names = {item["name"] for item in response.json()["results"]}
    assert names == {"车", "人"}


# --------------------------------------------------------------------------- #
# previews
# --------------------------------------------------------------------------- #


async def test_job_preview_rejects_foreign_job(harness: Harness):
    response = await harness.client.get(
        f"/jobs/{harness.job.id}/preview", headers=harness.auth(harness.alice)
    )
    assert response.status_code == 404, response.text
    assert "作业不存在" in response.json()["detail"]


async def test_task_preview_rejects_foreign_task(harness: Harness):
    response = await harness.client.get(
        f"/tasks/{harness.task.id}/preview", headers=harness.auth(harness.alice)
    )
    assert response.status_code == 404, response.text
    assert "任务不存在" in response.json()["detail"]


async def test_project_preview_rejects_foreign_project(harness: Harness):
    response = await harness.client.get(
        f"/projects/{harness.project.id}/preview", headers=harness.auth(harness.alice)
    )
    assert response.status_code == 404, response.text
    assert "项目不存在" in response.json()["detail"]


async def test_visible_job_without_frames_still_reports_empty(harness: Harness):
    """可见但没有帧时仍是「暂无预览图」，说明越权判定没有把正常路径一起挡掉。"""
    response = await harness.client.get(
        f"/jobs/{harness.job.id}/preview", headers=harness.auth(harness.bob)
    )
    assert response.status_code == 404, response.text
    assert "暂无预览图" in response.json()["detail"]
