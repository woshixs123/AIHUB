"""Regression checks across the SDK upload boundary, frame metadata and actual ZIP bytes."""

import asyncio
import io
import zipfile

import httpx
import pytest
from fastapi import FastAPI
from PIL import Image
from sqlalchemy import select

from app.api.deps import get_current_user
from app.api.v1 import annotations, data, jobs, tasks
from app.core.config import settings
from app.db.base import get_db
from app.models import Asset, Job, Label, LabeledShape, Model, Task, User
from app.services import backup, chunks, inference, overlap, task_media, yolo


def image(index):
    out = io.BytesIO()
    Image.new("RGB", (80, 40), (index, 12, 210)).save(out, "PNG")
    return out.getvalue()


@pytest.fixture
async def client(db_session, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_root", str(tmp_path))
    monkeypatch.setattr(settings, "chunk_cache_min_free_bytes", 0)
    user = User(username="media-test", password_hash="unused", role="user")
    db_session.add(user)
    await db_session.flush()
    app = FastAPI()
    for router in (tasks.router, jobs.router, data.router, annotations.router):
        app.include_router(router)
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_current_user] = lambda: user
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        yield c


def test_default_layout():
    assert [
        task_media.chunk_size(w, h)
        for w, h in ((1280, 720), (1920, 1080), (2560, 1440), (3840, 2160), (7680, 4320))
    ] == [72, 36, 20, 9, 2]
    assert task_media.segments(1000, 200, 20) == [
        (0, 199),
        (180, 379),
        (360, 559),
        (540, 739),
        (720, 919),
        (900, 999),
    ]


async def test_sample_across_batches(client, db_session, tmp_path):
    r = await client.post(
        "/tasks",
        json=dict(name="test", segment_size=5, overlap=2, bug_tracker="https://example.org/t"),
    )
    task_id = r.json()["id"]
    url = f"/tasks/{task_id}/data"
    for batch in (range(50, 100), range(50)):
        response = await client.post(
            url,
            headers={"Upload-Multiple": "1"},
            files=[("client_files", (f"{i}.png", image(i))) for i in batch],
        )
        assert response.status_code == 202, response.text
    options = dict(
        start_frame=10,
        stop_frame=30,
        frame_filter="step=2",
        image_quality=95,
        use_cache=False,
        chunk_size=2,
        sorting_method="natural",
    )
    result = await client.post(url, json=options, headers={"Upload-Finish": "1"})
    assert result.json()["size"] == 11, result.text
    retry = await client.post(url, json=options, headers={"Upload-Finish": "1"})
    assert retry.json()["rq_id"] == result.json()["rq_id"]
    task = await db_session.get(Task, task_id)
    assert (task.image_quality, task.use_cache, task.data_chunk_size) == (95, False, 2)
    assert (await client.get(f"/tasks/{task_id}")).json()["bug_tracker"] == "https://example.org/t"
    rows = list(
        await db_session.scalars(select(Job).where(Job.task_id == task_id).order_by(Job.id))
    )
    assert [(j.start_frame, j.stop_frame) for j in rows] == [(0, 4), (3, 7), (6, 10)]
    assert (await client.get(f"/jobs/{rows[1].id}")).json()["data_chunk_size"] == 2
    base = f"/jobs/{rows[1].id}/data"
    meta = (await client.get(base + "/meta")).json()
    assert (meta["start_frame"], meta["stop_frame"], meta["frame_filter"]) == (16, 24, "step=2")
    assert [f["name"] for f in meta["frames"]] == ["16.png", "18.png", "20.png", "22.png", "24.png"]
    assert meta == (await client.get(base + "/meta")).json()
    raw = await client.get(base + "?quality=original&index=2")
    with zipfile.ZipFile(io.BytesIO(raw.content)) as z:
        assert len(z.namelist()) == 1 and z.read(z.namelist()[0]) == image(24)
    compressed = await client.get(base + "?quality=compressed&index=1")
    with zipfile.ZipFile(io.BytesIO(compressed.content)) as z:
        assert len(z.namelist()) == 2
        assert Image.open(io.BytesIO(z.read(z.namelist()[0]))).format == "JPEG"
    assert not list(tmp_path.rglob("*.zip"))
    assert (await client.get(base + "?index=3")).status_code == 404


@pytest.mark.parametrize(
    "method,first", [("natural", "2.png"), ("lexicographical", "10.png"), ("predefined", "20.png")]
)
async def test_explicit_zero(client, method, first):
    tid = (await client.post("/tasks", json={"name": "test"})).json()["id"]
    url = f"/tasks/{tid}/data"
    result = await client.post(
        url,
        data={"stop_frame": "0", "sorting_method": method, "use_cache": "false"},
        files=[("client_files", (f"{i}.png", image(i))) for i in [20, 2, 10]],
    )
    assert result.json()["size"] == 1
    meta = (await client.get(url + "/meta")).json()
    assert meta["frames"][0]["name"] == first
    assert meta["chunk_size"] == 72


