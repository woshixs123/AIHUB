"""第 3 批：模型权重与训练 run 目录脱钩的回归测试。

覆盖：
* detach-weights 的 dry-run 不改库、apply 后路径已改且源文件仍在、重跑无副作用；
* 源文件缺失标 skip-missing 并在汇总里列出；目标已存在且大小一致只改路径；
* 删训练 / 删模型的双向 409；
* reclaim 不误删 project_id=NULL 的 finished run 目录（超 TTL + apply=True）；
* 删项目后独占图片被回收、与他项目共享的图片保留。
"""

from __future__ import annotations

import os
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app import cli
from app.api.v1 import models_api, projects, trainings
from app.core.config import settings
from app.models import Asset, Model, Project, Task, TrainingRun, User
from app.services import reclaim, weights


@pytest.fixture
def roots(tmp_path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    data = tmp_path / "data"
    datasets = tmp_path / "datasets"
    runs = tmp_path / "runs"
    models = tmp_path / "models"
    covers = tmp_path / "covers"
    for path in (data, datasets, runs, models, covers):
        path.mkdir()
    (data / "images").mkdir()
    monkeypatch.setattr(settings, "data_root", str(data), raising=False)
    monkeypatch.setattr(settings, "datasets_root", str(datasets), raising=False)
    monkeypatch.setattr(settings, "training_root", str(runs), raising=False)
    monkeypatch.setattr(settings, "models_root", str(models), raising=False)
    monkeypatch.setattr(settings, "covers_root", str(covers), raising=False)
    return SimpleNamespace(
        data=data,
        datasets=datasets,
        runs=runs,
        models=models,
        covers=covers,
        images=data / "images",
        tmp=tmp_path,
    )


def _age(path: Path, hours: float) -> None:
    stamp = time.time() - hours * 3600
    os.utime(path, (stamp, stamp))


def _age_tree(root: Path, hours: float) -> None:
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            _age(Path(dirpath) / name, hours)
    _age(root, hours)


async def _make_run_and_model(
    session: AsyncSession,
    roots: SimpleNamespace,
    *,
    content: bytes = b"weights-bytes",
    create_source: bool = True,
    run_status: str = "finished",
) -> tuple[TrainingRun, Model, Path]:
    run = TrainingRun(name="detach-run", status=run_status, config={}, project_id=None)
    session.add(run)
    await session.commit()

    source = roots.runs / f"run_{run.id}" / "train" / "weights" / "best.pt"
    if create_source:
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_bytes(content)

    model = Model(
        name="detach-model",
        model_type="yolo",
        source="training",
        status="ready",
        training_run_id=run.id,
        weights_ref=str(source),
    )
    session.add(model)
    await session.commit()
    return run, model, source


# --------------------------------------------------------------------------- #
# detach-weights
# --------------------------------------------------------------------------- #


async def test_detach_dry_run_does_not_change_db_or_disk(
    db_session: AsyncSession, roots: SimpleNamespace
) -> None:
    run, model, source = await _make_run_and_model(db_session, roots)
    target = roots.models / f"run{run.id}_best.pt"

    summary = await weights.detach_weights(db_session, apply=False)

    assert [i.model_id for i in summary.items] == [model.id]
    item = summary.items[0]
    assert item.action == "copy"
    assert item.source_exists is True
    assert item.size == len(b"weights-bytes")
    assert item.target == target
    assert item.applied is False
    # dry-run：不改库、不写目标文件、源文件原样
    assert source.is_file()
    assert not target.exists()
    await db_session.refresh(model)
    assert model.weights_ref == str(source)


async def test_detach_apply_copies_updates_and_keeps_source_then_is_idempotent(
    db_session: AsyncSession, roots: SimpleNamespace
) -> None:
    run, model, source = await _make_run_and_model(db_session, roots, content=b"abc123")
    target = roots.models / f"run{run.id}_best.pt"

    summary = await weights.detach_weights(db_session, apply=True)

    assert summary.applied is True
    assert [i.action for i in summary.items] == ["copy"]
    assert summary.items[0].applied is True
    assert target.read_bytes() == b"abc123"
    assert source.is_file() and source.read_bytes() == b"abc123", "源文件必须保持不动"
    await db_session.refresh(model)
    assert model.weights_ref == str(target)
    # 没有留下临时文件
    assert sorted(p.name for p in roots.models.iterdir()) == [target.name]

    # 重跑：已经没有指向 run 目录的行，无任何副作用
    target_mtime = target.stat().st_mtime_ns
    again = await weights.detach_weights(db_session, apply=True)
    assert again.items == []
    assert target.stat().st_mtime_ns == target_mtime
    await db_session.refresh(model)
    assert model.weights_ref == str(target)


async def test_detach_apply_reuses_existing_target_with_same_size(
    db_session: AsyncSession, roots: SimpleNamespace
) -> None:
    run, model, source = await _make_run_and_model(db_session, roots, content=b"same-size")
    target = roots.models / f"run{run.id}_best.pt"
    target.write_bytes(b"same-size")
    old_mtime = target.stat().st_mtime_ns

    summary = await weights.detach_weights(db_session, apply=True)

    assert [i.action for i in summary.items] == ["update-path"]
    assert summary.items[0].applied is True
    assert target.stat().st_mtime_ns == old_mtime, "目标已存在且大小一致时不应重写"
    assert source.is_file()
    await db_session.refresh(model)
    assert model.weights_ref == str(target)


async def test_detach_missing_source_is_marked_skip_missing(
    db_session: AsyncSession, roots: SimpleNamespace
) -> None:
    run, model, source = await _make_run_and_model(
        db_session, roots, create_source=False
    )
    target = roots.models / f"run{run.id}_best.pt"

    summary = await weights.detach_weights(db_session, apply=True)

    assert len(summary.items) == 1
    item = summary.items[0]
    assert item.action == "skip-missing"
    assert item.source_exists is False
    assert item.size == 0
    assert item.applied is False
    assert [i.model_id for i in summary.missing] == [model.id]
    assert not target.exists()
    await db_session.refresh(model)
    assert model.weights_ref == str(source), "缺失时不能改库"


async def test_detach_conflicting_target_is_not_overwritten(
    db_session: AsyncSession, roots: SimpleNamespace
) -> None:
    run, model, source = await _make_run_and_model(db_session, roots, content=b"new-bytes")
    target = roots.models / f"run{run.id}_best.pt"
    target.write_bytes(b"different-size")

    summary = await weights.detach_weights(db_session, apply=True)

    assert [i.action for i in summary.items] == ["skip-conflict"]
    assert target.read_bytes() == b"different-size"
    await db_session.refresh(model)
    assert model.weights_ref == str(source)


async def test_cli_detach_prints_skip_missing(
    db_session: AsyncSession, roots: SimpleNamespace, monkeypatch, capsys
) -> None:
    _run, model, source = await _make_run_and_model(db_session, roots, create_source=False)

    @asynccontextmanager
    async def fake_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    monkeypatch.setattr(cli, "db_session", fake_session)
    summary = await cli._detach_weights_async(False)
    cli.print_detach_summary(summary, False)

    out = capsys.readouterr().out
    assert "skip-missing" in out
    assert str(source) in out
    assert "预览" in out
    assert "detach-weights --apply" in out
    assert len(summary.items) == 1
    assert model.id == summary.items[0].model_id


# --------------------------------------------------------------------------- #
# 双向 409
# --------------------------------------------------------------------------- #


async def test_delete_training_blocked_when_model_weights_in_run_dir(
    db_session: AsyncSession, roots: SimpleNamespace
) -> None:
    run, model, source = await _make_run_and_model(db_session, roots)
    run_dir = roots.runs / f"run_{run.id}"
    admin = User(username=f"w-admin-{uuid.uuid4().hex[:8]}", password_hash="x", role="superuser")

    with pytest.raises(HTTPException) as excinfo:
        await trainings.delete_training(run.id, db_session, admin)

    assert excinfo.value.status_code == 409
    assert model.name in excinfo.value.detail
    assert await db_session.get(TrainingRun, run.id) is not None
    assert await db_session.get(Model, model.id) is not None
    assert run_dir.is_dir() and source.is_file()


async def test_delete_model_blocked_when_training_references_same_weights(
    db_session: AsyncSession, roots: SimpleNamespace
) -> None:
    owner = User(username=f"w-owner-{uuid.uuid4().hex[:8]}", password_hash="x", role="user")
    db_session.add(owner)
    await db_session.flush()
    weights_path = roots.models / "shared.pt"
    weights_path.write_bytes(b"shared")
    run = TrainingRun(
        name="ref-run",
        status="finished",
        config={},
        project_id=None,
        owner_id=owner.id,
        weights_ref=str(weights_path),
    )
    db_session.add(run)
    await db_session.commit()
    model = Model(
        name="shared-model",
        model_type="yolo",
        source="import",
        status="ready",
        weights_ref=str(weights_path),
        owner_id=owner.id,
    )
    db_session.add(model)
    await db_session.commit()

    with pytest.raises(HTTPException) as excinfo:
        await models_api.delete_model(str(model.id), db_session, owner)

    assert excinfo.value.status_code == 409
    assert "训练记录" in excinfo.value.detail
    assert await db_session.get(Model, model.id) is not None
    assert weights_path.is_file()


# --------------------------------------------------------------------------- #
# reclaim / 图片 GC 回归
# --------------------------------------------------------------------------- #


async def test_reclaim_keeps_finished_run_dir_without_project_after_ttl(
    db_session: AsyncSession, roots: SimpleNamespace
) -> None:
    run = TrainingRun(name="orphan-project", status="finished", config={}, project_id=None)
    db_session.add(run)
    await db_session.commit()
    run_dir = roots.runs / f"run_{run.id}"
    run_dir.mkdir(parents=True)
    (run_dir / "best.pt").write_bytes(b"w")
    _age_tree(run_dir, 48)

    summary = await reclaim.run_reclaim(apply=True, session=db_session)

    assert summary.run_dirs == []
    assert run_dir.is_dir(), "有 training_runs 记录（即使 project_id 为空）就不能当孤儿删"


def _sha(index: int) -> str:
    return f"{index:064x}"


def _place_image(roots: SimpleNamespace, sha: str, *, age_hours: float = 2) -> Path:
    path = roots.images / sha[:2] / f"{sha}.jpg"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"img")
    _age(path, age_hours)
    return path


