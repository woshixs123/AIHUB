"""磁盘回收（``services/reclaim.py``）与相关改动的契约测试。

覆盖三件事，全部在**临时目录 + 测试库**里做，绝不碰 server/data 或开发库里的文件：

1. 硬链接静默退化为复制：日志可见（首次一条明细 + 导出结束一条汇总），且文件真的复制成功；
2. 训练终态回收导出目录 / 删除 ``datasets`` 行 / 留 manifest 到 ``run_<id>/``；
3. 孤儿兜底与图片 GC：命名、阈值、引用计数、DB 故障时的「零删除」；
4. 路径安全：越界、符号链接、根目录本身一律拒绝。

一条重要的顺序约定：导出目录里的 ``images/`` 是图片的硬链接，所以回收顺序必须是
「导出目录 → run 孤儿 → 图片 GC」，字节估算也只有 link count 归零才算释放。
"""

from __future__ import annotations

import asyncio
import errno
import json
import logging
import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1 import trainings
from app.cli import disk_layout_notes as cli_layout_probe
from app.core.config import settings
from app.models import Asset, Dataset, Project, Task, TrainingRun, User
from app.services import reclaim, storage, training, yolo

# --------------------------------------------------------------------------- #
# 夹具与小工具
# --------------------------------------------------------------------------- #


@pytest.fixture
def roots(tmp_path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """把三个根都指到临时目录，避免误碰真实 server/data。"""
    data = tmp_path / "data"
    datasets = tmp_path / "datasets"
    runs = tmp_path / "runs"
    for path in (data, datasets, runs):
        path.mkdir()
    (data / "images").mkdir()
    monkeypatch.setattr(settings, "data_root", str(data), raising=False)
    monkeypatch.setattr(settings, "datasets_root", str(datasets), raising=False)
    monkeypatch.setattr(settings, "training_root", str(runs), raising=False)
    return SimpleNamespace(
        data=data, datasets=datasets, runs=runs, images=data / "images", tmp=tmp_path
    )


def _age(path: Path, hours: float) -> None:
    stamp = time.time() - hours * 3600
    os.utime(path, (stamp, stamp))


def _age_tree(root: Path, hours: float) -> None:
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            _age(Path(dirpath) / name, hours)
    _age(root, hours)


def make_export(roots: SimpleNamespace, name: str, *, age_hours: float = 48.0) -> Path:
    directory = roots.datasets / name
    (directory / "images" / "train").mkdir(parents=True)
    (directory / "labels" / "train").mkdir(parents=True)
    (directory / "images" / "train" / "0.jpg").write_bytes(b"x" * 100)
    (directory / "labels" / "train" / "0.txt").write_text("0 0.5 0.5 0.1 0.1\n", encoding="utf-8")
    (directory / "manifest.json").write_text('{"frames": []}', encoding="utf-8")
    (directory / "data.yaml").write_text("train: images/train\n", encoding="utf-8")
    _age_tree(directory, age_hours)
    return directory


def place_image(
    roots: SimpleNamespace, sha: str, *, ext: str = "jpg", size: int = 1024, age_hours: float = 2
) -> Path:
    path = roots.images / sha[:2] / f"{sha}.{ext}"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"y" * size)
    _age(path, age_hours)
    return path


def sha_of(index: int) -> str:
    """64 位小写 hex（合法图片文件名）。"""
    return f"{index:064x}"


async def add_task(session: AsyncSession, suffix: str = "t") -> Task:
    task = Task(name=f"task-{suffix}", size=1, stop_frame=0)
    session.add(task)
    await session.commit()
    return task


async def add_asset(session: AsyncSession, task: Task, sha: str, *, frame: int = 0) -> Asset:
    asset = Asset(
        task_id=task.id,
        frame=frame,
        name=f"{frame}.jpg",
        rel_path=f"images/{sha[:2]}/{sha}.jpg",
        sha256=sha,
    )
    session.add(asset)
    await session.commit()
    return asset


# --------------------------------------------------------------------------- #
# 路径安全
# --------------------------------------------------------------------------- #


def test_resolve_inside_accepts_child_and_rejects_root(roots):
    child = roots.images / "aa"
    child.mkdir()
    assert reclaim.resolve_inside(child, roots.images) == child.resolve()
    # 根目录本身不允许（否则一次配置失误就能删整棵图片树）
    assert reclaim.resolve_inside(roots.images, roots.images) is None


