"""训练完成后的登记行为：只记权重路径，不往 models 表写记录。

背景：作业数量远多于「想部署的模型」。早先 `sync_run` 在训练完成时自动
`db.add(Model(source="training", ...))`，结果是每跑一次训练，模型页就多一张卡片，
几十上百次之后模型页变成训练历史列表，真正的模型（SAM 2、人工导入的权重）被挤到后面。
现在改为：训练页自己管权重（下载 pt / 导出 onnx），要用就手动「导入模型」。
"""

from __future__ import annotations

import json

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models import Model, TrainingRun
from app.services import training


@pytest.fixture
def training_root(tmp_path, monkeypatch: pytest.MonkeyPatch):
    """把训练产物目录指到临时目录，避免碰真实的 server/data/runs。"""
    monkeypatch.setattr(settings, "training_root", str(tmp_path))
    return tmp_path


def _finish_state(run_id: int, root, *, weights: str = "") -> None:
    run_path = root / f"run_{run_id}"
    run_path.mkdir(parents=True, exist_ok=True)
    (run_path / "state.json").write_text(
        json.dumps(
            {
                "status": "finished",
                "progress": 1.0,
                "epoch": 50,
                "epochs": 50,
                "metrics": {"mAP50": 0.82},
                "message": "训练完成",
                "weights": weights,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


async def test_finished_training_does_not_register_model(
    db_session: AsyncSession, training_root
) -> None:
    run = TrainingRun(name="no-register", status="running", project_id=None)
    db_session.add(run)
    await db_session.flush()

    weights = training_root / f"run_{run.id}" / "best.pt"
    weights.parent.mkdir(parents=True, exist_ok=True)
    weights.write_bytes(b"fake-weights")
    _finish_state(run.id, training_root, weights=str(weights))

    await training.sync_run(db_session, run)

    assert run.status == "finished"
    assert run.weights_ref == str(weights)  # 下载 /api/trainings/{id}/weights 仍靠它
    rows = list(
        await db_session.scalars(select(Model).where(Model.training_run_id == run.id))
    )
    assert rows == []


async def test_repeated_sync_does_not_create_models(
    db_session: AsyncSession, training_root
) -> None:
    """训练状态刷新是高频路径（列表页每 3 秒轮询），跑多少次都不该落模型记录。"""
    run = TrainingRun(name="poll", status="running", project_id=None)
    db_session.add(run)
    await db_session.flush()

    weights = training_root / f"run_{run.id}" / "best.pt"
    weights.parent.mkdir(parents=True, exist_ok=True)
    weights.write_bytes(b"fake-weights")
    _finish_state(run.id, training_root, weights=str(weights))

    before = await db_session.scalar(select(Model.id).limit(1))
    await training.sync_run(db_session, run)
    await training.sync_run(db_session, run)  # 第二次进来 status 已是 finished，直接返回

    assert await db_session.scalar(select(Model.id).limit(1)) == before
