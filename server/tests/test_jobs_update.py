"""``PATCH /api/jobs/{id}`` 的取值校验。

背景：``stage`` / ``state`` 在数据库里是带 CHECK 约束的 NOT NULL 列
（``models/project.py::Job`` 的 ``ck_jobs_stage`` / ``ck_jobs_state``）。上游用 DRF
``ChoiceField`` 校验，非法值直接 400；本项目原来把这两个字段当自由字符串，非法值一路
写进库才被 CHECK 拒掉，前端收到的是 500。

现在由 ``JobUpdate`` 的 ``Literal`` 挡在进库之前（FastAPI 统一返回 422），显式传 null
也在模型层拒掉（NOT NULL 列同样不该走到 commit）。这里既测 schema，也用真库跑一遍
HTTP，确认「非法值不落库、合法值照旧生效」。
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
from app.db.base import get_db
from app.models import Job, Project, Task, User
from app.schemas.engine import JobUpdate

# --------------------------------------------------------------------------- #
# schema 层（不需要数据库）
# --------------------------------------------------------------------------- #


def test_job_update_accepts_known_states_and_stages():
    assert JobUpdate(state="new").state == "new"
    assert JobUpdate(state="in progress").state == "in progress"
    assert JobUpdate(stage="validation").stage == "validation"
    # 省略字段表示「不改」，dump 时不应出现
    assert JobUpdate().model_dump(exclude_unset=True) == {}
    assert JobUpdate(assignee_id=7).model_dump(exclude_unset=True) == {"assignee_id": 7}


@pytest.mark.parametrize("state", ["review", "in-progress", "IN PROGRESS", "", "done"])
def test_job_update_rejects_unknown_state(state):
    with pytest.raises(ValidationError) as excinfo:
        JobUpdate(state=state)
    # 报错里要能看出允许哪些值，否则调用方无从修正
    assert "new" in str(excinfo.value) and "in progress" in str(excinfo.value)


@pytest.mark.parametrize("stage", ["review", "annotate", "acceptance ", "ANNOTATION"])
def test_job_update_rejects_unknown_stage(stage):
    with pytest.raises(ValidationError):
        JobUpdate(stage=stage)


@pytest.mark.parametrize("field", ["stage", "state"])
def test_job_update_rejects_explicit_null(field):
    """NOT NULL 列不能显式置空；省略字段才是「不改」。"""
    with pytest.raises(ValidationError) as excinfo:
        JobUpdate(**{field: None})
    assert "不能为 null" in str(excinfo.value)


def test_job_update_still_allows_unassigning_users():
    """assignee/reviewer 是可空列，传 null 仍是合法的「取消分配」。"""
    payload = JobUpdate(assignee_id=None, reviewer_id=None)
    assert payload.model_dump(exclude_unset=True) == {"assignee_id": None, "reviewer_id": None}


# --------------------------------------------------------------------------- #
# HTTP 层（需要 PostgreSQL；连不上就跳过）
# --------------------------------------------------------------------------- #


@dataclass
class Harness:
    client: httpx.AsyncClient
    app: FastAPI
    session: AsyncSession
    user: User
    job: Job


@pytest.fixture
async def harness(db_session: AsyncSession) -> AsyncIterator[Harness]:
    session = db_session
    user = User(username=f"jobowner-{uuid.uuid4().hex[:8]}", password_hash="x", role="user")
    session.add(user)
    await session.commit()

    project = Project(name="p-job-update", owner_id=user.id)
    session.add(project)
    await session.commit()
    task = Task(name="t-job-update", project_id=project.id, owner_id=user.id)
    session.add(task)
    await session.commit()
    job = Job(task_id=task.id, start_frame=0, stop_frame=9)
    session.add(job)
    await session.commit()

    app = FastAPI()
    app.include_router(jobs_api.router)

    async def _db() -> AsyncIterator[AsyncSession]:
        yield session

    async def _current() -> User:
        return user

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_user] = _current

    harness = Harness(
        client=httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test"),
        app=app,
        session=session,
        user=user,
        job=job,
    )
    try:
        yield harness
    finally:
        await harness.client.aclose()


async def _reload(session: AsyncSession, job_id: int) -> Job:
    """从库里重读（populate_existing 绕开 identity map 里的旧值）。"""
    job = await session.get(Job, job_id, populate_existing=True)
    assert job is not None
    return job


async def test_invalid_state_is_422_and_does_not_touch_row(harness: Harness):
    before = await _reload(harness.session, harness.job.id)
    assert (before.state, before.stage) == ("new", "annotation")

    response = await harness.client.patch(f"/jobs/{harness.job.id}", json={"state": "review"})
    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert any("state" in str(item.get("loc", [])) for item in detail)

    after = await _reload(harness.session, harness.job.id)
    assert (after.state, after.stage) == ("new", "annotation")


async def test_invalid_stage_is_422(harness: Harness):
    response = await harness.client.patch(f"/jobs/{harness.job.id}", json={"stage": "review"})
    assert response.status_code == 422, response.text
    assert (await _reload(harness.session, harness.job.id)).stage == "annotation"


async def test_explicit_null_state_is_422(harness: Harness):
    """以前传 null 会 setattr(None) 撞 NOT NULL 变成 500。"""
    response = await harness.client.patch(f"/jobs/{harness.job.id}", json={"state": None})
    assert response.status_code == 422, response.text
    assert (await _reload(harness.session, harness.job.id)).state == "new"


async def test_valid_transition_still_works(harness: Harness):
    """审核流程依赖的 stage/state 迁移不能被这次校验误伤。"""
    response = await harness.client.patch(
        f"/jobs/{harness.job.id}", json={"stage": "validation", "state": "in progress"}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["stage"], body["state"]) == ("validation", "in progress")

    job = await _reload(harness.session, harness.job.id)
    assert (job.stage, job.state) == ("validation", "in progress")

    # 只改 state、省略 stage 时 stage 保持不变
    response = await harness.client.patch(f"/jobs/{harness.job.id}", json={"state": "completed"})
    assert response.status_code == 200, response.text
    job = await _reload(harness.session, harness.job.id)
    assert (job.stage, job.state) == ("validation", "completed")


async def test_unassign_still_allowed(harness: Harness):
    harness.job.assignee_id = harness.user.id
    await harness.session.commit()

    response = await harness.client.patch(f"/jobs/{harness.job.id}", json={"assignee_id": None})
    assert response.status_code == 200, response.text
    # 以库里的值为准：响应体里的嵌套 assignee 取自当前会话的 identity map，
    # 关系对象不会因为改了外键就自动失效（前端 PATCH 后会整页重取，不受影响）。
    assert (await _reload(harness.session, harness.job.id)).assignee_id is None
