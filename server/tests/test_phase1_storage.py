import os
from datetime import UTC, datetime, timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models import Dataset, Model, Project, TrainingRun
from app.services import maintenance, reclaim, retention, training
from app.services.training_log import LIMIT, TrainingOutput, tail_log
from app.services.workers import lock


def test_tail_rotates_and_handles_split_utf8(tmp_path):
    path = tmp_path / "train.log"
    with path.open("wb") as f:
        f.seek(100 * 1024 * 1024)
        f.write(b"tail\n" * 501)
    tail = tail_log(path)
    assert tail["text"] == "tail\n" * 400
    key = tail["generation"]
    off = tail["offset"]
    with path.open("ab") as f:
        f.write(b"x" * (LIMIT - 1) + "图".encode())
    first = tail_log(path, off, key)
    assert first["has_more"] and first["offset"] == off + LIMIT - 1
    second = tail_log(path, first["offset"], key)
    assert second["text"] == "图"
    assert tail_log(path, second["offset"], key)["unchanged"]
    path.rename(tmp_path / "old.log")
    output = TrainingOutput(path, 128)
    for _ in range(100):
        output.write("训练\r")
    output.close()
    assert len(list(tmp_path.glob("train.log*"))) == 4
    assert tail_log(path, 1, key)["reset"]
    assert tail_log(path, 999, tail_log(path)["generation"])["reset"]


def test_export_dates():
    for stamp in ("20261218T123456Z", "20261218T123456123456Z"):
        assert reclaim.EXPORT_DIR_RE.fullmatch("yolo_job_11_" + stamp)
    assert not reclaim.EXPORT_DIR_RE.fullmatch("yolo_job_11_20261218T1234561Z")
    assert maintenance.following("image_scan", datetime(2026, 12, 18, tzinfo=UTC)) == datetime(
        2026, 12, 19, 19, tzinfo=UTC
    )


async def test_history_disk_retention(db_session, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "training_root", str(tmp_path))
    db = db_session
    project = Project(name="history")
    db.add(project)
    await db.flush()
    runs = [
        TrainingRun(project_id=project.id, name=str(i), status="finished" if i == 0 else "failed")
        for i in range(7)
    ]
    db.add_all(runs)
    await db.commit()
    assert list(await db.scalars(retention.older(project.id))) == [runs[1].id, runs[0].id]
    monkeypatch.setattr(settings, "storage_cleanup_apply", False)
    assert settings.training_retention_enabled
    old = tmp_path / f"run_{runs[0].id}"
    old.mkdir()
    (old / "best.pt").write_bytes(b"training")
    imported = tmp_path / "models" / "best.pt"
    imported.parent.mkdir()
    imported.write_bytes(b"import")
    db.add(Model(name="independent", source="import", weights_ref=str(imported)))
    db.add(Model(name="legacy", source="training", training_run_id=runs[0].id,
                 weights_ref=str(old / "best.pt")))
    queued = TrainingRun(project_id=project.id, name="waiting", status="queued")
    db.add(queued)
    await db.commit()
    assert project.id in (await db.scalars(retention.over_limit_projects())).all()
    monkeypatch.setattr(settings, "training_retention_enabled", False)
    assert await retention.remove(db, runs[0], automatic=True) == "disabled"
    assert old.exists()
    monkeypatch.setattr(settings, "training_retention_enabled", True)
    assert await retention.remove(db, runs[6], automatic=True) == "retained"
    assert await retention.remove(db, queued, automatic=True) == "active"
    for run in runs[:2]:
        assert not await retention.remove(db, run, automatic=True)
        assert await db.get(TrainingRun, run.id) is None
    assert not old.exists() and imported.read_bytes() == b"import"
    assert project.id not in (await db.scalars(retention.over_limit_projects())).all()
    queued.phase, queued.status = "cancelled", "failed"
    newer = TrainingRun(project_id=project.id, name="new-result", status="finished")
    db.add(newer)
    await db.commit()
    assert list(await db.scalars(retention.older(project.id))) == [runs[2].id, queued.id]


async def test_file_leases(pg_engine):
    async with AsyncSession(pg_engine) as reader, AsyncSession(pg_engine) as cleanup:
        for key in ["run:1", "image-writers", "zip:demo.zip"]:
            assert await lock(reader, key, shared=True)
            assert not await lock(cleanup, key)
            await reader.rollback()
            assert await lock(cleanup, key)
            await cleanup.rollback()


async def test_missing_state_releases_dead_worker(db_session, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "training_root", str(tmp_path))
    run = TrainingRun(
        status="running",
        name="lost",
        config={"pid": 123},
        started_at=datetime.now(UTC) - timedelta(minutes=3),
    )
    db_session.add(run)
    await db_session.commit()
    monkeypatch.setattr(training, "_identity", lambda config: "unknown")
    await training.sync_run(db_session, run)
    assert run.status == "running"
    monkeypatch.setattr(training, "_identity", lambda config: "gone")
    await training.sync_run(db_session, run)
    assert run.termination_reason == "process_gone"
    assert training._birth(os.getpid()) is not None


async def test_image_gc_and_resume(db_session, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_root", str(tmp_path))
    monkeypatch.setattr(settings, "storage_cleanup_apply", True)
    db = db_session
    shard = tmp_path / "images" / "ab"
    shard.mkdir(parents=True)
    for i in range(501):
        (shard / f"ab{i:062x}.jpg").write_bytes(b"test")
    first = next(maintenance.batches(None))
    assert len(first) == 500 and len(next(maintenance.batches(first[-1][0]))) == 1
    assert await maintenance.scan(db, None) == (501, False)
    await db.execute(text("UPDATE cleanup_work SET due=now()-interval '1 hour' WHERE kind='image'"))
    for p in shard.iterdir():
        os.utime(p, (1, 1))
    assert (await maintenance.reap_images(db))[:2] == (500, 2000)
    assert len(list(shard.iterdir())) == 1


async def test_owned_download_cleanup(db_session, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "datasets_root", str(tmp_path))
    monkeypatch.setattr(settings, "storage_cleanup_apply", True)
    folder = tmp_path / "yolo_job_1_20260101T020304005006Z"
    folder.mkdir()
    archive = tmp_path / "one.zip"
    archive.write_bytes(b"ok")
    os.utime(archive, (1, 1))
    ds = Dataset(
        name="one",
        source_type="job",
        source_id=1,
        purpose="download",
        request_id=88,
        archive_path=str(archive),
        export_dir=str(folder),
        expires_at=datetime.now(UTC) - timedelta(days=1),
    )
    db_session.add(ds)
    await db_session.commit()
    (folder / "labels.txt").write_bytes(b"label")
    monkeypatch.setattr(settings, "storage_cleanup_apply", False)
    _, freed, detail = await maintenance.archives(db_session)
    assert not archive.exists() and folder.exists()
    assert freed == 2 and "预览" in detail
    monkeypatch.setattr(settings, "storage_cleanup_apply", True)
    _, freed, detail = await maintenance.archives(db_session)
    assert freed == 5 and not detail
    assert not archive.exists() and not folder.exists()
    assert await db_session.get(Dataset, ds.id) is None
