"""Use a private PostgreSQL schema so independent commits remain visible to other connections."""

import asyncio
import os
import threading
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import settings
from app.db.base import Base
from app.models import (
    AnnotationSnapshot,
    Job,
    Label,
    LabeledShape,
    LabeledTag,
    Model,
    Request,
    Task,
    TrainingRun,
    User,
)
from app.models.asset import Asset
from app.services import inference as inf
from app.services import training_queue as tq
from app.services.yolo_runtime import Dispatcher, InferenceError


@pytest.fixture
async def isolated(pg_engine, monkeypatch, tmp_path):
    schema = "yolo_" + uuid4().hex
    async with pg_engine.begin() as conn:
        await conn.execute(text(f"CREATE SCHEMA {schema}"))
    engine = create_async_engine(
        settings.database_url, connect_args={"server_settings": {"search_path": schema + ",public"}}
    )
    session = async_sessionmaker(engine, expire_on_commit=False)
    scheduler = Dispatcher()
    monkeypatch.setattr(inf, "session", session)
    monkeypatch.setattr(tq, "session", session)
    monkeypatch.setattr(inf, "runtime", scheduler)
    monkeypatch.setattr("app.services.yolo_runtime.runtime", scheduler)
    monkeypatch.setattr(settings, "training_root", str(tmp_path))
    try:
        async with engine.begin() as conn:
            await conn.run_sync(lambda sync: Base.metadata.create_all(sync, checkfirst=False))
        async with session.begin() as db:
            user = User(username="test", password_hash="!")
            db.add(user)
            await db.flush()
            path = tmp_path / "frame.jpg"
            path.touch()
            model = Model(
                name="test",
                metrics={"task": "detect"},
                owner_id=user.id,
                weights_ref=str(path),
                labels=["car"],
            )
            task = Task(name="test", size=103, deleted_frames=[1], owner_id=user.id)
            db.add_all([model, task])
            await db.flush()
            label = Label(name="car", task_id=task.id)
            job = Job(task_id=task.id, start_frame=0, stop_frame=102)
            db.add_all([label, job])
            await db.flush()
            db.add_all(
                Asset(task_id=task.id, frame=n, name=str(n), rel_path=str(path)) for n in range(103)
            )
            db.add_all(
                [
                    LabeledShape(
                        job_id=job.id,
                        frame=0,
                        label_id=label.id,
                        type="rectangle",
                        points=[0, 0, 1, 1],
                    ),
                    LabeledTag(job_id=job.id, frame=0, label_id=label.id),
                    LabeledTag(job_id=job.id, frame=1, label_id=label.id),
                    AnnotationSnapshot(job_id=job.id, version=3, payload={}),
                ]
            )
        yield session, user, task, model, scheduler
    finally:
        await scheduler.shutdown()
        await engine.dispose()
        async with pg_engine.begin() as conn:
            await conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))


async def contents(session):
    async with session() as db:
        return (
            list(await db.scalars(select(LabeledShape.source).order_by(LabeledShape.id))),
            list(await db.scalars(select(LabeledTag.frame).order_by(LabeledTag.frame))),
            await db.scalar(select(AnnotationSnapshot.version)),
        )


