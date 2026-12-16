"""按对象存储的预览缩略图契约测试。

覆盖：首次生成后不再刷新、共享源图的对象删除互不影响、删项目/任务联动清理
缩略图、清理失败不影响删除接口、空对象 404、作业 stop_frame 上界、权限校验先于
条件请求、旧 id 复用时的过期缩略图重生成。
"""

from __future__ import annotations

import io
import logging
import os
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from PIL import Image
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1 import previews as previews_api
from app.api.v1 import projects as projects_api
from app.api.v1 import tasks as tasks_api
from app.core.config import settings
from app.core.security import create_access_token
from app.db.base import get_db
from app.models import Asset, Job, Project, Task, User
from app.services import previews, storage


@pytest.fixture
def data_roots(tmp_path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data_root = tmp_path / "data"
    datasets_root = tmp_path / "datasets"
    training_root = tmp_path / "training"
    for path in (data_root, datasets_root, training_root):
        path.mkdir()
    monkeypatch.setattr(settings, "data_root", str(data_root), raising=False)
    monkeypatch.setattr(settings, "datasets_root", str(datasets_root), raising=False)
    monkeypatch.setattr(settings, "training_root", str(training_root), raising=False)
    return data_root


def _jpeg(color: tuple[int, int, int], size: tuple[int, int] = (900, 600)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, format="JPEG", quality=92)
    return buffer.getvalue()


@dataclass
class Harness:
    client: httpx.AsyncClient
    session: AsyncSession
    owner: User
    stranger: User
    project: Project
    data_root: Path

    def auth(self, user: User) -> dict[str, str]:
        return {"Authorization": f"Bearer {create_access_token(user.id, user.role)}"}

    async def add_task(
        self,
        name: str,
        project_id: int | None,
        assets: list[tuple[int, bytes]],
    ) -> Task:
        task = Task(name=name, project_id=project_id, owner_id=self.owner.id)
        self.session.add(task)
        await self.session.flush()
        for frame, image_bytes in assets:
            rel_path, sha256 = storage.save_image(image_bytes, "jpg")
            self.session.add(
                Asset(
                    task_id=task.id,
                    frame=frame,
                    name=f"{frame}.jpg",
                    rel_path=rel_path,
                    sha256=sha256,
                    size=len(image_bytes),
                    width=900,
                    height=600,
                    mime="image/jpeg",
                )
            )
        await self.session.commit()
        return task

    async def add_job(self, task_id: int, start: int, stop: int) -> Job:
        job = Job(task_id=task_id, start_frame=start, stop_frame=stop)
        self.session.add(job)
        await self.session.commit()
        return job


@pytest.fixture
async def harness(
    data_roots: Path, db_session: AsyncSession
) -> AsyncIterator[Harness]:
    session = db_session
    owner = User(username=f"pv-obj-owner-{uuid.uuid4().hex[:8]}", password_hash="x", role="user")
    stranger = User(
        username=f"pv-obj-stranger-{uuid.uuid4().hex[:8]}", password_hash="x", role="user"
    )
    session.add_all([owner, stranger])
    await session.flush()
    project = Project(name=f"pv-obj-project-{uuid.uuid4().hex[:8]}", owner_id=owner.id)
    session.add(project)
    await session.commit()

    app = FastAPI()
    app.include_router(previews_api.router)
    app.include_router(projects_api.router)
    app.include_router(tasks_api.router)

    async def _db() -> AsyncIterator[AsyncSession]:
        yield session

    app.dependency_overrides[get_db] = _db

    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    )
    try:
        yield Harness(
            client=client,
            session=session,
            owner=owner,
            stranger=stranger,
            project=project,
            data_root=data_roots,
        )
    finally:
        await client.aclose()


