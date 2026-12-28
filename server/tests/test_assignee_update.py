"""``PATCH /api/{projects,tasks,jobs}/{id}`` 的指派人契约。

覆盖两类真实缺陷（见 `.workbuddy/tmp/bug-report-2026-12-10.md` 第 2 节）：

1. **字段名**：上游 ``JobWriteSerializer`` 的写字段叫 ``assignee``
   （`cvat/apps/engine/serializers.py:1349`），cvat-core 的 ``Job.save()`` 也发
   ``assignee``（`cvat-core/src/session-implementation.ts:76`）。本项目原先只认
   ``assignee_id``，Pydantic 默认忽略多余字段 → 接口 200 但指派人永远改不掉。
   项目 / 任务不同：上游写字段本来就是 ``assignee_id``，cvat-core 也发
   ``assignee_id``（`project-implementation.ts:63`、`session-implementation.ts:733`）。

2. **响应读到旧值**：会话是 ``expire_on_commit=False``（`app/db/base.py`），
   commit 后 identity map 里的 ``assignee`` 关系不会失效，回读时的 ``selectinload``
   也覆盖不了已加载的关系 → PATCH 响应里 ``assignee`` 是旧值，前端拿响应重建对象，
   选择框于是变空（库里的值其实是对的）。

另外校验「指派给不存在的用户」由 500（外键违约）改为 400。
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass

import httpx
import pytest
from fastapi import FastAPI
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.api.v1 import jobs as jobs_api
from app.api.v1 import projects as projects_api
from app.api.v1 import tasks as tasks_api
from app.db.base import get_db
from app.models import Job, Project, Task, User
from app.schemas.engine import JobUpdate

# --------------------------------------------------------------------------- #
# schema 层（不需要数据库）
# --------------------------------------------------------------------------- #


def test_job_update_accepts_upstream_assignee_name():
    """上游契约名 assignee → 内部落库字段 assignee_id。"""
    payload = JobUpdate(assignee=7)
    assert payload.assignee_id == 7
    assert payload.model_dump(exclude_unset=True) == {"assignee_id": 7}
    # 显式 null 是「取消指派」，必须留在 fields_set 里，不能被当成「没传」
    assert JobUpdate(assignee=None).model_dump(exclude_unset=True) == {"assignee_id": None}


def test_job_update_still_accepts_legacy_assignee_id():
    """本项目旧名保留为兼容别名（上一轮的测试与外部脚本都在用）。"""
    assert JobUpdate(assignee_id=9).model_dump(exclude_unset=True) == {"assignee_id": 9}


def test_job_update_accepts_upstream_reviewer_name():
    assert JobUpdate(reviewer=11).model_dump(exclude_unset=True) == {"reviewer_id": 11}


@pytest.mark.parametrize("field", ["assignee_name", "user", "assigneeId"])
def test_job_update_rejects_unknown_fields(field):
    """字段名对不上必须立刻 422，而不是静默成功（extra='forbid'）。"""
    with pytest.raises(ValidationError) as excinfo:
        JobUpdate(**{field: 1})
    assert field in str(excinfo.value)


# --------------------------------------------------------------------------- #
# HTTP 层（需要 PostgreSQL；连不上就跳过）
# --------------------------------------------------------------------------- #


@dataclass
class Harness:
    client: httpx.AsyncClient
    app: FastAPI
    session: AsyncSession
    admin: User
    target: User
    project: Project
    task: Task
    job: Job


@pytest.fixture
async def harness(db_session: AsyncSession) -> AsyncIterator[Harness]:
    session = db_session
    admin = User(
        username=f"assign-admin-{uuid.uuid4().hex[:8]}",
        password_hash="x",
        role="superuser",
        is_active=True,
    )
    target = User(
        username=f"assign-target-{uuid.uuid4().hex[:8]}",
        password_hash="x",
        role="user",
        is_active=True,
    )
    session.add_all([admin, target])
    await session.commit()

    project = Project(name="p-assignee", owner_id=admin.id)
    session.add(project)
    await session.commit()
    task = Task(name="t-assignee", project_id=project.id, owner_id=admin.id)
    session.add(task)
    await session.commit()
    job = Job(task_id=task.id, start_frame=0, stop_frame=9)
    session.add(job)
    await session.commit()

    app = FastAPI()
    app.include_router(projects_api.router)
    app.include_router(tasks_api.router)
    app.include_router(jobs_api.router)

    async def _db() -> AsyncIterator[AsyncSession]:
        yield session

    async def _current() -> User:
        return admin

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_user] = _current

    harness = Harness(
        client=httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test"),
        app=app,
        session=session,
        admin=admin,
        target=target,
        project=project,
        task=task,
        job=job,
    )
    try:
        yield harness
    finally:
        await harness.client.aclose()


async def _reload(session: AsyncSession, model, pk: int):
    """从库里重读（populate_existing 绕开 identity map 里的旧值）。"""
    obj = await session.get(model, pk, populate_existing=True)
    assert obj is not None
    return obj


async def test_job_assignee_is_written_and_echoed_back(harness: Harness):
    url = f"/jobs/{harness.job.id}"
    response = await harness.client.patch(url, json={"assignee": harness.target.id})
    assert response.status_code == 200, response.text
    body = response.json()
    # 响应体里就是新指派人（修复前这里恒为 null）
    assert body["assignee"] is not None
    assert body["assignee"]["id"] == harness.target.id
    assert body["assignee"]["username"] == harness.target.username

    # GET 与库三方一致
    assert (await harness.client.get(url)).json()["assignee"]["id"] == harness.target.id
    assert (await _reload(harness.session, Job, harness.job.id)).assignee_id == harness.target.id


async def test_job_assignee_can_be_cleared(harness: Harness):
    url = f"/jobs/{harness.job.id}"
    assert (await harness.client.patch(url, json={"assignee": harness.target.id})).status_code == 200

    response = await harness.client.patch(url, json={"assignee": None})
    assert response.status_code == 200, response.text
    assert response.json()["assignee"] is None
    assert (await _reload(harness.session, Job, harness.job.id)).assignee_id is None


async def test_job_assignee_unknown_user_is_400(harness: Harness):
    """修复前是外键违约 → 500。"""
    response = await harness.client.patch(
        f"/jobs/{harness.job.id}", json={"assignee": 99_999_999}
    )
    assert response.status_code == 400, response.text
    assert "用户不存在" in response.json()["detail"]
    assert (await _reload(harness.session, Job, harness.job.id)).assignee_id is None


async def test_job_stage_state_transition_still_works(harness: Harness):
    """审核流程依赖的 stage/state 迁移不能被这次改动误伤。"""
    response = await harness.client.patch(
        f"/jobs/{harness.job.id}", json={"stage": "validation", "state": "in progress"}
    )
    assert response.status_code == 200, response.text
    assert (response.json()["stage"], response.json()["state"]) == ("validation", "in progress")


@pytest.mark.parametrize("clear", [False, True])
async def test_project_assignee_cannot_reassign_or_clear(harness: Harness, clear: bool):
    url = f"/projects/{harness.project.id}"
    assigned = harness.target.id
    assert (await harness.client.patch(url, json={"assignee_id": assigned})).status_code == 200
    harness.app.dependency_overrides[get_current_user] = lambda: harness.target
    assert (await harness.client.patch(url, json={"name": "edited"})).status_code == 200
    response = await harness.client.patch(
        url, json={"assignee_id": None if clear else harness.admin.id, "name": "rejected"}
    )
    saved = await _reload(harness.session, Project, harness.project.id)
    assert (response.status_code, saved.assignee_id, saved.name) == (403, assigned, "edited")
    assert (await harness.client.get(url)).status_code == 200


async def test_project_owner_and_non_owner_admin_can_assign(harness: Harness):
    harness.project.owner_id = harness.target.id
    await harness.session.commit()
    url = f"/projects/{harness.project.id}"
    assert (await harness.client.patch(url, json={"assignee_id": harness.target.id})).status_code == 200
    harness.app.dependency_overrides[get_current_user] = lambda: harness.target
    response = await harness.client.patch(url, json={"assignee_id": harness.admin.id})
    assert response.status_code == 200
    assert response.json()["assignee"]["id"] == harness.admin.id


async def test_project_assignee_is_written_and_echoed_back(harness: Harness):
    url = f"/projects/{harness.project.id}"
    response = await harness.client.patch(url, json={"assignee_id": harness.target.id})
    assert response.status_code == 200, response.text
    assert response.json()["assignee"]["id"] == harness.target.id
    assert (await harness.client.get(url)).json()["assignee"]["id"] == harness.target.id
    assert (await _reload(harness.session, Project, harness.project.id)).assignee_id == (
        harness.target.id
    )


async def test_project_assignee_can_be_cleared(harness: Harness):
    url = f"/projects/{harness.project.id}"
    assert (await harness.client.patch(url, json={"assignee_id": harness.target.id})).status_code == 200

    response = await harness.client.patch(url, json={"assignee_id": None})
    assert response.status_code == 200, response.text
    assert response.json()["assignee"] is None
    assert (await _reload(harness.session, Project, harness.project.id)).assignee_id is None


async def test_project_assignee_unknown_user_is_400(harness: Harness):
    response = await harness.client.patch(
        f"/projects/{harness.project.id}", json={"assignee_id": 99_999_999}
    )
    assert response.status_code == 400, response.text
    assert (await _reload(harness.session, Project, harness.project.id)).assignee_id is None


async def test_task_assignee_is_written_and_echoed_back(harness: Harness):
    url = f"/tasks/{harness.task.id}"
    response = await harness.client.patch(url, json={"assignee_id": harness.target.id})
    assert response.status_code == 200, response.text
    assert response.json()["assignee"]["id"] == harness.target.id
    assert (await harness.client.get(url)).json()["assignee"]["id"] == harness.target.id
    assert (await _reload(harness.session, Task, harness.task.id)).assignee_id == harness.target.id


async def test_task_assignee_can_be_cleared(harness: Harness):
    url = f"/tasks/{harness.task.id}"
    assert (await harness.client.patch(url, json={"assignee_id": harness.target.id})).status_code == 200

    response = await harness.client.patch(url, json={"assignee_id": None})
    assert response.status_code == 200, response.text
    assert response.json()["assignee"] is None
    assert (await _reload(harness.session, Task, harness.task.id)).assignee_id is None


async def test_task_assignee_unknown_user_is_400(harness: Harness):
    response = await harness.client.patch(
        f"/tasks/{harness.task.id}", json={"assignee_id": 99_999_999}
    )
    assert response.status_code == 400, response.text
    assert (await _reload(harness.session, Task, harness.task.id)).assignee_id is None