@pytest.mark.parametrize(
    "mode",
    [
        1,
        9,
        10,
        99,
        100,
        101,
        "commit",
        "conflict",
        "rollback",
        "success",
        "append",
        "limit",
        "empty",
        "failure",
    ],
)
async def test_atomic_batch(isolated, mode, monkeypatch):
    session, user, task, model, scheduler = isolated
    stopped = threading.Event()
    release = threading.Event()
    count = 0

    def predict(*args):
        nonlocal count
        count += 1
        if count == mode or count == 2 and mode == "conflict":
            stopped.set()
            assert release.wait(10)
        if mode == "failure" and count == 2:
            raise RuntimeError("prediction failed")
        if mode == "empty":
            return []
        return [
            dict(
                type="rectangle", label_name="car", confidence=0.9, rotation=0, points=[1, 2, 3, 4]
            )
        ]

    monkeypatch.setattr(scheduler.models, "run", predict)
    if mode == "limit":
        monkeypatch.setattr(settings, "yolo_results_mib", 0)
    if mode == "rollback":
        from app.api.v1 import annotations

        async def fail(*args):
            raise RuntimeError("failed during final write")

        monkeypatch.setattr(annotations, "_bump_version", fail)
    if mode == "commit":
        commit = inf._commit

        async def pause(*args):
            stopped.set()
            assert await asyncio.to_thread(release.wait, 10)
            await commit(*args)

        monkeypatch.setattr(inf, "_commit", pause)
    async with session() as db:
        item = await inf.start_annotation(
            db,
            user,
            task_id=task.id,
            fun_id=str(model.id),
            mapping=None,
            threshold=0,
            cleanup=mode != "append",
        )
        work = scheduler.tasks[item.id]
    old = (["manual"], [0, 1], 3)
    try:
        if isinstance(mode, int) or mode in ("conflict", "commit"):
            assert await asyncio.to_thread(stopped.wait, 15)
            assert await contents(session) == old
            async with session.begin() as db:
                db.add(TrainingRun(name="train"))
            await tq.tick()
            with pytest.raises(InferenceError) as blocked:
                scheduler.check()
            assert blocked.value.status == 409
            async with session() as db:
                assert await db.scalar(select(TrainingRun.status)) == "queued"
                if mode == "conflict":
                    snap = await db.scalar(select(AnnotationSnapshot))
                    snap.version += 1
                    await db.commit()
                    old = (old[0], old[1], 4)
                else:
                    await inf.cancel(db, user, item.id)
    finally:
        release.set()
    await asyncio.wait_for(work, 20)
    assert not scheduler.active
    async with session() as db:
        current = await db.get(Request, item.id)
        if mode in ("success", "append", "empty"):
            assert count == 102
            assert current.status == "finished" and current.progress == 1
            with pytest.raises(HTTPException) as ended:
                await inf.cancel(db, user, item.id)
            assert ended.value.status_code == 409
            assert await contents(session) == (
                (["manual"] if mode == "append" else [])
                + ([] if mode == "empty" else ["auto"] * 102),
                [0, 1] if mode == "append" else [1],
                4,
            )
        else:
            assert current.status == (
                "canceled" if isinstance(mode, int) or mode == "commit" else "failed"
            )
            assert await contents(session) == old


