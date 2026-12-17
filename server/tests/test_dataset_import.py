"""项目导入应跳过损坏的图片，整包失败时只保留失败记录。"""

import uuid
import zipfile
from io import BytesIO

import httpx
import pytest
from fastapi import FastAPI
from PIL import Image
from sqlalchemy import select

from app.api.deps import get_current_user
from app.api.v1 import datasets
from app.core.config import settings
from app.db.base import get_db
from app.models import Asset, Label, Project, Request, Task, User


@pytest.mark.parametrize("include_valid", [True, False])
async def test_import_truncated_image(db_session, tmp_path, monkeypatch, include_valid):
    monkeypatch.setattr(settings, "data_root", tmp_path)
    monkeypatch.setattr(datasets, "IMPORT_TMP", tmp_path / "imports")
    owner = User(username=f"import-{uuid.uuid4().hex[:10]}", password_hash="x", role="user")
    db_session.add(owner)
    await db_session.flush()
    project = Project(name="test-import", owner_id=owner.id)
    db_session.add(project)
    await db_session.commit()

    app = FastAPI()
    app.include_router(datasets.router)
    app.dependency_overrides[get_current_user] = lambda: owner
    app.dependency_overrides[get_db] = lambda: db_session
    image = BytesIO()
    Image.new("RGB", (64, 64), "red").save(image, "BMP")
    raw = image.getvalue()
    truncated = raw[:128]
    with Image.open(BytesIO(truncated)) as header:
        assert header.size == (64, 64)
    archive = BytesIO()
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("classes.txt", "car\n")
        zf.writestr("images/train/broken.bmp", truncated)
        if include_valid:
            zf.writestr("images/train/good.bmp", raw)
            zf.writestr("labels/train/good.txt", "0 0.5 0.5 0.5 0.5\n")

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            f"/projects/{project.id}/dataset", files={"file": ("set.zip", archive.getvalue())}
        )
    assert response.status_code == (202 if include_valid else 400), response.text
    record = (await db_session.scalars(select(Request).where(Request.owner_id == owner.id))).one()
    assert record.action == "import"
    assert not list((tmp_path / "imports").glob("*.zip"))
    if include_valid:
        body = response.json()
        assert record.status == "finished"
        assert "images/train/broken.bmp" in record.message
        assert body["size"] == body["shapes"] == 1
        assert "images/train/broken.bmp" in body["skipped"][0]
        asset = (await db_session.scalars(select(Asset).where(Asset.task_id == body["task_id"]))).one()
        assert (asset.frame, asset.name) == (0, "good.bmp")
    else:
        assert record.status == "failed"
        assert "images/train/broken.bmp" in response.json()["detail"]
        assert "images/train/broken.bmp" in record.message
        assert await db_session.scalar(select(Task).where(Task.project_id == project.id)) is None
        assert await db_session.scalar(select(Label).where(Label.project_id == project.id)) is None
