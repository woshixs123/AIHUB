"""data/meta PATCH（删除帧保存）回归测试。

工控机现场：保存标注时 cvat-core 先 ``job.frames.save()``，也就是
``PATCH /api/jobs/{id}/data/meta``；后端此前只实现了 GET，返回 405，前端把整次
保存判为失败（「无法保存标注 Method Not Allowed」），而实际上标注已经写入。
这里验证对齐 CVAT 后的行为：

* 作业级/任务级 PATCH 都能保存，GET 能读回；
* 作业只在自身帧区间内生效，区间外的删除状态保留；
* 重复帧、越界帧、非本作业帧、非法云存储按 400 拒绝，权限不可绕过。
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.api.v1 import data as data_api
from app.db.base import get_db
from app.models import Asset, Job, Project, Task, User
from app.services import yolo


@dataclass
class Harness:
    client: httpx.AsyncClient
    session: AsyncSession
    current: dict[str, User]
    user: User
    task: Task
    job: Job

    async def patch(self, url: str, payload: Any) -> httpx.Response:
        return await self.client.patch(url, json=payload)

    async def get(self, url: str) -> httpx.Response:
        return await self.client.get(url)


async def _make_assets(session: AsyncSession, task: Task, count: int) -> None:
    for frame in range(count):
        session.add(
            Asset(
                task_id=task.id,
                frame=frame,
                name=f"frame_{frame}.jpg",
                rel_path=f"images/{frame:02d}/{frame:064x}.jpg",
                sha256=f"{frame:064x}",
                size=10,
                width=64,
                height=64,
                mime="image/jpeg",
            )
        )


@pytest.fixture
async def harness(db_session: AsyncSession) -> AsyncIterator[Harness]:
    session = db_session
    user = User(username=f"meta-{uuid.uuid4().hex[:10]}", password_hash="x", role="user")
    session.add(user)
    await session.commit()

    project = Project(name="p-meta", owner_id=user.id)
    session.add(project)
    await session.commit()

    task = Task(
        name="t-meta",
        project_id=project.id,
        owner_id=user.id,
        size=10,
        start_frame=0,
        stop_frame=9,
    )
    session.add(task)
    await session.commit()
    await _make_assets(session, task, 10)
    await session.commit()

    job = Job(task_id=task.id, start_frame=0, stop_frame=9, assignee_id=user.id)
    session.add(job)
    await session.commit()

    app = FastAPI()
    app.include_router(data_api.router)
    current: dict[str, User] = {"user": user}

    async def _db() -> AsyncIterator[AsyncSession]:
        yield session

    async def _current() -> User:
        return current["user"]

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_user] = _current
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    )
    try:
        yield Harness(
            client=client,
            session=session,
            current=current,
            user=user,
            task=task,
            job=job,
        )
    finally:
        await client.aclose()


async def _reload(session: AsyncSession, model: Any, pk: int) -> Any:
    obj = await session.get(model, pk, populate_existing=True)
    assert obj is not None
    return obj


async def test_job_meta_patch_persists_and_get_reads_back(harness: Harness):
    response = await harness.patch(
        f"/jobs/{harness.job.id}/data/meta",
        {"deleted_frames": [1, 3], "cloud_storage_id": None},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["deleted_frames"] == [1, 3]
    assert len(body["frames"]) == 10

    job_meta = await harness.get(f"/jobs/{harness.job.id}/data/meta")
    assert job_meta.status_code == 200
    assert job_meta.json()["deleted_frames"] == [1, 3]

    task_meta = await harness.get(f"/tasks/{harness.task.id}/data/meta")
    assert task_meta.status_code == 200
    assert task_meta.json()["deleted_frames"] == [1, 3]

    row = await _reload(harness.session, Task, harness.task.id)
    assert row.deleted_frames == [1, 3]


async def test_job_meta_patch_restore_and_keep_other_jobs(harness: Harness):
    task = harness.task
    job1 = harness.job
    job1.stop_frame = 4
    job2 = Job(task_id=task.id, start_frame=5, stop_frame=9, assignee_id=harness.user.id)
    harness.session.add(job2)
    await harness.session.commit()

    first = await harness.patch(
        f"/jobs/{job1.id}/data/meta", {"deleted_frames": [0, 4]}
    )
    assert first.status_code == 200, first.text
    second = await harness.patch(
        f"/jobs/{job2.id}/data/meta", {"deleted_frames": [6, 9]}
    )
    assert second.status_code == 200, second.text

    task_meta = (await harness.get(f"/tasks/{task.id}/data/meta")).json()
    assert task_meta["deleted_frames"] == [0, 4, 6, 9]

    # 作业 meta 只回传本作业区间内的删除帧
    assert (await harness.get(f"/jobs/{job1.id}/data/meta")).json()["deleted_frames"] == [0, 4]
    assert (await harness.get(f"/jobs/{job2.id}/data/meta")).json()["deleted_frames"] == [6, 9]

    # 作业 1 恢复全部帧，只清区间内的，作业 2 的保留
    restored = await harness.patch(f"/jobs/{job1.id}/data/meta", {"deleted_frames": []})
    assert restored.status_code == 200, restored.text
    assert restored.json()["deleted_frames"] == []
    assert (await harness.get(f"/tasks/{task.id}/data/meta")).json()["deleted_frames"] == [6, 9]

    row = await _reload(harness.session, Task, task.id)
    assert row.deleted_frames == [6, 9]


async def test_task_meta_patch(harness: Harness):
    response = await harness.patch(
        f"/tasks/{harness.task.id}/data/meta", {"deleted_frames": [2, 5]}
    )
    assert response.status_code == 200, response.text
    assert response.json()["deleted_frames"] == [2, 5]
    assert (await harness.get(f"/tasks/{harness.task.id}/data/meta")).json()[
        "deleted_frames"
    ] == [2, 5]

    # 省略 deleted_frames 不改动，云存储为 null 可以接受
    unchanged = await harness.patch(
        f"/tasks/{harness.task.id}/data/meta", {"cloud_storage_id": None}
    )
    assert unchanged.status_code == 200, unchanged.text
    assert unchanged.json()["deleted_frames"] == [2, 5]


async def test_job_meta_patch_rejects_bad_payload(harness: Harness):
    job_url = f"/jobs/{harness.job.id}/data/meta"
    task_url = f"/tasks/{harness.task.id}/data/meta"

    dup = await harness.patch(job_url, {"deleted_frames": [1, 1]})
    assert dup.status_code == 400, dup.text
    assert "重复" in dup.json()["detail"]

    outside_job = await harness.patch(job_url, {"deleted_frames": [10]})
    assert outside_job.status_code == 400, outside_job.text
    assert "不属于当前作业" in outside_job.json()["detail"]

    unknown_task = await harness.patch(task_url, {"deleted_frames": [10]})
    assert unknown_task.status_code == 400, unknown_task.text
    assert "超出任务帧范围" in unknown_task.json()["detail"]

    negative = await harness.patch(job_url, {"deleted_frames": [-1]})
    assert negative.status_code == 422, negative.text

    missing = await harness.patch(job_url, {})
    assert missing.status_code == 422, missing.text

    cloud = await harness.patch(
        task_url, {"deleted_frames": [], "cloud_storage_id": 7}
    )
    assert cloud.status_code == 400, cloud.text

    # 非法请求都不应留下删除帧
    assert (await _reload(harness.session, Task, harness.task.id)).deleted_frames == []


async def test_meta_patch_respects_visibility(harness: Harness):
    stranger = User(username=f"meta-x-{uuid.uuid4().hex[:8]}", password_hash="x", role="user")
    harness.session.add(stranger)
    await harness.session.commit()
    harness.current["user"] = stranger

    job_response = await harness.patch(
        f"/jobs/{harness.job.id}/data/meta", {"deleted_frames": [1]}
    )
    assert job_response.status_code == 404
    task_response = await harness.patch(
        f"/tasks/{harness.task.id}/data/meta", {"deleted_frames": [1]}
    )
    assert task_response.status_code == 404
    assert (await _reload(harness.session, Task, harness.task.id)).deleted_frames == []


async def test_export_rows_skip_deleted_frames(harness: Harness):
    response = await harness.patch(
        f"/jobs/{harness.job.id}/data/meta", {"deleted_frames": [2, 4]}
    )
    assert response.status_code == 200, response.text

    task = await _reload(harness.session, Task, harness.task.id)
    job = await _reload(harness.session, Job, harness.job.id)
    rows = await yolo._frame_rows(harness.session, [task], [job])
    assert [row["frame"] for row in rows] == [0, 1, 3, 5, 6, 7, 8, 9]