async def test_queue_resume_and_owner_checks(isolated, monkeypatch):
    from app.api.v1 import lambda_api, models_api
    from app.services import training
    from app.services.yolo_runtime import Weights

    session, user, task, model, scheduler = isolated
    monkeypatch.setattr(lambda_api, "runtime", scheduler)
    monkeypatch.setattr(models_api, "runtime", scheduler)
    started = threading.Event()
    release = threading.Event()
    calls = []

    def predict(key, fn, path, conf, poly):
        calls.append((conf, poly))
        if len(calls) == 1:
            started.set()
            assert release.wait(10)
        return [dict(type="tag", label_name="car", confidence=0.9)] * 2

    monkeypatch.setattr(scheduler.models, "run", predict)
    async with session.begin() as db:
        other = User(username="other", password_hash="!")
        model.metrics = {"task": "classify"}
        model.source = "import"
        db.add_all([model, other])
        job = await db.scalar(select(Job))
        job.stop_frame = 0
        task2 = Task(name="next", size=1, owner_id=user.id)
        db.add(task2)
        await db.flush()
        db.add_all(
            [
                Job(task_id=task2.id, start_frame=0, stop_frame=0),
                Label(name="car", task_id=task2.id),
                Asset(task_id=task2.id, frame=0, name="test", rel_path=model.weights_ref),
            ]
        )
    payload = {
        "task": task.id,
        "function": str(model.id),
        "threshold": 0,
        "conv_mask_to_poly": False,
    }
    try:
        async with session() as db:
            with pytest.raises(HTTPException) as denied:
                await lambda_api.describe_function(str(model.id), db, other)
            assert denied.value.status_code == 404
            with pytest.raises(HTTPException) as none:
                await lambda_api.create_request({**payload, "mapping": {}}, db, user)
            assert none.value.status_code == 400
            first = int((await lambda_api.create_request(payload, db, user))["id"])
            assert await asyncio.to_thread(started.wait, 5)
            waiting = int(
                (await lambda_api.create_request({**payload, "task": task2.id}, db, user))["id"]
            )
            w1, w2 = scheduler.tasks[first], scheduler.tasks[waiting]
            with pytest.raises(HTTPException) as busy:
                await models_api.delete_model(str(model.id), db, user)
            assert busy.value.status_code == 409
            run = TrainingRun(name="train", owner_id=other.id)
            db.add(run)
            await db.commit()
            await tq.tick()
            assert (await lambda_api.availability(db, user))["waiting_for_annotation"]
            with pytest.raises(HTTPException) as blocked:
                await lambda_api.call_function(str(model.id), {**payload, "frame": 0}, db, user)
            assert blocked.value.status_code == 409
            release.set()
            await w1
            assert (await db.get(Request, waiting, populate_existing=True)).status == "queued"
            assert await contents(session) == (["manual"], [0, 1], 3)
            await training.cancel_run(db, run)
            await asyncio.wait_for(w2, 5)
            assert calls == [(0, False)] * 2
            assert (await db.get(Request, waiting, populate_existing=True)).status == "finished"
            assert len(list(await db.scalars(select(LabeledTag)))) == 3
            assert (await lambda_api.availability(db, user))["available"]
            assert Weights.of(model).task == "classify"
    finally:
        release.set()


async def test_cancel_after_frame_check_before_dispatch(isolated, monkeypatch):
    """Commit a cancellation on another connection right after the frame check."""
    session, user, task, model, scheduler = isolated
    before = await contents(session)
    check = inf._request
    predictions = []
    canceled = False

    async def intercept(db, ident, lock=False):
        nonlocal canceled
        result = await check(db, ident, lock)
        if not lock and not canceled:
            async with session() as other:
                await inf.cancel(other, user, ident)
            canceled = True
        return result

    monkeypatch.setattr(inf, "_request", intercept)
    monkeypatch.setattr(scheduler.models, "run", lambda *args: predictions.append(1) or [])
    async with session() as db:
        item = await inf.start_annotation(
            db,
            user,
            task_id=task.id,
            fun_id=str(model.id),
            mapping=None,
            threshold=0.5,
            cleanup=True,
        )
        await asyncio.wait_for(scheduler.tasks[item.id], 10)
        await db.refresh(item)
        assert canceled and item.status == "canceled"
    assert await contents(session) == before
    assert predictions == []


@pytest.mark.parametrize("polygons, target", [(True, "mask"), (False, "polygon")])
async def test_segment_rejects_wrong_output_before_enqueue(isolated, monkeypatch, polygons, target):
    session, user, task, model, scheduler = isolated
    monkeypatch.setattr(scheduler.models, "run", lambda *_: [])
    async with session() as db:
        model.metrics = {"task": "segment"}
        db.add(model)
        label = await db.scalar(select(Label))
        label.type = target
        await db.commit()
        with pytest.raises(InferenceError):
            await inf.start_annotation(
                db,
                user,
                task_id=task.id,
                fun_id=str(model.id),
                mapping={"car": {"name": "car"}},
                threshold=0.5,
                cleanup=True,
                polygons=polygons,
            )
        assert not scheduler.tasks


async def test_direct_lookup_repairs_onnx_across_sessions(isolated, monkeypatch, tmp_path):
    from app.api.v1 import lambda_api, models_api

    session, user, _, model, _ = isolated
    path = tmp_path / "best.onnx"
    path.touch()
    model.weights_ref = str(path)
    async with session.begin() as db:
        db.add(model)
    inspections = []

    def inspect(path):
        inspections.append(path)
        return "yolo", "detector", ["car"], "best", "segment"

    monkeypatch.setattr(models_api, "_inspect_weights", inspect)
    for _ in range(2):
        async with session() as db:
            data = await lambda_api.describe_function(str(model.id), db, user)
            assert data["supported_shape_types"] == ["mask"]
    assert len(inspections) == 1