async def test_delete_project_gc_removes_exclusive_image_and_keeps_shared(
    db_session: AsyncSession, roots: SimpleNamespace
) -> None:
    owner = User(username=f"img-owner-{uuid.uuid4().hex[:8]}", password_hash="x", role="user")
    db_session.add(owner)
    await db_session.flush()
    project = Project(name="img-p", owner_id=owner.id)
    other = Project(name="img-other", owner_id=owner.id)
    db_session.add_all([project, other])
    await db_session.flush()
    task = Task(name="t", project_id=project.id, owner_id=owner.id, size=2, stop_frame=1)
    other_task = Task(name="t2", project_id=other.id, owner_id=owner.id, size=1, stop_frame=0)
    db_session.add_all([task, other_task])
    await db_session.flush()

    exclusive_sha, shared_sha = _sha(101), _sha(102)
    exclusive = _place_image(roots, exclusive_sha)
    shared = _place_image(roots, shared_sha)
    db_session.add_all(
        [
            Asset(task_id=task.id, frame=0, name="0.jpg", sha256=exclusive_sha),
            Asset(task_id=task.id, frame=1, name="1.jpg", sha256=shared_sha),
            Asset(task_id=other_task.id, frame=0, name="1.jpg", sha256=shared_sha),
        ]
    )
    await db_session.commit()

    await projects.delete_project(project.id, db_session, owner)
    db_session.expire_all()
    summary = await reclaim.run_reclaim(apply=True, session=db_session)

    assert summary.images, "独占图片应被回收"
    assert not exclusive.exists()
    assert shared.exists(), "仍被另一个项目的任务引用的共享图片必须保留"