async def test_chunk_cache(client, db_session, monkeypatch, tmp_path):
    tid = (await client.post("/tasks", json={"name": "test"})).json()["id"]
    response = await client.post(
        f"/tasks/{tid}/data",
        data={"chunk_size": "8"},
        files=[("client_files", (f"{i:02}.png", image(i))) for i in range(100)],
    )
    assert response.status_code == 202
    task = await db_session.get(Task, tid)
    job = await db_session.scalar(select(Job).where(Job.task_id == tid))
    assets = list(
        await db_session.scalars(select(Asset).where(Asset.task_id == tid).order_by(Asset.frame))
    )
    calls = []
    original = chunks._pack

    def pack(*args):
        calls.append(True)
        return original(*args)

    monkeypatch.setattr(chunks, "_pack", pack)
    results = await asyncio.gather(
        *(chunks.get(task, job, assets[:8], "compressed") for _ in range(4))
    )
    assert len(calls) == 1 and len(set(results)) == 1
    cache = next(tmp_path.rglob("*.zip"))
    cache.write_bytes(b"interrupted")
    await chunks.get(task, job, assets[:8], "compressed")
    assert len(calls) == 2
    monkeypatch.setattr(settings, "chunk_cache_bytes", len(results[0]) + 512)
    for index in range(13):
        result = await client.get(f"/jobs/{job.id}/data?index={index}")
        with zipfile.ZipFile(io.BytesIO(result.content)) as z:
            assert len(z.namelist()) == (4 if index == 12 else 8)
        assert sum(f.stat().st_size for f in tmp_path.rglob("*.zip")) <= settings.chunk_cache_bytes
    await chunks.remove([tid])
    monkeypatch.setattr(settings, "chunk_cache_min_free_bytes", 2**60)
    await chunks.get(task, job, assets[:8], "compressed")
    assert not list(tmp_path.rglob("*.zip"))


async def test_restore_sampled_task(client, db_session):
    tid = (
        await client.post("/tasks", json=dict(name="sampled", segment_size=3, overlap=1))
    ).json()["id"]
    r = await client.post(
        f"/tasks/{tid}/data",
        data=dict(start_frame="1", frame_filter="step=2", chunk_size="2", use_cache="false"),
        files=[("client_files", (f"{i}.png", image(i))) for i in range(10)],
    )
    assert r.status_code == 202, r.text
    original = await db_session.get(Task, tid)
    out = await backup.export_task(db_session, original)
    await backup.import_task(db_session, owner_id=original.owner_id, archive=out.zip_path)
    await db_session.flush()
    other = await db_session.scalar(select(Task).where(Task.id != tid, Task.name == "sampled"))
    assert (
        other.start_frame,
        other.stop_frame,
        other.frame_filter,
        other.data_chunk_size,
        other.use_cache,
    ) == (1, 9, "step=2", 2, False)
    assert list(
        await db_session.scalars(
            select(Asset.name).where(Asset.task_id == other.id).order_by(Asset.frame)
        )
    ) == ["1.png", "3.png", "5.png", "7.png", "9.png"]
    assert list(
        (
            await db_session.execute(
                select(Job.start_frame, Job.stop_frame)
                .where(Job.task_id == other.id)
                .order_by(Job.id)
            )
        ).all()
    ) == [(0, 2), (2, 4)]


@pytest.mark.parametrize(
    "opts",
    [
        {"frame_filter": "step=0"},
        {"chunk_size": 0},
        {"start_frame": 3},
        {"stop_frame": 2},
        {"image_quality": 101},
        {"start_frame": 0.2},
    ],
)
async def test_bad_options_do_not_finish(client, db_session, opts):
    tid = (await client.post("/tasks", json={"name": "invalid"})).json()["id"]
    url = f"/tasks/{tid}/data"
    await client.post(
        url, headers={"Upload-Multiple": "1"}, files={"client_files": ("x.png", image(1))}
    )
    result = await client.post(url, headers={"Upload-Finish": "1"}, json=opts)
    assert result.status_code == 400
    assert not await db_session.scalar(select(Job).where(Job.task_id == tid))