@pytest.mark.parametrize("action", ["put", "create", "update", "delete"])
async def test_stale_manual_save(isolated, action):
    from app.api.v1 import annotations

    session, user, _, _, _ = isolated
    before = await contents(session)
    async with session() as db:
        jid = await db.scalar(select(Job.id))
        tag = await db.scalar(select(LabeledTag))
        data = {"version": 2, "tags": [{"id": tag.id, "frame": 0, "label_id": tag.label_id}]}
        with pytest.raises(HTTPException) as error:
            if action == "put":
                await annotations.save_annotations(jid, data, db, user)
            else:
                await annotations.patch_annotations(jid, data, db, user, action)
        assert error.value.status_code == 409
    assert await contents(session) == before


async def enqueue_test_batch(session, task, user, model, scheduler, cleanup=True):
    async with session() as db:
        item = await inf.start_annotation(
            db,
            user,
            task_id=task.id,
            fun_id=str(model.id),
            mapping=None,
            threshold=0.5,
            cleanup=cleanup,
        )
        return item.id, scheduler.tasks[item.id]


async def test_queued_manual_edit(isolated, monkeypatch):
    from app.api.v1 import annotations

    session, user, task, model, scheduler = isolated
    calls = []
    monkeypatch.setattr(scheduler.models, "run", lambda *_: calls.append(1) or [])
    async with scheduler.batches:
        ident, work = await enqueue_test_batch(session, task, user, model, scheduler)
        async with session() as db:
            jid = await db.scalar(select(Job.id))
            label = await db.scalar(select(Label.id))
            await annotations.patch_annotations(
                jid, {"version": 3, "tags": [{"frame": 2, "label_id": label}]}, db, user, "create"
            )
        before = await contents(session)
    await work
    async with session() as db:
        assert (await db.get(Request, ident)).status == "failed"
    assert not calls and await contents(session) == before


async def test_batch_release_on_session_close_error(isolated, monkeypatch):
    session, user, task, model, scheduler = isolated
    original = session.class_.__aexit__
    injected = False

    async def fail_once(db, *args):
        nonlocal injected
        await original(db, *args)
        if scheduler.active and not injected:
            injected = True
            raise RuntimeError("simulated session close failure")

    monkeypatch.setattr(session.class_, "__aexit__", fail_once)
    ident, work = await enqueue_test_batch(session, task, user, model, scheduler)
    await work
    assert injected and scheduler.active is None
    async with session() as db:
        assert (await db.get(Request, ident)).status == "failed"


async def test_detection_append_skips_tag_index(isolated, monkeypatch):
    from sqlalchemy import event

    session, user, task, model, scheduler = isolated
    scans = []
    monkeypatch.setattr(scheduler.models, "run", lambda *_: [])
    engine = session.kw["bind"].sync_engine

    @event.listens_for(engine, "before_cursor_execute")
    def record(conn, cursor, statement, *args):
        if statement.startswith("SELECT") and LabeledTag.__tablename__ in statement:
            scans.append(statement)

    ident, work = await enqueue_test_batch(session, task, user, model, scheduler, cleanup=False)
    await work
    async with session() as db:
        assert (await db.get(Request, ident)).status == "finished"
    assert not scans


async def test_empty_patch_returns_the_locked_revision(isolated, monkeypatch):
    """A later writer must not advance the client's version without its data."""
    from app.api.v1 import annotations

    session, user, _, _, _ = isolated
    async with session() as db:
        jid = await db.scalar(select(Job.id))
        commit = db.commit

        async def commit_then_edit():
            await commit()
            async with session.begin() as writer:
                await annotations._lock_job(writer, jid)
                await annotations._bump_version(writer, jid)

        monkeypatch.setattr(db, "commit", commit_then_edit)
        result = await annotations.patch_annotations(jid, {"version": 3}, db, user, "delete")
        assert result["version"] == 3
    assert (await contents(session))[2] == 4