def test_resolve_inside_rejects_outside(tmp_path, roots):
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    assert reclaim.resolve_inside(outside, roots.datasets) is None


def test_resolve_inside_rejects_symlink(roots, tmp_path):
    target = roots.datasets / "target"
    target.mkdir()
    link = roots.datasets / "link"
    try:
        link.symlink_to(target, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("当前平台不允许创建目录符号链接")
    # 即使链接指向根内真实目录，删「链接」与删「数据」意图不同，一律拒绝
    assert reclaim.resolve_inside(link, roots.datasets) is None


def test_remove_dir_refuses_outside(tmp_path, roots):
    outside = tmp_path / "victim"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep", encoding="utf-8")

    assert reclaim.remove_dir(outside, roots.datasets) is None
    assert (outside / "keep.txt").exists()


def test_remove_file_refuses_outside(tmp_path, roots):
    victim = tmp_path / "victim.bin"
    victim.write_bytes(b"keep")

    assert reclaim.remove_file(victim, roots.images) is None
    assert victim.exists()


# --------------------------------------------------------------------------- #
# 任务 1：硬链接退化为复制
# --------------------------------------------------------------------------- #


def test_link_fallback_warns_once_per_run_and_still_copies(roots, monkeypatch, caplog):
    source = roots.data / "src.jpg"
    source.write_bytes(b"payload")

    def _boom(*_args, **_kwargs):
        raise OSError(errno.EXDEV, "Invalid cross-device link")

    monkeypatch.setattr(yolo.os, "link", _boom)
    stats = yolo._LinkStats()
    with caplog.at_level(logging.WARNING, logger=yolo.__name__):
        first = roots.datasets / "a.jpg"
        second = roots.datasets / "b.jpg"
        assert yolo._link_or_copy(source, first, stats) is True
        assert yolo._link_or_copy(source, second, stats) is True

    # 文件真的复制出来了（不是静默失败）
    assert first.read_bytes() == b"payload"
    assert second.read_bytes() == b"payload"
    # 首次回退打一条明细，第二条不再刷屏
    detail = [r for r in caplog.records if "硬链接失败，改为复制" in r.getMessage()]
    assert len(detail) == 1
    message = detail[0].getMessage()
    assert str(source) in message and str(first) in message
    assert "errno=" in message  # 异常 errno 必须可见（EXDEV 就是「跨盘」的直接证据）
    assert stats.copied_files == 2
    assert stats.copied_bytes == 2 * len(b"payload")
    assert stats.first_error


def test_link_success_keeps_single_inode(roots):
    source = roots.data / "src.jpg"
    source.write_bytes(b"payload")
    stats = yolo._LinkStats()
    target = roots.datasets / "linked.jpg"

    assert yolo._link_or_copy(source, target, stats) is True
    assert stats.copied_files == 0
    assert os.stat(source).st_ino == os.stat(target).st_ino


# --------------------------------------------------------------------------- #
# 任务 1.2：doctor 的同文件系统检查
# --------------------------------------------------------------------------- #


def test_disk_layout_reports_ok_on_same_filesystem(roots):
    notes = cli_layout_probe()
    levels = [level for level, _ in notes]
    assert "缺失" not in levels
    assert any(level == "ok" for level in levels)


def test_disk_layout_warns_when_devices_differ(roots, monkeypatch):
    real_stat = os.stat
    datasets_root = str(Path(settings.datasets_root))

    class _OtherDevice:
        """只改写 st_dev，其余字段（st_mode 等）原样转发给真实 stat 结果。"""

        def __init__(self, real):
            self._real = real
            self.st_dev = 999_999

        def __getattr__(self, name):
            return getattr(self._real, name)

    def fake_stat(path, *args, **kwargs):
        result = real_stat(path, *args, **kwargs)
        if os.fspath(path) == datasets_root:
            return _OtherDevice(result)
        return result

    monkeypatch.setattr(os, "stat", fake_stat)
    notes = cli_layout_probe()
    warned = [text for level, text in notes if level == "注意"]
    assert any("硬链接会退化为复制" in text for text in warned)


def test_disk_layout_reports_missing_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "datasets_root", str(tmp_path / "nope"), raising=False)
    notes = cli_layout_probe()
    assert any(level == "缺失" for level, _ in notes)


