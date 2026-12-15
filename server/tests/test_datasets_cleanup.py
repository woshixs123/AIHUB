"""第 4 批：datasets 联动清理 + 孤儿 datasets 行扫描的回归测试。

覆盖：
* 删项目 / 删任务时先删导出目录（走 reclaim.remove_dir 安全校验）再删 datasets 行；
* 数据集仍被 training_runs.dataset_id 引用时跳过并记 warning；
* 导出目录越界 / 符号链接被拒（保留数据集行与目录内容）；
* aihub prune 的孤儿 datasets 行扫描 dry-run 与 apply、被训练引用时跳过、越界拒绝；
* CLI prune 能打印孤儿 datasets 清单。
"""

from __future__ import annotations

import logging
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1 import projects, tasks
from app.core.config import settings
from app.models import Dataset, Project, Task, TrainingRun, User
from app.services import reclaim


@pytest.fixture
def roots(tmp_path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    data = tmp_path / "data"
    datasets = tmp_path / "datasets"
    runs = tmp_path / "runs"
    for path in (data, datasets, runs):
        path.mkdir()
    (data / "images").mkdir()
    monkeypatch.setattr(settings, "data_root", str(data), raising=False)
    monkeypatch.setattr(settings, "datasets_root", str(datasets), raising=False)
    monkeypatch.setattr(settings, "training_root", str(runs), raising=False)
    return SimpleNamespace(data=data, datasets=datasets, runs=runs, tmp=tmp_path)


def make_export(roots: SimpleNamespace, name: str) -> Path:
    directory = roots.datasets / name
    (directory / "images" / "train").mkdir(parents=True)
    (directory / "labels" / "train").mkdir(parents=True)
    (directory / "images" / "train" / "0.jpg").write_bytes(b"x" * 256)
    (directory / "labels" / "train" / "0.txt").write_text("0 0.5 0.5 0.1 0.1\n", encoding="utf-8")
    (directory / "manifest.json").write_text('{"frames": []}', encoding="utf-8")
    return directory


async def _owner(session: AsyncSession) -> User:
    user = User(username=f"ds-owner-{uuid.uuid4().hex[:8]}", password_hash="x", role="user")
    session.add(user)
    await session.flush()
    return user


async def _dataset(
    session: AsyncSession,
    *,
    source_type: str,
    source_id: int,
    export_dir: Path | str,
    name: str = "ds.zip",
) -> Dataset:
    dataset = Dataset(
        name=name,
        source_type=source_type,
        source_id=source_id,
        export_dir=str(export_dir),
        status="finished",
    )
    session.add(dataset)
    await session.commit()
    return dataset


# --------------------------------------------------------------------------- #
# 联动清理
# --------------------------------------------------------------------------- #


async def test_delete_project_removes_project_and_task_datasets(
    db_session: AsyncSession, roots: SimpleNamespace
) -> None:
    owner = await _owner(db_session)
    project = Project(name="ds-project", owner_id=owner.id)
    db_session.add(project)
    await db_session.flush()
    task = Task(name="t", project_id=project.id, owner_id=owner.id, size=1, stop_frame=0)
    db_session.add(task)
    await db_session.flush()

    project_dir = make_export(roots, "yolo_project_9_20260101T000000Z")
    task_dir = make_export(roots, "yolo_task_9_20260101T000000Z")
    ds_project = await _dataset(
        db_session, source_type="project", source_id=project.id, export_dir=project_dir
    )
    ds_task = await _dataset(
        db_session, source_type="task", source_id=task.id, export_dir=task_dir
    )

    project_id = project.id
    ds_project_id, ds_task_id = ds_project.id, ds_task.id
    await projects.delete_project(project_id, db_session, owner)
    db_session.expire_all()

    assert not project_dir.exists()
    assert not task_dir.exists()
    assert await db_session.scalar(select(Dataset.id).where(Dataset.id == ds_project_id)) is None
    assert await db_session.scalar(select(Dataset.id).where(Dataset.id == ds_task_id)) is None
    assert await db_session.scalar(select(Project.id).where(Project.id == project_id)) is None


async def test_delete_task_removes_dataset_dir_and_row(
    db_session: AsyncSession, roots: SimpleNamespace
) -> None:
    owner = await _owner(db_session)
    task = Task(name="solo", project_id=None, owner_id=owner.id, size=1, stop_frame=0)
    db_session.add(task)
    await db_session.flush()
    export = make_export(roots, "yolo_task_11_20260101T000000Z")
    dataset = await _dataset(
        db_session, source_type="task", source_id=task.id, export_dir=export
    )

    task_id, dataset_id = task.id, dataset.id
    await tasks.delete_task(task_id, db_session, owner)
    db_session.expire_all()

    assert not export.exists()
    assert await db_session.scalar(select(Dataset.id).where(Dataset.id == dataset_id)) is None


async def test_delete_project_skips_dataset_referenced_by_training(
    db_session: AsyncSession, roots: SimpleNamespace, caplog
) -> None:
    owner = await _owner(db_session)
    project = Project(name="ds-ref", owner_id=owner.id)
    db_session.add(project)
    await db_session.flush()
    export = make_export(roots, "yolo_project_12_20260101T000000Z")
    dataset = await _dataset(
        db_session, source_type="project", source_id=project.id, export_dir=export
    )
    run = TrainingRun(
        name="used", status="finished", project_id=project.id, dataset_id=dataset.id, config={}
    )
    db_session.add(run)
    await db_session.commit()
    project_id, dataset_id = project.id, dataset.id

    with caplog.at_level(logging.WARNING, logger=reclaim.__name__):
        await projects.delete_project(project_id, db_session, owner)
    db_session.expire_all()

    # 项目删掉了，但被训练引用的数据集行与导出目录必须保留，并记 warning
    assert export.exists()
    kept = await db_session.scalar(select(Dataset.id).where(Dataset.id == dataset_id))
    assert kept == dataset_id
    assert any("仍被训练" in r.getMessage() for r in caplog.records)


async def test_delete_task_skips_dataset_referenced_by_training(
    db_session: AsyncSession, roots: SimpleNamespace, caplog
) -> None:
    owner = await _owner(db_session)
    task = Task(name="ref-task", project_id=None, owner_id=owner.id, size=1, stop_frame=0)
    db_session.add(task)
    await db_session.flush()
    export = make_export(roots, "yolo_task_13_20260101T000000Z")
    dataset = await _dataset(
        db_session, source_type="task", source_id=task.id, export_dir=export
    )
    db_session.add(
        TrainingRun(
            name="used-task", status="finished", project_id=None,
            dataset_id=dataset.id, config={},
        )
    )
    await db_session.commit()
    task_id, dataset_id = task.id, dataset.id

    with caplog.at_level(logging.WARNING, logger=reclaim.__name__):
        await tasks.delete_task(task_id, db_session, owner)
    db_session.expire_all()

    assert export.exists()
    assert await db_session.scalar(select(Dataset.id).where(Dataset.id == dataset_id)) == dataset_id
    assert any("仍被训练" in r.getMessage() for r in caplog.records)


# --------------------------------------------------------------------------- #
# 路径安全：越界 / 符号链接被拒
# --------------------------------------------------------------------------- #


async def test_delete_project_refuses_export_dir_outside_root(
    db_session: AsyncSession, roots: SimpleNamespace, caplog
) -> None:
    owner = await _owner(db_session)
    project = Project(name="outside", owner_id=owner.id)
    db_session.add(project)
    await db_session.flush()
    victim = roots.tmp / "victim"
    victim.mkdir()
    (victim / "keep.txt").write_text("keep", encoding="utf-8")
    dataset = await _dataset(
        db_session, source_type="project", source_id=project.id, export_dir=victim
    )
    project_id, dataset_id = project.id, dataset.id

    with caplog.at_level(logging.WARNING, logger=reclaim.__name__):
        await projects.delete_project(project_id, db_session, owner)
    db_session.expire_all()

    assert (victim / "keep.txt").is_file()
    assert await db_session.scalar(select(Dataset.id).where(Dataset.id == dataset_id)) == dataset_id
    assert any("越界" in r.getMessage() or "符号链接" in r.getMessage() for r in caplog.records)


async def test_delete_task_refuses_symlink_export_dir(
    db_session: AsyncSession, roots: SimpleNamespace, caplog
) -> None:
    owner = await _owner(db_session)
    task = Task(name="link-task", project_id=None, owner_id=owner.id, size=1, stop_frame=0)
    db_session.add(task)
    await db_session.flush()
    target = roots.datasets / "real-target"
    target.mkdir()
    (target / "keep.txt").write_text("keep", encoding="utf-8")
    link = roots.datasets / "link-export"
    try:
        link.symlink_to(target, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("当前平台不允许创建目录符号链接")
    dataset = await _dataset(
        db_session, source_type="task", source_id=task.id, export_dir=link
    )
    task_id, dataset_id = task.id, dataset.id

    with caplog.at_level(logging.WARNING, logger=reclaim.__name__):
        await tasks.delete_task(task_id, db_session, owner)
    db_session.expire_all()

    assert (target / "keep.txt").is_file()
    assert link.is_symlink()
    assert await db_session.scalar(select(Dataset.id).where(Dataset.id == dataset_id)) == dataset_id
    assert any("越界" in r.getMessage() or "符号链接" in r.getMessage() for r in caplog.records)


# --------------------------------------------------------------------------- #
# prune 的孤儿 datasets 行扫描
# --------------------------------------------------------------------------- #


async def test_prune_orphan_dataset_dry_run_then_apply(
    db_session: AsyncSession, roots: SimpleNamespace
) -> None:
    export = make_export(roots, "yolo_project_999999_20260101T000000Z")
    dataset = await _dataset(
        db_session, source_type="project", source_id=999999, export_dir=export, name="orphan.zip"
    )

    dataset_id = dataset.id
    dry = await reclaim.run_reclaim(apply=False, session=db_session)
    items = [i for i in dry.datasets if i.dataset_id == dataset_id]
    assert len(items) == 1
    item = items[0]
    assert item.path == export.resolve()
    assert item.size > 0
    assert item.deleted is False
    assert "项目已不存在" in item.note
    assert export.exists()
    assert await db_session.scalar(select(Dataset.id).where(Dataset.id == dataset_id)) == dataset_id
    assert dry.applied is False

    applied = await reclaim.run_reclaim(apply=True, session=db_session)
    applied_items = [i for i in applied.datasets if i.dataset_id == dataset_id]
    assert len(applied_items) == 1
    assert applied_items[0].deleted is True
    assert not export.exists()
    db_session.expire_all()
    assert await db_session.scalar(select(Dataset.id).where(Dataset.id == dataset_id)) is None


async def test_prune_skips_orphan_dataset_referenced_by_training(
    db_session: AsyncSession, roots: SimpleNamespace, caplog
) -> None:
    export = make_export(roots, "yolo_project_888888_20260101T000000Z")
    dataset = await _dataset(
        db_session, source_type="project", source_id=888888, export_dir=export
    )
    db_session.add(
        TrainingRun(
            name="still-used", status="finished", project_id=None,
            dataset_id=dataset.id, config={},
        )
    )
    await db_session.commit()

    dataset_id = dataset.id
    with caplog.at_level(logging.WARNING, logger=reclaim.__name__):
        summary = await reclaim.run_reclaim(apply=True, session=db_session)

    assert [i for i in summary.datasets if i.dataset_id == dataset_id] == []
    assert export.exists()
    assert await db_session.scalar(select(Dataset.id).where(Dataset.id == dataset_id)) == dataset_id
    assert any("仍被训练记录引用" in r.getMessage() for r in caplog.records)


async def test_prune_refuses_orphan_dataset_with_outside_path(
    db_session: AsyncSession, roots: SimpleNamespace, caplog
) -> None:
    victim = roots.tmp / "prune-victim"
    victim.mkdir()
    (victim / "keep.txt").write_text("keep", encoding="utf-8")
    dataset = await _dataset(
        db_session, source_type="project", source_id=777777, export_dir=victim
    )

    dataset_id = dataset.id
    with caplog.at_level(logging.WARNING, logger=reclaim.__name__):
        dry = await reclaim.run_reclaim(apply=False, session=db_session)
        applied = await reclaim.run_reclaim(apply=True, session=db_session)

    assert [i for i in dry.datasets if i.dataset_id == dataset_id] == []
    assert [i for i in applied.datasets if i.dataset_id == dataset_id] == []
    assert (victim / "keep.txt").is_file()
    assert await db_session.scalar(select(Dataset.id).where(Dataset.id == dataset_id)) == dataset_id
    assert any("越界或为符号链接" in r.getMessage() for r in caplog.records)


def test_cli_prune_prints_orphan_datasets(monkeypatch, capsys) -> None:
    from app import cli

    async def fake_reclaim(*, apply=False, session=None):
        summary = reclaim.PruneSummary(applied=apply)
        summary.datasets.append(
            reclaim.DatasetPruneItem(
                dataset_id=1,
                name="1.zip",
                source_type="project",
                source_id=4,
                path=Path("/data/datasets/yolo_project_4_20261208T093554Z"),
                size=15_400_000,
                note="来源项目已不存在",
                deleted=apply,
            )
        )
        return summary

    monkeypatch.setattr(reclaim, "run_reclaim", fake_reclaim)

    assert cli.main(["prune"]) == 0
    out = capsys.readouterr().out
    assert "孤儿数据集行：1 条" in out
    assert "dataset #1" in out
    assert "yolo_project_4_20261208T093554Z" in out
    assert "dry-run" in out