async def test_batch_roi_preflight(isolated):
    from sqlalchemy import update

    session, user, task, model, scheduler = isolated
    async with session.begin() as db:
        await db.execute(update(Asset).values(width=32, height=32))
        await db.execute(update(Asset).where(Asset.frame == 102).values(width=12))
    for cleanup, key in [(True, "inference.roi_conflict"), (False, "inference.invalid_roi")]:
        async with session() as db:
            with pytest.raises(InferenceError) as error:
                await inf.start_annotation(db, user, task_id=task.id, fun_id=str(model.id),
                                           mapping=None, threshold=0.5, cleanup=cleanup, roi=[0, 0, 24, 24])
            assert error.value.key == key
            assert not await db.scalar(select(Request.id))


@pytest.mark.skipif(os.environ.get("AIHUB_GPU_TEST") != "1", reason="Opt-in local GPU integration")
async def test_local_yolo_masks(isolated, monkeypatch):
    from pathlib import Path

    from sqlalchemy import delete, update
    from ultralytics import YOLO
    from ultralytics.utils import ASSETS

    from app.api.v1 import lambda_api
    from app.services import sam, yolo

    session, user, task, model, scheduler = isolated
    monkeypatch.setattr(lambda_api, "runtime", scheduler)
    weights = Path(__file__).resolve().parents[1] / "builtin_models"
    image = ASSETS / "bus.jpg"
    path = weights / "yolo11n-seg.pt"
    names = list(YOLO(str(path)).names.values())
    region = [20, 40, 800, 1030]
    async with session.begin() as db:
        await db.execute(delete(Asset).where(Asset.frame != 0))
        await db.execute(update(Asset).values(width=810, height=1080, rel_path=str(image)))
        await db.execute(update(Job).values(stop_frame=0))
        await db.execute(update(Task).values(size=1, deleted_frames=[]))
        await db.execute(update(Model).values(weights_ref=str(path), metrics={"task": "segment"}, labels=names))
        await db.execute(update(Label).values(name="person", type="mask"))
    for polygons in (False, True):
        kind = "polygon" if polygons else "mask"
        async with session.begin() as db:
            await db.execute(update(Label).values(type=kind))
        async with session() as db:
            data = {"task": task.id, "frame": 0, "roi": region, "mapping": {"person": {"name": "person"}}}
            if polygons:
                data["conv_mask_to_poly"] = True
            result = await lambda_api._call_detector(db, user, model, data)
            rows = result["shapes"]
            assert rows and all(s["type"] == kind for s in rows)
            for row in rows:
                pts = row["points"] if polygons else row["points"][-4:]
                assert min(pts[::2]) >= 20 and max(pts[::2]) <= 800
                assert min(pts[1::2]) >= 40 and max(pts[1::2]) <= 1030
                if not polygons:
                    assert yolo._mask_lines(row["points"], 0, 810, 1080, "segment", dict(
                        extra_contours=0, holes_lost=0, degenerate_contours=0))[0]
        async with session() as db:
            item = await inf.start_annotation(db, user, task_id=task.id, fun_id=str(model.id),
                mapping=data["mapping"], threshold=0.25, cleanup=False, roi=region, polygons=polygons)
            await asyncio.wait_for(scheduler.tasks[item.id], 60)
            await db.refresh(item)
            assert item.status == "finished", item.message
            shapes = list(await db.scalars(select(LabeledShape).where(LabeledShape.type == kind)))
            assert shapes
            print("GPU", kind, "single", len(rows), "batch", len(shapes))
    result = sam.segment(str(weights / "sam2.1_t.pt"), str(image), (task.id, 0),
                         roi=region, pos_points=[[100, 600]], obj_bbox=[[40, 400], [200, 900]])
    assert result.rle[-4] >= 20 and result.rle[-3] >= 40
    print("SAM", result.rle[-4:])