# --------------------------------------------------------------------------- #
# 任务 3.2：去重命中刷新 mtime
# --------------------------------------------------------------------------- #


def test_save_image_dedupe_refreshes_mtime(roots):
    data = b"same-bytes"
    rel_path, sha = storage.save_image(data, "png")
    path = Path(settings.data_root) / rel_path
    _age(path, 48)
    before = path.stat().st_mtime

    rel_path_again, sha_again = storage.save_image(data, "png")

    assert (rel_path_again, sha_again) == (rel_path, sha)
    assert path.stat().st_mtime > before


# --------------------------------------------------------------------------- #
# 任务 2.1：训练终态回收
# --------------------------------------------------------------------------- #


async def _make_run_with_dataset(
    session: AsyncSession, roots: SimpleNamespace, *, status: str = "running"
) -> tuple[TrainingRun, Dataset, Path]:
    export = make_export(roots, "yolo_project_1_20260101T000000Z")
    dataset = Dataset(
        name="train.zip",
        source_type="project",
        source_id=1,
        export_dir=str(export),
        status="finished",
    )
    session.add(dataset)
    await session.commit()
    # config 里不放 pid：等同于「子进程早已退出」，正是终态回收的正常场景
    run = TrainingRun(name="run", status=status, dataset_id=dataset.id, config={})
    session.add(run)
    await session.commit()
    return run, dataset, export


async def test_cleanup_removes_export_and_row_but_keeps_artifacts(
    db_session: AsyncSession, roots
):
    run, dataset, export = await _make_run_with_dataset(db_session, roots)
    run_path = roots.runs / f"run_{run.id}"
    (run_path / "train" / "weights").mkdir(parents=True)
    (run_path / "train" / "weights" / "best.pt").write_bytes(b"weights")
    (run_path / "train" / "results.csv").write_text("epoch,mAP50\n0,0.5\n", encoding="utf-8")

    await reclaim.cleanup_run_export(db_session, run)

    assert not export.exists()
    assert await db_session.get(Dataset, dataset.id) is None
    assert run.dataset_id is None
    # 留痕与训练产物必须还在
    assert json.loads((run_path / "manifest.json").read_text(encoding="utf-8")) == {"frames": []}
    assert (run_path / "train" / "weights" / "best.pt").is_file()
    assert (run_path / "train" / "results.csv").is_file()


async def test_cleanup_is_idempotent(db_session: AsyncSession, roots):
    run, _dataset, export = await _make_run_with_dataset(db_session, roots)

    await reclaim.cleanup_run_export(db_session, run)
    await reclaim.cleanup_run_export(db_session, run)  # 目录与行都没了，仍不报错

    assert not export.exists()
    assert run.dataset_id is None


async def test_cleanup_skips_when_child_still_running(
    db_session: AsyncSession, roots, monkeypatch
):
    run, dataset, export = await _make_run_with_dataset(db_session, roots)
    # 让记录里带上 pid（历史上一定会有），再把「进程是否活着」固定成 True
    run.config = {"pid": 424242}
    await db_session.commit()
    monkeypatch.setattr(reclaim, "_process_alive", lambda pid: True)

    await reclaim.cleanup_run_export(db_session, run, wait_seconds=0)

    # 子进程没退出就不删：取消场景下 ultralytics 可能还在写 labels/*.cache
    assert export.exists()
    assert await db_session.get(Dataset, dataset.id) is not None


async def test_cleanup_failure_keeps_terminal_status_and_does_not_raise(
    db_session: AsyncSession, roots, monkeypatch
):
    run, dataset, export = await _make_run_with_dataset(db_session, roots)
    run.status = "finished"
    await db_session.commit()

    def _boom(*_args, **_kwargs):
        raise OSError("permission denied")

    monkeypatch.setattr(reclaim, "remove_dir", _boom)

    await reclaim.cleanup_run_export(db_session, run)  # 不抛

    assert run.status == "finished"
    assert export.exists()
    assert await db_session.get(Dataset, dataset.id) is not None


