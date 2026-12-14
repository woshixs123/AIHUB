"""模型删除（``DELETE /api/models/{id}``）的契约测试。

对齐的上游参考：CVAT 的模型来自 serverless 函数，**没有删除入口**（``cvat-ui/src/
components/models-page`` 里只有样式残留 ``cvat-models-item-card-removed``），
所以删除语义由本项目定义：

* 系统自带模型（``models.source == 'builtin'``）→ 403
* 别人的模型 → 403
* 被运行中的训练 / 自动标注引用 → 409
* 其余 → 204，并把权重与封面文件从磁盘上清掉

另外覆盖「封面写接口已删除」（PUT / DELETE ``/models/{id}/cover`` 只应留下 405），
以及 ``_model_json`` / ``function`` 两个序列化出口都带 ``is_system``。
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.api.v1 import models_api
from app.core.config import settings
from app.db.base import get_db
from app.models import Model, Request, TrainingRun, User
from app.services.inference import function_id

# --------------------------------------------------------------------------- #
# 纯函数层
# --------------------------------------------------------------------------- #


def test_is_system_only_for_builtin_source():
    assert models_api._is_system(Model(source="builtin", name="sam"))
    assert not models_api._is_system(Model(source="import", name="yolo"))
    assert not models_api._is_system(Model(source="training", name="run"))
    # 空 source 不应被当成系统模型（宁可允许删，也不要误拦用户的模型）
    assert not models_api._is_system(Model(source="", name="broken"))


def test_model_json_exposes_is_system_flag():
    system = models_api._model_json(Model(id=1, name="sam", source="builtin"))
    user = models_api._model_json(Model(id=2, name="yolo", source="import", owner_id=7))
    assert system["is_system"] is True
    assert user["is_system"] is False


# --------------------------------------------------------------------------- #
# HTTP 层
# --------------------------------------------------------------------------- #


@dataclass
class Harness:
    client: httpx.AsyncClient
    app: FastAPI
    session: AsyncSession
    users: dict[str, User]
    models_root: Path
    covers_root: Path

    def as_user(self, name: str) -> None:
        user = self.users[name]

        async def _current() -> User:
            return user

        self.app.dependency_overrides[get_current_user] = _current

    def weights(self, name: str = "demo.pt") -> Path:
        path = self.models_root / name
        path.write_bytes(b"fake-weights")
        return path

    def cover(self, model_id: int, suffix: str = ".png") -> Path:
        path = self.covers_root / f"{model_id}{suffix}"
        path.write_bytes(b"\x89PNG\r\n\x1a\n")
        return path

    async def add_model(self, **kwargs) -> Model:
        model = Model(**kwargs)
        self.session.add(model)
        await self.session.commit()
        return model


@pytest.fixture
async def harness(tmp_path, monkeypatch, db_session: AsyncSession) -> AsyncIterator[Harness]:
    models_root = tmp_path / "models"
    covers_root = tmp_path / "covers"
    builtin_root = tmp_path / "builtin_models"
    models_root.mkdir()
    covers_root.mkdir()
    builtin_root.mkdir()
    monkeypatch.setattr(settings, "models_root", str(models_root), raising=False)
    monkeypatch.setattr(settings, "covers_root", str(covers_root), raising=False)
    # 内置目录必须指到空的临时目录：开发机上 server/builtin_models 里真有
    # sam2.1_t.webp，不隔离会污染「没有封面 → 204」这类断言
    monkeypatch.setattr(settings, "builtin_models_root", str(builtin_root), raising=False)
    session = db_session

    owner = User(username=f"owner-{uuid.uuid4().hex[:8]}", password_hash="x", role="user")
    stranger = User(username=f"stranger-{uuid.uuid4().hex[:8]}", password_hash="x", role="user")
    admin = User(username=f"admin-{uuid.uuid4().hex[:8]}", password_hash="x", role="superuser")
    session.add_all([owner, stranger, admin])
    await session.commit()

    app = FastAPI()
    app.include_router(models_api.router)

    async def _db() -> AsyncIterator[AsyncSession]:
        yield session

    app.dependency_overrides[get_db] = _db

    harness = Harness(
        client=httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test"),
        app=app,
        session=session,
        users={"owner": owner, "stranger": stranger, "admin": admin},
        models_root=models_root,
        covers_root=covers_root,
    )
    harness.as_user("owner")
    try:
        yield harness
    finally:
        await harness.client.aclose()


async def test_owner_can_delete_own_model_and_files_are_removed(harness: Harness):
    owner = harness.users["owner"]
    weights = harness.weights("mine.pt")
    model = await harness.add_model(
        name="mine", source="import", model_type="yolo", weights_ref=str(weights), owner_id=owner.id
    )
    model.cover = f"{model.id}.png"
    await harness.session.commit()
    cover = harness.cover(model.id)

    response = await harness.client.delete(f"/models/{model.id}")

    assert response.status_code == 204
    assert await harness.session.get(Model, model.id) is None
    assert not weights.exists()
    assert not cover.exists()


async def test_delete_accepts_function_id(harness: Harness):
    owner = harness.users["owner"]
    model = await harness.add_model(
        name="by-fun", source="import", model_type="yolo", owner_id=owner.id
    )

    response = await harness.client.delete(f"/models/{function_id(model)}")

    assert response.status_code == 204
    assert await harness.session.get(Model, model.id) is None


async def test_system_model_cannot_be_deleted(harness: Harness):
    model = await harness.add_model(
        name="Segment Anything 2.0", source="builtin", model_type="sam", kind="interactor",
        weights_ref=str(harness.weights("sam2.1_t.pt")), owner_id=None,
    )

    response = await harness.client.delete(f"/models/{model.id}")

    assert response.status_code == 403
    assert response.json()["detail"] == "系统自带模型不可删除"
    assert await harness.session.get(Model, model.id) is not None


async def test_superuser_cannot_delete_system_model_either(harness: Harness):
    model = await harness.add_model(
        name="Segment Anything 2.0", source="builtin", model_type="sam", owner_id=None
    )
    harness.as_user("admin")

    response = await harness.client.delete(f"/models/{model.id}")

    assert response.status_code == 403
    assert await harness.session.get(Model, model.id) is not None


async def test_deleting_someone_elses_model_is_403_not_404(harness: Harness):
    model = await harness.add_model(
        name="theirs", source="import", model_type="yolo",
        weights_ref=str(harness.weights("theirs.pt")), owner_id=harness.users["stranger"].id,
    )
    harness.as_user("owner")

    response = await harness.client.delete(f"/models/{model.id}")

    assert response.status_code == 403
    assert await harness.session.get(Model, model.id) is not None


async def test_superuser_can_delete_other_users_model(harness: Harness):
    model = await harness.add_model(
        name="theirs", source="training", model_type="yolo", owner_id=harness.users["stranger"].id
    )
    harness.as_user("admin")

    response = await harness.client.delete(f"/models/{model.id}")

    assert response.status_code == 204


async def test_missing_model_is_404(harness: Harness):
    response = await harness.client.delete("/models/999999999")
    assert response.status_code == 404


async def test_model_used_by_running_training_is_409(harness: Harness):
    owner = harness.users["owner"]
    run = TrainingRun(name="t", status="running", project_id=None, owner_id=owner.id)
    harness.session.add(run)
    await harness.session.commit()
    model = await harness.add_model(
        name="product", source="training", model_type="yolo",
        training_run_id=run.id, owner_id=owner.id,
    )

    response = await harness.client.delete(f"/models/{model.id}")

    assert response.status_code == 409
    assert "训练" in response.json()["detail"]
    assert await harness.session.get(Model, model.id) is not None


async def test_model_used_as_training_base_is_409(harness: Harness):
    owner = harness.users["owner"]
    weights = harness.weights("base.pt")
    run = TrainingRun(
        name="child", status="queued", project_id=None, owner_id=owner.id,
        base_model=str(weights),
    )
    harness.session.add(run)
    await harness.session.commit()
    model = await harness.add_model(
        name="base", source="import", model_type="yolo",
        weights_ref=str(weights), owner_id=owner.id,
    )

    response = await harness.client.delete(f"/models/{model.id}")

    assert response.status_code == 409
    assert await harness.session.get(Model, model.id) is not None


async def test_model_used_by_running_inference_is_409(harness: Harness):
    owner = harness.users["owner"]
    model = await harness.add_model(
        name="for-inference", source="import", model_type="yolo", owner_id=owner.id
    )
    harness.session.add(Request(
        owner_id=owner.id,
        action="autoannotate",
        target_type="task",
        target_id=1,
        subresource="annotations",
        status="started",
        output_path=function_id(model),
    ))
    await harness.session.commit()

    response = await harness.client.delete(f"/models/{model.id}")

    assert response.status_code == 409
    assert "自动标注" in response.json()["detail"]
    assert await harness.session.get(Model, model.id) is not None


async def test_finished_training_does_not_block_deletion(harness: Harness):
    owner = harness.users["owner"]
    run = TrainingRun(name="done", status="finished", project_id=None, owner_id=owner.id)
    harness.session.add(run)
    await harness.session.commit()
    model = await harness.add_model(
        name="done-product", source="training", model_type="yolo",
        training_run_id=run.id, owner_id=owner.id,
    )

    response = await harness.client.delete(f"/models/{model.id}")

    assert response.status_code == 204


async def test_cover_write_endpoints_are_gone(harness: Harness):
    """封面只在创建时上传；PUT / DELETE cover 已按阶段 4 要求摘除（前端无引用）。"""
    owner = harness.users["owner"]
    model = await harness.add_model(
        name="coverless", source="import", model_type="yolo", owner_id=owner.id
    )

    put = await harness.client.put(f"/models/{model.id}/cover")
    delete = await harness.client.delete(f"/models/{model.id}/cover")

    assert put.status_code in (404, 405)
    assert delete.status_code in (404, 405)
