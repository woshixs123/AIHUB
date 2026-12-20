"""训练列表服务端分页 / 过滤 / 搜索 / 排序 + 全局单活跃训练约束的契约测试。"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.api.v1 import trainings
from app.db.base import get_db
from app.models import Project, TrainingRun, User


@dataclass
class Harness:
    client: httpx.AsyncClient
    app: FastAPI
    session: AsyncSession
    admin: User
    project: Project

    async def add_run(self, name: str, status: str = "finished", **kwargs: Any) -> TrainingRun:
        payload: dict[str, Any] = {
            "name": name,
            "status": status,
            "project_id": self.project.id,
            "project_name": self.project.name,
            "owner_id": self.admin.id,
            "config": {},
        }
        payload.update(kwargs)
        run = TrainingRun(**payload)
        self.session.add(run)
        await self.session.commit()
        return run

    async def get_list(self, **params: Any) -> dict[str, Any]:
        response = await self.client.get("/trainings", params=params)
        assert response.status_code == 200, response.text
        return response.json()


@pytest.fixture
async def harness(db_session: AsyncSession) -> AsyncIterator[Harness]:
    session = db_session
    admin = User(username=f"tp-admin-{uuid.uuid4().hex[:8]}", password_hash="x", role="superuser")
    session.add(admin)
    await session.commit()
    project = Project(name=f"tp-project-{uuid.uuid4().hex[:8]}", owner_id=admin.id)
    session.add(project)
    await session.commit()

    app = FastAPI()
    app.include_router(trainings.router)

    async def _db() -> AsyncIterator[AsyncSession]:
        yield session

    async def _current() -> User:
        return admin

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_user] = _current

    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    )
    try:
        yield Harness(client=client, app=app, session=session, admin=admin, project=project)
    finally:
        await client.aclose()


def token() -> str:
    return f"tp-{uuid.uuid4().hex[:10]}"


async def test_trainings_pagination_default_and_page_slicing(harness: Harness) -> None:
    mark = token()
    created = [await harness.add_run(f"{mark}-{index:02d}") for index in range(12)]

    first = await harness.get_list(search=mark)
    assert first["count"] == 12
    assert len(first["results"]) == 10
    # 默认排序 -id（与其它列表契约一致）
    assert [item["id"] for item in first["results"]] == sorted(
        [run.id for run in created], reverse=True
    )[:10]

    second = await harness.get_list(search=mark, page=2)
    assert second["count"] == 12
    assert [item["id"] for item in second["results"]] == sorted(
        [run.id for run in created], reverse=True
    )[10:]

    beyond = await harness.get_list(search=mark, page=9, page_size=2)
    assert beyond["count"] == 12
    assert beyond["results"] == []
    assert (await harness.client.get("/trainings", params={"page_size": 0})).status_code == 422


async def test_trainings_filter_search_and_sort(harness: Harness) -> None:
    mark = token()
    finished = await harness.add_run(f"{mark}-a", status="finished")
    failed = await harness.add_run(f"{mark}-b", status="failed")

    searched = await harness.get_list(search=mark.upper())
    assert {item["id"] for item in searched["results"]} == {finished.id, failed.id}

    filtered = await harness.get_list(
        search=mark,
        filter=json.dumps({"==": [{"var": "status"}, "finished"]}),
    )
    assert [item["id"] for item in filtered["results"]] == [finished.id]

    by_id = await harness.get_list(
        search=mark,
        filter=json.dumps({"in": [{"var": "id"}, [finished.id, failed.id]]}),
    )
    assert {item["id"] for item in by_id["results"]} == {finished.id, failed.id}

    asc = await harness.get_list(search=mark, sort="name")
    assert [item["id"] for item in asc["results"]] == [finished.id, failed.id]
    desc = await harness.get_list(search=mark, sort="-name")
    assert [item["id"] for item in desc["results"]] == [failed.id, finished.id]

    # 按项目名搜索/过滤也走 SQL，不只当前页内存数据
    by_project = await harness.get_list(search=harness.project.name)
    assert finished.id in {item["id"] for item in by_project["results"]}


async def test_partial_unique_index_allows_only_one_running_run(harness: Harness) -> None:
    mark = token()
    active = await harness.add_run(f"{mark}-active", status="running")

    with pytest.raises(IntegrityError):
        async with harness.session.begin_nested():
            harness.session.add(
                TrainingRun(
                    name=f"{mark}-second-running",
                    status="running",
                    project_id=harness.project.id,
                    project_name=harness.project.name,
                    owner_id=harness.admin.id,
                    config={},
                )
            )
            await harness.session.flush()

    with pytest.raises(IntegrityError):
        async with harness.session.begin_nested():
            harness.session.add(TrainingRun(name="duplicate", project_id=harness.project.id, status="queued"))
            await harness.session.flush()

    b, c = Project(name="B"), Project(name="C")
    harness.session.add_all([b, c])
    await harness.session.flush()
    queued = await harness.add_run(f"{mark}-queued", status="queued", project_id=b.id)
    another = await harness.add_run(f"{mark}-another", status="queued", project_id=c.id)
    page = await harness.get_list(search=mark, page_size=1)
    assert page["queue"]["waiting"] == 2
    assert page["queue"]["running"]["id"] == active.id
    assert page["results"][0]["queue_position"] == 2
    with pytest.raises(IntegrityError):
        async with harness.session.begin_nested():
            harness.session.add(TrainingRun(name="duplicate", project_id=b.id, status="queued"))
            await harness.session.flush()
    finished = await harness.add_run(f"{mark}-done", status="finished")
    active_ids = list(
        await harness.session.scalars(
            select(TrainingRun.id).where(TrainingRun.status.in_(("queued", "running")))
        )
    )
    assert set(active_ids) == {active.id, queued.id, another.id}
    assert (await harness.session.get(TrainingRun, finished.id)).status == "finished"