async def test_sync_run_finished_triggers_cleanup(db_session: AsyncSession, roots):
    run, dataset, export = await _make_run_with_dataset(db_session, roots)
    run_path = roots.runs / f"run_{run.id}"
    (run_path / "train" / "weights").mkdir(parents=True)
    best = run_path / "train" / "weights" / "best.pt"
    best.write_bytes(b"weights")
    (run_path / "state.json").write_text(
        json.dumps({"status": "finished", "progress": 1.0, "weights": str(best)}),
        encoding="utf-8",
    )

    await training.sync_run(db_session, run)

    assert run.status == "finished"
    assert not export.exists()
    assert await db_session.get(Dataset, dataset.id) is None
    assert (run_path / "manifest.json").is_file()
    assert best.is_file()


async def test_cancel_run_cleans_export_after_child_exit(
    db_session: AsyncSession, roots, monkeypatch
):
    run, dataset, export = await _make_run_with_dataset(db_session, roots)
    monkeypatch.setattr(reclaim, "_process_alive", lambda pid: False)

    await training.cancel_run(db_session, run)

    assert run.status == "failed"
    assert not export.exists()
    assert await db_session.get(Dataset, dataset.id) is None


# --------------------------------------------------------------------------- #
# 任务 2.3：DELETE /trainings
# --------------------------------------------------------------------------- #


def _admin() -> User:
    return User(username="root", password_hash="x", role="superuser")


async def test_delete_training_removes_run_dir(db_session: AsyncSession, roots):
    run = TrainingRun(name="done", status="finished", config={})
    db_session.add(run)
    await db_session.commit()
    run_path = roots.runs / f"run_{run.id}"
    (run_path / "train").mkdir(parents=True)
    (run_path / "train" / "train.log").write_text("log", encoding="utf-8")

    await trainings.delete_training(run.id, db_session, _admin())

    assert not run_path.exists()
    assert await db_session.get(TrainingRun, run.id) is None


async def test_delete_training_retries_export_cleanup(db_session: AsyncSession, roots):
    from app.api.v1.admin import _counts

    before = await _counts(db_session)
    run, dataset, export = await _make_run_with_dataset(db_session, roots, status="finished")
    standalone = Dataset(name="manual.zip", source_type="project", source_id=1, status="finished")
    db_session.add(standalone)
    await db_session.commit()
    counts = await _counts(db_session)
    assert counts["datasets"] == counts["trainings"] == before["trainings"] + 1
    await trainings.delete_training(run.id, db_session, _admin())
    assert not export.exists()
    assert await db_session.get(Dataset, dataset.id) is None
    assert await db_session.get(Dataset, standalone.id) is not None
    assert await _counts(db_session) == before


async def test_shared_training_export_survives_until_last_delete(db_session: AsyncSession, roots):
    run, dataset, export = await _make_run_with_dataset(db_session, roots, status="finished")
    other = TrainingRun(name="shared", status="failed", dataset_id=dataset.id, config={})
    db_session.add(other)
    await db_session.commit()
    await trainings.delete_training(run.id, db_session, _admin())
    assert export.exists()
    await db_session.refresh(other)
    assert other.dataset_id == dataset.id
    await trainings.delete_training(other.id, db_session, _admin())
    assert not export.exists()


async def test_delete_training_rejects_running_with_409(db_session: AsyncSession, roots):
    run = TrainingRun(name="running", status="running", config={"pid": os.getpid()})
    db_session.add(run)
    await db_session.commit()
    run_path = roots.runs / f"run_{run.id}"
    run_path.mkdir(parents=True)

    with pytest.raises(HTTPException) as excinfo:
        await trainings.delete_training(run.id, db_session, _admin())

    assert excinfo.value.status_code == 409
    assert run_path.exists()


# --------------------------------------------------------------------------- #
# 任务 2.4：孤儿兜底
# --------------------------------------------------------------------------- #


async def test_sweep_removes_orphan_export_dir_only_in_apply(
    db_session: AsyncSession, roots
):
    orphan = make_export(roots, "yolo_project_9_20260101T000000Z")

    dry = await reclaim.run_reclaim(apply=False, session=db_session)
    assert [item.path.name for item in dry.export_dirs] == [orphan.name]
    assert dry.export_dirs[0].size > 0
    assert orphan.exists(), "dry-run 不允许删任何东西"

    applied = await reclaim.run_reclaim(apply=True, session=db_session)
    assert [i.path.name for i in applied.export_dirs] == [orphan.name]
    assert applied.export_dirs[0].deleted is True
    assert not orphan.exists()

    # 再跑一轮：目录已不在，不该再出现在计划里（幂等）
    again = await reclaim.run_reclaim(apply=True, session=db_session)
    assert again.export_dirs == []