async def test_thumbnail_generated_once_and_never_refreshed(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    image_a, image_b = _jpeg((200, 30, 30)), _jpeg((30, 30, 200))
    task = await harness.add_task("once", harness.project.id, [(0, image_a), (1, image_a)])
    renders = 0
    original_render = previews._render

    def counting_render(source: Path) -> Image.Image:
        nonlocal renders
        renders += 1
        return original_render(source)

    monkeypatch.setattr(previews, "_render", counting_render)

    first = await harness.client.get(f"/tasks/{task.id}/preview", headers=harness.auth(harness.owner))
    assert first.status_code == 200
    target = previews.thumbnail_path("task", task.id)
    assert target.is_file()
    assert target.parent == harness.data_root / "previews" / "task"
    assert renders == 1

    # 源图文件被替换 + 首帧记录被删：仍返回首次保存的缩略图，不重新生成
    from sqlalchemy import delete, select

    asset0 = await harness.session.scalar(
        select(Asset).where(Asset.task_id == task.id, Asset.frame == 0)
    )
    assert asset0 is not None
    source_path = harness.data_root / asset0.rel_path
    assert source_path.is_file()
    source_path.write_bytes(image_b)
    await harness.session.execute(delete(Asset).where(Asset.id == asset0.id))
    await harness.session.commit()

    again = await harness.client.get(f"/tasks/{task.id}/preview", headers=harness.auth(harness.owner))
    assert again.status_code == 200
    assert again.content == first.content
    assert renders == 1


async def test_shared_image_delete_task_keeps_other_task_preview(harness: Harness) -> None:
    shared = _jpeg((40, 160, 40))
    task_a = await harness.add_task("shared-a", harness.project.id, [(0, shared)])
    task_b = await harness.add_task("shared-b", harness.project.id, [(0, shared)])

    resp_a = await harness.client.get(f"/tasks/{task_a.id}/preview", headers=harness.auth(harness.owner))
    resp_b = await harness.client.get(f"/tasks/{task_b.id}/preview", headers=harness.auth(harness.owner))
    assert resp_a.status_code == 200 and resp_b.status_code == 200
    path_a = previews.thumbnail_path("task", task_a.id)
    path_b = previews.thumbnail_path("task", task_b.id)
    assert path_a != path_b and path_a.is_file() and path_b.is_file()

    deleted = await harness.client.delete(f"/tasks/{task_a.id}", headers=harness.auth(harness.owner))
    assert deleted.status_code == 204, deleted.text
    assert not path_a.exists()
    assert path_b.is_file()

    still = await harness.client.get(f"/tasks/{task_b.id}/preview", headers=harness.auth(harness.owner))
    assert still.status_code == 200
    assert still.content == resp_b.content


async def test_delete_project_removes_project_task_job_previews(harness: Harness) -> None:
    task = await harness.add_task("proj-task", harness.project.id, [(0, _jpeg((100, 100, 20)))])
    job = await harness.add_job(task.id, 0, 1)

    for url in (
        f"/projects/{harness.project.id}/preview",
        f"/tasks/{task.id}/preview",
        f"/jobs/{job.id}/preview",
    ):
        resp = await harness.client.get(url, headers=harness.auth(harness.owner))
        assert resp.status_code == 200, resp.text

    paths = [
        previews.thumbnail_path("project", harness.project.id),
        previews.thumbnail_path("task", task.id),
        previews.thumbnail_path("job", job.id),
    ]
    assert all(path.is_file() for path in paths)

    deleted = await harness.client.delete(
        f"/projects/{harness.project.id}", headers=harness.auth(harness.owner)
    )
    assert deleted.status_code == 204, deleted.text
    assert all(not path.exists() for path in paths)


async def test_delete_task_removes_task_and_job_previews_only(harness: Harness) -> None:
    task_a = await harness.add_task("del-a", harness.project.id, [(0, _jpeg((10, 90, 120)))])
    job_a = await harness.add_job(task_a.id, 0, 1)
    task_b = await harness.add_task("del-b", harness.project.id, [(0, _jpeg((120, 90, 10)))])

    for url in (
        f"/tasks/{task_a.id}/preview",
        f"/jobs/{job_a.id}/preview",
        f"/tasks/{task_b.id}/preview",
    ):
        assert (await harness.client.get(url, headers=harness.auth(harness.owner))).status_code == 200

    path_a = previews.thumbnail_path("task", task_a.id)
    path_job = previews.thumbnail_path("job", job_a.id)
    path_b = previews.thumbnail_path("task", task_b.id)
    assert path_a.is_file() and path_job.is_file() and path_b.is_file()

    deleted = await harness.client.delete(
        f"/tasks/{task_a.id}", headers=harness.auth(harness.owner)
    )
    assert deleted.status_code == 204, deleted.text
    assert not path_a.exists()
    assert not path_job.exists()
    assert path_b.is_file()
    still = await harness.client.get(f"/tasks/{task_b.id}/preview", headers=harness.auth(harness.owner))
    assert still.status_code == 200


async def test_delete_task_succeeds_when_preview_removal_fails(
    harness: Harness, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    task = await harness.add_task("perm", harness.project.id, [])
    path = previews.thumbnail_path("task", task.id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")

    def deny_unlink(self: Path, *args, **kwargs):  # type: ignore[no-untyped-def]
        raise PermissionError("denied")

    monkeypatch.setattr(Path, "unlink", deny_unlink)
    with caplog.at_level(logging.WARNING, logger=previews.__name__):
        deleted = await harness.client.delete(
            f"/tasks/{task.id}", headers=harness.auth(harness.owner)
        )
    assert deleted.status_code == 204, deleted.text
    assert any("删除预览缩略图失败" in record.getMessage() for record in caplog.records)


async def test_delete_project_succeeds_when_preview_removal_fails(
    harness: Harness, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    task = await harness.add_task("perm-proj", harness.project.id, [])
    path = previews.thumbnail_path("task", task.id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")

    def deny_unlink(self: Path, *args, **kwargs):  # type: ignore[no-untyped-def]
        raise PermissionError("denied")

    monkeypatch.setattr(Path, "unlink", deny_unlink)
    with caplog.at_level(logging.WARNING, logger=previews.__name__):
        deleted = await harness.client.delete(
            f"/projects/{harness.project.id}", headers=harness.auth(harness.owner)
        )
    assert deleted.status_code == 204, deleted.text
    assert any("删除预览缩略图失败" in record.getMessage() for record in caplog.records)


async def test_empty_objects_return_404_without_generating_files(harness: Harness) -> None:
    empty_project = Project(name="pv-empty-project", owner_id=harness.owner.id)
    harness.session.add(empty_project)
    await harness.session.commit()
    empty_task = Task(name="pv-empty-task", project_id=None, owner_id=harness.owner.id)
    harness.session.add(empty_task)
    await harness.session.commit()

    for url in (
        f"/projects/{empty_project.id}/preview",
        f"/tasks/{empty_task.id}/preview",
        f"/projects/{harness.project.id}/preview",
    ):
        resp = await harness.client.get(url, headers=harness.auth(harness.owner))
        assert resp.status_code == 404, resp.text
        assert "cache-control" not in resp.headers
    assert not (harness.data_root / "previews").exists() or not list(
        (harness.data_root / "previews").rglob("*.jpg")
    )


async def test_job_preview_respects_stop_frame(harness: Harness) -> None:
    color2, color5 = (250, 0, 0), (0, 0, 250)
    task = await harness.add_task(
        "frames", harness.project.id, [(2, _jpeg(color2)), (5, _jpeg(color5))]
    )
    # 任务里有 frame 5 但都超出 [3, 4]，不能取到 stop_frame 之后的帧
    out_of_range = await harness.add_job(task.id, 3, 4)
    resp = await harness.client.get(
        f"/jobs/{out_of_range.id}/preview", headers=harness.auth(harness.owner)
    )
    assert resp.status_code == 404, resp.text
    assert not previews.thumbnail_path("job", out_of_range.id).exists()

    # [1, 4] 取 frame 2，与只有 frame 2 的任务缩略图一致
    in_range = await harness.add_job(task.id, 1, 4)
    resp_in = await harness.client.get(
        f"/jobs/{in_range.id}/preview", headers=harness.auth(harness.owner)
    )
    assert resp_in.status_code == 200
    only2 = await harness.add_task("only2", harness.project.id, [(2, _jpeg(color2))])
    base = await harness.client.get(
        f"/tasks/{only2.id}/preview", headers=harness.auth(harness.owner)
    )
    assert base.status_code == 200
    assert resp_in.content == base.content


async def test_unauthorized_conditional_request_gets_404_not_304(harness: Harness) -> None:
    task = await harness.add_task("private", harness.project.id, [(0, _jpeg((5, 5, 5)))])
    job = await harness.add_job(task.id, 0, 1)
    headers = harness.auth(harness.stranger)
    headers["If-None-Match"] = "*"

    for url in (
        f"/tasks/{task.id}/preview",
        f"/jobs/{job.id}/preview",
        f"/projects/{harness.project.id}/preview",
    ):
        resp = await harness.client.get(url, headers=headers)
        assert resp.status_code == 404, (url, resp.status_code, resp.text)
    assert not previews.thumbnail_path("task", task.id).exists()
    assert not previews.thumbnail_path("job", job.id).exists()
    assert not previews.thumbnail_path("project", harness.project.id).exists()


async def test_stale_thumbnail_older_than_object_is_regenerated(harness: Harness) -> None:
    task = await harness.add_task("stale", harness.project.id, [(0, _jpeg((20, 200, 20)))])
    target = previews.thumbnail_path("task", task.id)
    target.parent.mkdir(parents=True, exist_ok=True)
    old_bytes = _jpeg((0, 0, 0), size=(20, 20))
    target.write_bytes(old_bytes)
    old_time = (task.created_at - timedelta(hours=1)).timestamp()
    os.utime(target, (old_time, old_time))

    resp = await harness.client.get(f"/tasks/{task.id}/preview", headers=harness.auth(harness.owner))
    assert resp.status_code == 200
    assert resp.content != old_bytes
    thumb = Image.open(io.BytesIO(resp.content))
    assert max(thumb.size) == 256
    assert target.stat().st_mtime >= task.created_at.timestamp()


async def test_legacy_hash_thumbnail_is_not_used_or_removed(harness: Harness) -> None:
    image = _jpeg((180, 180, 0))
    task = await harness.add_task("legacy", harness.project.id, [(0, image)])
    # 旧命名：previews/{xx}/{key}_256.jpg
    legacy = (
        harness.data_root / "previews" / "ab" / (f"ab{'0' * 62}_256.jpg")
    )
    legacy.parent.mkdir(parents=True, exist_ok=True)
    legacy.write_bytes(b"legacy")

    resp = await harness.client.get(f"/tasks/{task.id}/preview", headers=harness.auth(harness.owner))
    assert resp.status_code == 200
    assert resp.content != b"legacy"
    assert legacy.is_file()
    assert previews.thumbnail_path("task", task.id).is_file()
