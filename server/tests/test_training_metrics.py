"""训练曲线（``GET /{id}/metrics``）与 ONNX 导出（``POST /{id}/export``）的契约。

曲线数据只有一个来源：ultralytics 写在运行目录里的 ``train/results.csv``。
``state.json`` 只保留最新一轮，画不出趋势。这里用两份「真的像 ultralytics 会写出来
的文件」来钉住解析口径：检测模型只有 ``(B)`` 列，分割模型同时有 ``(B)`` 和 ``(M)``。
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.api.deps import get_current_user
from app.api.v1 import trainings
from app.core.config import settings
from app.db.base import get_db
from app.models import Project, TrainingRun, User
from app.services import training

DETECT_CSV = """epoch,time,train/box_loss,train/cls_loss,train/dfl_loss,metrics/precision(B),metrics/recall(B),metrics/mAP50(B),metrics/mAP50-95(B)
1,12.1,1.512,2.005,1.101,0.62,0.51,0.553,0.312
2,24.5,1.201,1.402,0.980,0.71,0.63,0.641,0.402
3,36.9,1.002,1.101,0.902,0.78,0.70,0.712,0.471
"""

SEG_CSV = """   epoch,   time, train/box_loss, train/seg_loss, metrics/precision(B), metrics/precision(M), metrics/mAP50(B), metrics/mAP50(M)
1,10.0, 1.30, 2.10, 0.55, 0.58, 0.44, 0.47
2,20.0, 1.10, 1.80, 0.66, 0.69, 0.55, 0.58
"""


@dataclass
class Harness:
    client: httpx.AsyncClient
    app: FastAPI
    session: AsyncSession
    user: User
    project: Project
    training_root: Path

    def run(self, run_id: int = 1, **kwargs) -> TrainingRun:
        return TrainingRun(id=run_id, name="run", config={}, **kwargs)

    def write_csv(self, text: str, run_id: int = 1) -> Path:
        path = self.training_root / f"run_{run_id}" / "train" / "results.csv"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def write_state(self, payload: str, run_id: int = 1) -> Path:
        path = self.training_root / f"run_{run_id}" / "state.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(payload, encoding="utf-8")
        return path


@pytest.fixture
async def harness(tmp_path, monkeypatch, db_session: AsyncSession) -> AsyncIterator[Harness]:
    training_root = tmp_path / "runs"
    training_root.mkdir()
    monkeypatch.setattr(settings, "training_root", str(training_root), raising=False)
    lease_engine = create_async_engine(settings.database_url, poolclass=NullPool)
    monkeypatch.setattr(
        trainings,
        "async_session_factory",
        async_sessionmaker(lease_engine, expire_on_commit=False, class_=AsyncSession),
    )

    user = User(username=f"trainer-{uuid.uuid4().hex[:8]}", password_hash="x", role="user")
    db_session.add(user)
    await db_session.commit()
    project = Project(name=f"p-{uuid.uuid4().hex[:6]}", owner_id=user.id)
    db_session.add(project)
    await db_session.commit()

    app = FastAPI()
    app.include_router(trainings.router)

    async def _db() -> AsyncIterator[AsyncSession]:
        yield db_session

    async def _current() -> User:
        return user

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_user] = _current

    harness = Harness(
        client=httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test"),
        app=app,
        session=db_session,
        user=user,
        project=project,
        training_root=training_root,
    )
    try:
        yield harness
    finally:
        await harness.client.aclose()
        await lease_engine.dispose()


# --------------------------------------------------------------------------- #
# 曲线
# --------------------------------------------------------------------------- #


def test_read_metrics_from_detect_csv(harness: Harness):
    harness.write_csv(DETECT_CSV)

    data = training.read_metrics(harness.run())

    assert data["source"] == "csv"
    assert data["epochs"] == [1, 2, 3]
    assert data["series"]["mAP50"] == [0.553, 0.641, 0.712]
    assert data["series"]["mAP50-95"] == [0.312, 0.402, 0.471]
    assert data["series"]["box_loss"] == [1.512, 1.201, 1.002]
    assert data["series"]["precision"] == [0.62, 0.71, 0.78]


def test_read_metrics_prefers_mask_and_keeps_box_columns(harness: Harness):
    # 分割模型的 CSV 表头带前导空格，且只有 (M) 没有 (B) 的段是常见的
    harness.write_csv(SEG_CSV)

    data = training.read_metrics(harness.run())

    assert data["epochs"] == [1, 2]
    assert data["series"]["box_mAP50"] == [0.44, 0.55]
    assert data["series"]["mAP50"] == [0.47, 0.58]
    assert data["series"]["precision"] == [0.58, 0.69]
    assert data["series"]["seg_loss"] == [2.1, 1.8]


def test_read_metrics_hides_nan_values(harness: Harness):
    harness.write_csv(
        "epoch,train/box_loss,metrics/mAP50(B)\n1,nan,\n2,1.0,0.5\n"
    )

    data = training.read_metrics(harness.run())

    assert data["series"]["box_loss"] == [None, 1.0]
    assert data["series"]["mAP50"] == [None, 0.5]


def test_read_metrics_falls_back_to_state_json(harness: Harness):
    harness.write_state(
        '{"status":"running","epoch":4,"epochs":10,"metrics":{"mAP50":0.33,"box_loss":1.2}}'
    )

    data = training.read_metrics(harness.run())

    assert data["source"] == "state"
    assert data["epochs"] == [4]
    assert data["series"]["mAP50"] == [0.33]
    assert data["series"]["mAP50-95"] == [None]


async def test_metrics_endpoint_requires_visible_run(harness: Harness):
    harness.write_csv(DETECT_CSV)

    response = await harness.client.get("/trainings/999999/metrics")

    assert response.status_code == 404


async def test_metrics_endpoint_returns_series(harness: Harness):
    run = TrainingRun(
        name="visible", project_id=harness.project.id, owner_id=harness.user.id,
        status="finished", config={"epochs": 3},
    )
    harness.session.add(run)
    await harness.session.commit()
    harness.write_csv(DETECT_CSV, run.id)

    response = await harness.client.get(f"/trainings/{run.id}/metrics")

    assert response.status_code == 200
    body = response.json()
    assert body["epochs"] == [1, 2, 3]
    assert body["series"]["mAP50"][-1] == 0.712
    assert body["epochs_total"] == 3


# --------------------------------------------------------------------------- #
# ONNX 导出
# --------------------------------------------------------------------------- #


def test_export_rejects_missing_weights(harness: Harness):
    with pytest.raises(training.TrainingError) as exc:
        training.export_onnx(harness.run())

    assert exc.value.key == "training.no_weights"


def test_export_is_idempotent_when_onnx_exists(harness: Harness, monkeypatch):
    target = training.onnx_path(harness.run())
    target.parent.mkdir(parents=True)
    target.write_bytes(b"onnx-bytes")

    def _boom(*args, **kwargs):
        raise AssertionError("已经导出过就不该再跑一次 ultralytics")

    monkeypatch.setattr("app.services.training.best_weights", lambda run: Path("ignored.pt"))
    monkeypatch.setitem(__import__("sys").modules, "ultralytics", _boom)

    assert training.export_onnx(harness.run()) == target


async def test_export_endpoint_only_allows_onnx(harness: Harness):
    run = TrainingRun(
        name="visible", project_id=harness.project.id, owner_id=harness.user.id, status="finished",
    )
    harness.session.add(run)
    await harness.session.commit()

    response = await harness.client.post(f"/trainings/{run.id}/export?format=torchscript")

    assert response.status_code == 400
    assert response.json()["detail"] == "只支持导出 onnx 格式"


async def test_download_onnx_exports_when_missing(harness: Harness, monkeypatch):
    run = TrainingRun(
        name="visible", project_id=harness.project.id, owner_id=harness.user.id, status="finished",
    )
    harness.session.add(run)
    await harness.session.commit()

    def _fake_export(run_obj: TrainingRun) -> Path:
        path = training.onnx_path(run_obj)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"created-on-demand")
        return path

    monkeypatch.setattr(trainings.training, "export_onnx", _fake_export)
    response = await harness.client.get(f"/trainings/{run.id}/onnx")

    assert response.status_code == 200
    assert response.content == b"created-on-demand"
    await harness.session.refresh(run)
    assert run.onnx_status == "ready"


async def test_download_onnx_failure_is_recorded_and_returned(harness: Harness, monkeypatch):
    run = TrainingRun(
        name="visible", project_id=harness.project.id, owner_id=harness.user.id, status="finished",
    )
    harness.session.add(run)
    await harness.session.commit()

    def _fail(_run: TrainingRun) -> Path:
        raise training.TrainingError("training.onnx_failed", error="test export failure")

    monkeypatch.setattr(trainings.training, "export_onnx", _fail)
    response = await harness.client.get(f"/trainings/{run.id}/onnx")

    assert response.status_code == 400
    assert "test export failure" in response.json()["detail"]
    await harness.session.refresh(run)
    assert run.onnx_status == "failed"


async def test_export_then_download(harness: Harness, monkeypatch):
    run = TrainingRun(
        name="visible", project_id=harness.project.id, owner_id=harness.user.id,
        status="finished", config={"imgsz": 640},
    )
    harness.session.add(run)
    await harness.session.commit()

    def _fake_export(run_obj: TrainingRun) -> Path:
        path = training.onnx_path(run_obj)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fake-onnx")
        return path

    monkeypatch.setattr(trainings.training, "export_onnx", _fake_export)

    exported = await harness.client.post(f"/trainings/{run.id}/export?format=onnx")
    assert exported.status_code == 200
    assert exported.json()["size_bytes"] == 9

    downloaded = await harness.client.get(f"/trainings/{run.id}/onnx")
    assert downloaded.status_code == 200
    assert downloaded.content == b"fake-onnx"


async def test_automatic_onnx_failure_is_not_retried_until_requested(harness: Harness, monkeypatch):
    run = TrainingRun(
        name="visible", project_id=harness.project.id, owner_id=harness.user.id,
        status="finished", config={"imgsz": 640},
    )
    harness.session.add(run)
    await harness.session.commit()
    attempts = 0

    def _fail(_run: TrainingRun) -> Path:
        nonlocal attempts
        attempts += 1
        raise training.TrainingError("training.onnx_failed", error="test export failure")

    monkeypatch.setattr(training, "export_onnx", _fail)

    with pytest.raises(training.TrainingError):
        await training.export_onnx_async(harness.session, run)
    await harness.session.refresh(run)
    assert run.onnx_status == "failed"
    assert await training.export_onnx_async(harness.session, run) is None
    assert attempts == 1

    with pytest.raises(training.TrainingError):
        await training.export_onnx_async(harness.session, run, allow_retry_failed=True)
    assert attempts == 2