async def test_sweep_skips_fresh_running_and_library_entities(
    db_session: AsyncSession, roots
):
    fresh = make_export(roots, "yolo_project_1_20260101T000000Z", age_hours=0)
    running = make_export(roots, "yolo_project_2_20260101T000000Z")
    library = make_export(roots, "yolo_project_3_20260101T000000Z")

    dataset = Dataset(
        name="running.zip", source_type="project", source_id=2, export_dir=str(running)
    )
    db_session.add(dataset)
    await db_session.commit()
    db_session.add(
        TrainingRun(name="r", status="running", dataset_id=dataset.id, config={})
    )
    # 数据集库实体：有 datasets 行、来源项目仍在，但没有任何训练引用它
    library_project = Project(name="library-project")
    db_session.add(library_project)
    await db_session.flush()
    db_session.add(
        Dataset(
            name="lib.zip",
            source_type="project",
            source_id=library_project.id,
            export_dir=str(library),
        )
    )
    await db_session.commit()

    summary = await reclaim.run_reclaim(apply=True, session=db_session)

    assert summary.export_dirs == []
    assert fresh.exists() and running.exists() and library.exists()


async def test_sweep_cleans_terminal_training_export_left_behind(
    db_session: AsyncSession, roots
):
    leftover = make_export(roots, "yolo_project_4_20260101T000000Z")
    dataset = Dataset(
        name="x.zip", source_type="project", source_id=4, export_dir=str(leftover)
    )
    db_session.add(dataset)
    await db_session.commit()
    db_session.add(
        TrainingRun(name="r", status="finished", dataset_id=dataset.id, config={})
    )
    await db_session.commit()

    summary = await reclaim.run_reclaim(apply=True, session=db_session)

    assert [i.path.name for i in summary.export_dirs] == [leftover.name]
    assert not leftover.exists()


async def test_sweep_removes_orphan_run_dir(db_session: AsyncSession, roots):
    orphan = roots.runs / "run_99999"
    (orphan / "train").mkdir(parents=True)
    (orphan / "train" / "best.pt").write_bytes(b"w" * 10)
    _age_tree(orphan, 48)

    live = TrainingRun(name="live", status="finished", config={})
    db_session.add(live)
    await db_session.commit()
    alive_dir = roots.runs / f"run_{live.id}"
    (alive_dir / "train").mkdir(parents=True)
    _age_tree(alive_dir, 48)

    fresh = roots.runs / "run_88888"
    fresh.mkdir()

    summary = await reclaim.run_reclaim(apply=True, session=db_session)

    assert [i.path.name for i in summary.run_dirs] == ["run_99999"]
    assert not orphan.exists()
    assert alive_dir.exists(), "training_runs 里还有记录就不能删"
    assert fresh.exists(), "未超 TTL 不能删"


async def test_sweep_leaves_zip_and_plain_dirs(db_session: AsyncSession, roots):
    zip_path = roots.datasets / "train_p1_20260101T000000Z.zip"
    zip_path.write_bytes(b"z" * 10)
    _age(zip_path, 48)
    plain = roots.datasets / "some-other-dir"
    plain.mkdir()
    (plain / "keep.txt").write_text("keep", encoding="utf-8")
    _age_tree(plain, 48)

    summary = await reclaim.run_reclaim(apply=True, session=db_session)

    assert summary.export_dirs == []
    assert zip_path.exists()
    assert (plain / "keep.txt").exists()


# --------------------------------------------------------------------------- #
# 任务 3：图片 GC
# --------------------------------------------------------------------------- #


async def test_gc_deletes_unreferenced_old_image(db_session: AsyncSession, roots):
    sha = sha_of(1)
    path = place_image(roots, sha, age_hours=2)

    summary = await reclaim.run_reclaim(apply=True, session=db_session)

    assert [i.path for i in summary.images] == [path]
    assert not path.exists()
    assert not path.parent.exists(), "空分片目录要顺手清掉"


