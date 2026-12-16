"""预览图缩略图与缓存头契约测试（对齐 CVAT prepare_preview_image + 缓存）。"""

from __future__ import annotations

import io
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from PIL import Image
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.api.v1 import previews
from app.core.config import settings
from app.db.base import get_db
from app.models import Asset, Project, Task, User
from app.services import storage


@dataclass
class Harness:
    client: httpx.AsyncClient
    session: AsyncSession
    task: Task
    project: Project
    data_root: Path
    original_bytes: bytes
    sha256: str


@pytest.fixture
async def harness(tmp_path, monkeypatch, db_session: AsyncSession) -> AsyncIterator[Harness]:
    data_root = tmp_path / "data"
    data_root.mkdir()
    monkeypatch.setattr(settings, "data_root", str(data_root), raising=False)

    session = db_session
    owner = User(username=f"pv-owner-{uuid.uuid4().hex[:8]}", password_hash="x", role="user")
    session.add(owner)
    await session.commit()
    project = Project(name=f"pv-project-{uuid.uuid4().hex[:8]}", owner_id=owner.id)
    session.add(project)
    await session.commit()
    task = Task(name="pv-task", project_id=project.id, owner_id=owner.id)
    session.add(task)
    await session.commit()

    image = Image.effect_noise((1200, 800), 64).convert("RGB")
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=92)
    original_bytes = buffer.getvalue()
    rel_path, sha256 = storage.save_image(original_bytes, "jpg")
    session.add(
        Asset(
            task_id=task.id,
            frame=0,
            name="0.jpg",
            rel_path=rel_path,
            sha256=sha256,
            size=len(original_bytes),
            width=1200,
            height=800,
            mime="image/jpeg",
        )
    )
    await session.commit()

    app = FastAPI()
    app.include_router(previews.router)

    async def _db() -> AsyncIterator[AsyncSession]:
        yield session

    async def _current() -> User:
        return owner

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_user] = _current

    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    )
    try:
        yield Harness(
            client=client,
            session=session,
            task=task,
            project=project,
            data_root=data_root,
            original_bytes=original_bytes,
            sha256=sha256,
        )
    finally:
        await client.aclose()


async def test_task_preview_returns_cached_thumbnail_with_cache_header(
    harness: Harness,
) -> None:
    response = await harness.client.get(f"/tasks/{harness.task.id}/preview")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("image/jpeg")
    assert response.headers["cache-control"] == "private, no-cache"
    etag = response.headers["etag"]
    assert etag
    assert response.headers["last-modified"]
    # 原图 1200×800 → 最长边 256 的缩略图，体积远小于原图
    thumb = Image.open(io.BytesIO(response.content))
    assert max(thumb.size) == 256
    assert thumb.size == (256, 171)
    assert len(response.content) < len(harness.original_bytes)

    cache_files = list((harness.data_root / "previews").rglob("*.jpg"))
    assert len(cache_files) == 1
    assert cache_files[0] == harness.data_root / "previews" / "task" / f"{harness.task.id}.jpg"
    mtime = cache_files[0].stat().st_mtime_ns

    # 条件请求：内容未变时返回 304，不重复传图
    not_modified = await harness.client.get(
        f"/tasks/{harness.task.id}/preview", headers={"If-None-Match": etag}
    )
    assert not_modified.status_code == 304, not_modified.text
    assert not_modified.content == b""
    assert not_modified.headers["cache-control"] == "private, no-cache"
    assert not_modified.headers["etag"] == etag

    # 第二次请求命中磁盘缓存：内容一致且不重新生成
    again = await harness.client.get(f"/tasks/{harness.task.id}/preview")
    assert again.status_code == 200
    assert again.content == response.content
    assert cache_files[0].stat().st_mtime_ns == mtime

    # 项目预览独立保存一份，不再与任务共享同一缩略图文件
    project_response = await harness.client.get(f"/projects/{harness.project.id}/preview")
    assert project_response.status_code == 200
    assert project_response.content == response.content
    assert len(list((harness.data_root / "previews").rglob("*.jpg"))) == 2
    assert (harness.data_root / "previews" / "project" / f"{harness.project.id}.jpg").is_file()


async def test_corrupt_image_preview_falls_back_to_original(harness: Harness) -> None:
    """坏图/无法生成缩略图时退回原图，不能把预览打成 500。"""
    session = harness.session
    bad_task = Task(name="pv-bad", project_id=harness.project.id)
    session.add(bad_task)
    await session.commit()
    bad_bytes = b"not-an-image"
    rel_path, sha256 = storage.save_image(bad_bytes, "jpg")
    session.add(
        Asset(
            task_id=bad_task.id,
            frame=0,
            name="0.jpg",
            rel_path=rel_path,
            sha256=sha256,
            mime="image/jpeg",
        )
    )
    await session.commit()

    response = await harness.client.get(f"/tasks/{bad_task.id}/preview")
    assert response.status_code == 200
    assert response.content == bad_bytes
    assert response.headers["cache-control"] == "private, no-cache"
    etag = response.headers["etag"]
    last_modified = response.headers["last-modified"]
    assert etag and last_modified
    assert list((harness.data_root / "previews").rglob("*.jpg")) == []

    # 退回原图分支同样支持条件请求：If-None-Match / If-Modified-Since 都返回 304
    by_etag = await harness.client.get(
        f"/tasks/{bad_task.id}/preview", headers={"If-None-Match": etag}
    )
    assert by_etag.status_code == 304, by_etag.text
    assert by_etag.content == b""
    assert by_etag.headers["cache-control"] == "private, no-cache"
    by_time = await harness.client.get(
        f"/tasks/{bad_task.id}/preview", headers={"If-Modified-Since": last_modified}
    )
    assert by_time.status_code == 304, by_time.text