@pytest.mark.parametrize("quality", [30, 70, 95])
async def test_quality_and_alpha(quality, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_root", str(tmp_path))
    source = Image.effect_noise((80, 60), 65)
    source.save(tmp_path / "0.png")
    Image.new("RGBA", (80, 60), (10, 20, 30, 100)).save(tmp_path / "1.png")
    assets = [Asset(frame=i, rel_path=f"{i}.png") for i in range(2)]
    with zipfile.ZipFile(io.BytesIO(chunks._pack(assets, quality))) as z:
        encoded = Image.open(io.BytesIO(z.read(z.namelist()[0])))
        expected = io.BytesIO()
        source.convert("RGB").save(expected, "JPEG", quality=quality)
        assert encoded.quantization == Image.open(io.BytesIO(expected.getvalue())).quantization
        assert Image.open(io.BytesIO(z.read(z.namelist()[1]))).getpixel((0, 0))[3] == 100
    assert Image.open(tmp_path / "0.png").format == "PNG"


@pytest.mark.parametrize("shared", [True, False])
async def test_zip_order(client, tmp_path, monkeypatch, shared):
    monkeypatch.setattr(settings, "share_root", str(tmp_path))
    archive = tmp_path / "test.zip"
    with zipfile.ZipFile(archive, "w") as z:
        for index in [3, 1, 2]:
            z.writestr(f"{index}.png", image(index))
    tid = (await client.post("/tasks", json={"name": "archive"})).json()["id"]
    url = f"/tasks/{tid}/data"
    params = {"sorting_method": "predefined", "chunk_size": "1"}
    if shared:
        r = await client.post(url, data={**params, "server_files[0]": "test.zip"})
    else:
        r = await client.post(
            url, data=params, files={"client_files": ("test.zip", archive.read_bytes())}
        )
    assert r.status_code == 202, r.text
    meta = (await client.get(url + "/meta")).json()
    assert [row["name"] for row in meta["frames"]] == ["3.png", "1.png", "2.png"]
    assert meta["chunk_size"] == 1


async def test_overlap_annotations_and_backup(client, db_session):
    result = await client.post(
        "/tasks",
        json=dict(name="overlap", labels=[{"name": "Car"}], segment_size=3, overlap=1),
    )
    tid = result.json()["id"]
    await client.post(
        f"/tasks/{tid}/data",
        data={"sorting_method": "random", "chunk_size": "2"},
        files=[("client_files", (f"{i}.png", image(i))) for i in range(5)],
    )
    task = await db_session.get(Task, tid)
    label = await db_session.scalar(select(Label).where(Label.task_id == tid))
    mapping = await inference._label_map(
        db_session, task, {"vehicle": {"name": "Car"}}, Model(labels=["vehicle"])
    )
    assert mapping == {"vehicle": label.id}
    rows = await inference._collect_frames(db_session, task)
    assert [len(row["job_ids"]) for row in rows] == [1, 1, 2, 1, 1]
    jobs = list(await db_session.scalars(select(Job).where(Job.task_id == tid).order_by(Job.id)))
    for i, job in enumerate(jobs):
        boxes = [[1, 2, 11, 12], [25 + i * 20, 5, 35 + i * 20, 15]]
        response = await client.put(
            f"/jobs/{job.id}/annotations",
            json={"shapes": [dict(label_id=label.id, frame=2, points=pts) for pts in boxes]},
        )
        assert [s["points"] for s in response.json()["shapes"]] == boxes
    merged = await yolo._frame_rows(db_session, [task], jobs)
    assert len(merged[2]["shapes"]) == 3
    archive = await backup.export_task(db_session, task)
    await backup.import_task(db_session, owner_id=task.owner_id, archive=archive.zip_path)
    await db_session.flush()
    other = await db_session.scalar(select(Task).where(Task.id != tid, Task.name == "overlap"))
    restored = await inference._collect_frames(db_session, other)
    assert [r["asset"].name for r in restored] == [r["asset"].name for r in rows]
    assert [s.points for s in restored[2]["shapes"]] == [s.points for s in merged[2]["shapes"]]
    for job_id in restored[2]["job_ids"]:
        assert len((await client.get(f"/jobs/{job_id}/annotations")).json()["shapes"]) == 2


def test_overlap_matches_each_object_once():
    def shape(points, kind="rectangle", label=1):
        return LabeledShape(points=points, type=kind, label_id=label, frame=2)

    box = shape([0, 0, 20, 20])
    near = shape([1, 0, 21, 20])
    far = shape([8, 0, 28, 20])
    other = shape(box.points, label=2)
    assert overlap.merge([box], [near, far, other]) == [box, far, other]
    assert len(overlap.merge([box], [near, near])) == 2
    assert overlap.merge([near, far], [box]) == [near, far]
    concave = shape([0, 0, 10, 0, 10, 4, 4, 4, 4, 10, 0, 10], "polygon")
    similar = shape([0, 0, 9, 0, 9, 4, 4, 4, 4, 9, 0, 9], "polygon")
    assert overlap.merge([concave], [similar]) == [concave]
    assert sorted(overlap._assignment([[0.1, 0.2], [0.15, 1.0]])) == [(0, 1), (1, 0)]