async def test_gc_keeps_referenced_image(db_session: AsyncSession, roots):
    sha = sha_of(2)
    path = place_image(roots, sha, age_hours=2)
    task = await add_task(db_session, "keep")
    await add_asset(db_session, task, sha)

    summary = await reclaim.run_reclaim(apply=True, session=db_session)

    assert summary.images == []
    assert path.exists()


async def test_gc_keeps_image_shared_by_two_tasks_after_one_is_deleted(
    db_session: AsyncSession, roots
):
    sha = sha_of(3)
    path = place_image(roots, sha, age_hours=2)
    first = await add_task(db_session, "a")
    second = await add_task(db_session, "b")
    await add_asset(db_session, first, sha)
    await add_asset(db_session, second, sha, frame=0)

    await db_session.delete(first)
    await db_session.commit()

    summary = await reclaim.run_reclaim(apply=True, session=db_session)

    # 另一个任务还引用同一个 sha：文件必须留着
    assert summary.images == []
    assert path.exists()


async def test_gc_keeps_image_within_grace(db_session: AsyncSession, roots):
    path = place_image(roots, sha_of(4), age_hours=0)  # 刚写入

    summary = await reclaim.run_reclaim(apply=True, session=db_session)

    assert summary.images == []
    assert path.exists()


async def test_gc_ignores_illegal_filenames(db_session: AsyncSession, roots):
    shard = roots.images / "zz"
    shard.mkdir()
    weird = shard / "not-a-sha.jpg"
    weird.write_bytes(b"x")
    _age(weird, 48)
    nested = shard / "subdir"
    nested.mkdir()

    summary = await reclaim.run_reclaim(apply=True, session=db_session)

    assert summary.images == []
    assert weird.exists()
    assert nested.exists()


async def test_gc_deletes_nothing_when_db_query_fails(
    db_session: AsyncSession, roots, monkeypatch
):
    path = place_image(roots, sha_of(5), age_hours=2)

    async def _boom(*_args, **_kwargs):
        raise RuntimeError("db down")

    monkeypatch.setattr(reclaim, "_collect_referenced", _boom)

    summary = await reclaim.run_reclaim(apply=True, session=db_session)

    assert summary.images == []
    assert summary.error and "db down" in summary.error
    assert path.exists()


async def test_gc_counts_hardlinked_image_only_when_links_reach_zero(
    db_session: AsyncSession, roots
):
    """导出目录里的硬链接没删掉之前，图片的字节一个都不会释放。"""
    sha = sha_of(6)
    image = place_image(roots, sha, size=4096, age_hours=48)
    export = make_export(roots, "yolo_project_6_20260101T000000Z")
    linked = export / "images" / "train" / "0.jpg"
    linked.unlink()
    os.link(image, linked)
    _age_tree(export, 48)

    dry = await reclaim.run_reclaim(apply=False, session=db_session)

    assert [i.path.name for i in dry.export_dirs] == [export.name]
    # 导出目录里那个名字与图片 store 是同一 inode：删它本身不释放字节
    export_item = dry.export_dirs[0]
    assert export_item.size < 4096
    # 但两处都删掉之后，图片这 4096 字节才算释放
    assert [i.path.name for i in dry.images] == [image.name]
    assert dry.images[0].size == 4096
    assert image.exists() and linked.exists()

    await reclaim.run_reclaim(apply=True, session=db_session)
    assert not export.exists()
    assert not image.exists()


# --------------------------------------------------------------------------- #
# 任务 5：aihub prune 的 dry-run 语义
# --------------------------------------------------------------------------- #


async def test_sync_run_failed_also_cleans_export(db_session: AsyncSession, roots):
    run, dataset, export = await _make_run_with_dataset(db_session, roots)
    run_path = roots.runs / f"run_{run.id}"
    run_path.mkdir(parents=True)
    (run_path / "state.json").write_text(
        json.dumps({"status": "failed", "message": "cuDNN error"}), encoding="utf-8"
    )

    await training.sync_run(db_session, run)

    assert run.status == "failed"
    assert not export.exists()
    assert await db_session.get(Dataset, dataset.id) is None


async def test_sync_run_not_raise_when_cleanup_explodes(
    db_session: AsyncSession, roots, monkeypatch
):
    run, dataset, export = await _make_run_with_dataset(db_session, roots)
    run_path = roots.runs / f"run_{run.id}"
    run_path.mkdir(parents=True)
    (run_path / "state.json").write_text(
        json.dumps({"status": "finished", "progress": 1.0}), encoding="utf-8"
    )

    def _boom(*_args, **_kwargs):
        raise RuntimeError("磁盘炸了")

    monkeypatch.setattr(reclaim, "remove_dir", _boom)

    result = await training.sync_run(db_session, run)

    # 清理失败不影响终态，也不把异常抛给调用方（接口层不能因此 500）
    assert result.status == "finished"
    assert export.exists()


# --------------------------------------------------------------------------- #
# 任务 5：aihub prune（CLI 层）
# --------------------------------------------------------------------------- #


def test_cli_prune_defaults_to_dry_run_and_apply_opts_in(monkeypatch, capsys):
    from app import cli

    recorded: list[bool] = []

    async def fake_reclaim(*, apply=False, session=None):
        recorded.append(apply)
        summary = reclaim.PruneSummary(applied=apply)
        summary.export_dirs.append(
            reclaim.PruneItem(path=Path("/tmp/yolo_project_1_20260101T000000Z"), size=2048)
        )
        return summary

    monkeypatch.setattr(reclaim, "run_reclaim", fake_reclaim)

    assert cli.main(["prune"]) == 0
    out = capsys.readouterr().out
    assert "dry-run" in out and "预计可释放" in out
    assert "aihub prune --apply" in out

    assert cli.main(["prune", "--apply"]) == 0
    assert recorded == [False, True]
    assert "已删除" in capsys.readouterr().out


async def test_prune_dry_run_reports_without_deleting(db_session: AsyncSession, roots):
    export = make_export(roots, "yolo_project_7_20260101T000000Z")
    orphan_run = roots.runs / "run_77777"
    orphan_run.mkdir()
    (orphan_run / "train.log").write_text("x", encoding="utf-8")
    _age_tree(orphan_run, 48)
    image = place_image(roots, sha_of(7), age_hours=2)

    dry = await reclaim.run_reclaim(apply=False, session=db_session)

    assert dry.total_count == 3
    assert dry.total_bytes > 0
    assert str(dry.brief())
    assert export.exists() and orphan_run.exists() and image.exists()
    assert all(item.deleted is False for item in (*dry.export_dirs, *dry.run_dirs, *dry.images))


def test_link_stats_summary_counts_bytes(tmp_path):
    stats = yolo._LinkStats()
    target = tmp_path / "a.bin"
    target.write_bytes(b"12345")
    stats.note(tmp_path / "src", target, OSError(errno.EXDEV, "xdev"))
    assert (stats.copied_files, stats.copied_bytes) == (1, 5)


def test_summary_brief_and_human_size(roots):
    summary = reclaim.PruneSummary(applied=False)
    summary.export_dirs.append(reclaim.PruneItem(path=roots.datasets / "a", size=1024))
    assert "1 个" in summary.brief()
    assert reclaim._human(1024) == "1.0 KB"


# --------------------------------------------------------------------------- #
# 定时任务挂载：zip 清理与回收互不牵连
# --------------------------------------------------------------------------- #


async def test_schedule_loop_runs_reclaim_after_zip_cleanup(monkeypatch):
    calls: list[str] = []

    async def fake_sleep(_delay):
        if calls:
            raise asyncio.CancelledError
        calls.append("sleep")

    def fake_zip_cleanup():
        calls.append("zip")

    async def fake_reclaim(*, apply=False, session=None):
        calls.append(f"reclaim:{apply}")
        return reclaim.PruneSummary(applied=apply)

    from app.services import cache_cleanup

    monkeypatch.setattr(cache_cleanup.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(cache_cleanup, "cleanup_export_cache_directory", fake_zip_cleanup)
    monkeypatch.setattr(reclaim, "run_reclaim", fake_reclaim)
    monkeypatch.setattr(cache_cleanup, "_seconds_until_next_run", lambda: 0.0)

    with pytest.raises(asyncio.CancelledError):
        await cache_cleanup.schedule_loop()

    assert calls == ["sleep", "zip", "reclaim:True"]
