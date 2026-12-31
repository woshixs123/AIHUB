"""CVAT YOLO 分割导入和分层划分的回归测试。"""

import io
import json
import zipfile

import httpx
import pytest
from fastapi import FastAPI
from PIL import Image
from sqlalchemy import select

from app.api.deps import get_current_user
from app.api.v1 import datasets, server
from app.core.config import settings
from app.db.base import get_db
from app.models import Job, LabeledShape, Project, User
from app.services import stratify, yolo

SEG = "Ultralytics YOLO Segmentation 1.0"
OBB = "Ultralytics YOLO Oriented Bounding Boxes 1.0"
DETECT = "Ultralytics YOLO Detection 1.0"
QUAD = "0 0.2 0.2 0.6 0.2 0.6 0.8 0.2 0.8"


def sample_zip(line, *, images=True):
    image = io.BytesIO()
    Image.new("RGB", (200, 100)).save(image, format="PNG")
    blob = io.BytesIO()
    with zipfile.ZipFile(blob, "w") as z:
        z.writestr("data.yaml", 'path: .\nnames:\n  0: "\\u5212\\u75d5"\ntrain: train.txt\n')
        z.writestr("train.txt", "".join(f"./images/train/{i}.png\n" for i in range(10)))
        for i in range(10):
            if images:
                z.writestr(f"images/train/{i}.png", image.getvalue())
            if i < 5:
                z.writestr(f"labels/train/{i}.txt", line)
    return {"file": ("sample.zip", blob.getvalue(), "application/zip")}


@pytest.fixture
async def api(db_session, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_root", str(tmp_path))
    monkeypatch.setattr(settings, "datasets_root", str(tmp_path / "sets"))
    monkeypatch.setattr(datasets, "IMPORT_TMP", tmp_path / "imports")
    owner = User(username="yolo-regression", password_hash="x", role="superuser")
    db_session.add(owner)
    await db_session.flush()
    project = Project(name="YOLO", owner_id=owner.id)
    db_session.add(project)
    await db_session.flush()
    app = FastAPI()
    app.include_router(datasets.router)
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_current_user] = lambda: owner
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        yield client, project.id


async def test_project_polygons_and_background_without_job_completion(api, db_session):
    client, pid = api
    formats = await server.annotation_formats()
    assert {item["name"] for item in formats["importers"]} == {
        SEG, DETECT, OBB, "Ultralytics YOLO Pose 1.0", "Ultralytics YOLO Classification 1.0"
    }
    response = await client.post(
        f"/projects/{pid}/dataset", params={"format": SEG}, files=sample_zip(QUAD)
    )
    assert response.status_code == 202, response.text
    assert response.json()["labels"] == ["划痕"]
    assert response.json()["shapes"] == 5
    job = await db_session.scalar(select(Job).where(Job.task_id == response.json()["task_id"]))
    assert job.state == "new"
    shape = await db_session.scalar(select(LabeledShape).where(LabeledShape.job_id == job.id))
    assert shape.type == "polygon"
    assert shape.points == pytest.approx([40, 20, 120, 20, 120, 80, 40, 80])
    shape.occluded = True
    await db_session.flush()
    for options, total, val in [({}, 10, 2), ({"include_empty": False}, 5, 1)]:
        result = await yolo.export_dataset(
            db_session, source_type="project", source_id=pid, save_images=True,
            scheme="segment", **options,
        )
        assert result.image_count == total
        assert result.split == {"train": total - val, "val": val}
        assert result.shape_count == 5
        manifest = json.loads((result.export_dir / "manifest.json").read_text(encoding="utf8"))
        assert manifest["format"] == SEG
        assert manifest["stats"]["class_image_counts"] == [{"train": 4, "val": 1}]
        for frame in manifest["frames"]:
            label = (result.export_dir / "labels" / frame["label"]).read_text().split()
            if frame["boxes"]:
                assert list(map(float, label)) == pytest.approx(list(map(float, QUAD.split())))
            else:
                assert not label and total == 10


async def test_task_and_job_import_by_format_and_reject_wrong_format(api, db_session):
    client, pid = api
    resp = await client.post(
        f"/projects/{pid}/dataset", params={"format": DETECT}, files=sample_zip("0 0.5 0.5 0.2 0.2")
    )
    assert resp.status_code == 202, resp.text
    tid = resp.json()["task_id"]
    job = await db_session.scalar(select(Job).where(Job.task_id == tid))
    query = select(LabeledShape).where(LabeledShape.job_id == job.id)
    rotated = "0 .4 .1 .6 .5 .5 .7 .3 .3"
    for route, fmt, line in [
        (f"jobs/{job.id}", OBB, rotated),
        (f"tasks/{tid}", SEG, rotated + " 42"),
        (f"jobs/{job.id}", SEG, "0 0 0 1 0 1 1 0.5 0.8 0 1"),
    ]:
        resp = await client.post(
            f"/{route}/annotations", params={"format": fmt}, files=sample_zip(line, images=False)
        )
        assert resp.status_code == 202, resp.text
        assert resp.json()["unmatched"] == 0
        shapes = list(await db_session.scalars(query))
        assert len(shapes) == 5
        if fmt == OBB:
            assert shapes[0].type == "rectangle"
            assert shapes[0].rotation == pytest.approx(45)
        else:
            assert shapes[0].type == "polygon"
            assert len(shapes[0].points) == (8 if line.endswith("42") else 10)

    ids = {shape.id for shape in shapes}
    for fmt, line in [(DETECT, QUAD), (SEG, QUAD + "\n0 0.5 0.5 0.4 0.4"), (SEG, "0 nan 0 0 0 1 1")]:
        resp = await client.post(
            f"/tasks/{tid}/annotations", params={"format": fmt}, files=sample_zip(line, images=False)
        )
        assert resp.status_code == 400, resp.text
        assert {s.id for s in await db_session.scalars(query)} == ids


def test_rare_class_coverage_and_singleton_protection():
    images = [{0}] * 97 + [{1}, {1}, {2}]
    flags = stratify.multilabel_split(images, 20)
    assert sum(flags) == 20
    assert sum(flags[97:99]) == 1
    assert not flags[-1]
    assert yolo._pick_val_indices([{i} for i in range(5)] + [set()] * 10, 0.2) == set()
    assert yolo._pick_val_indices(images, 0) == set()
    assert yolo._pick_val_indices([{0, 1}, {0}, {0}, {0}], 0.9) == {1, 2, 3}


async def test_missing_label_in_another_subset_is_background(api, db_session):
    client, pid = api
    archive = io.BytesIO(sample_zip(QUAD)["file"][1])
    with zipfile.ZipFile(archive, "a") as z:
        z.writestr("images/val/0.png", z.read("images/train/0.png"))
    resp = await client.post(
        f"/projects/{pid}/dataset", params={"format": SEG},
        files={"file": ("test.zip", archive.getvalue())},
    )
    assert resp.status_code == 202, resp.text
    assert resp.json()["size"] == 11
    assert resp.json()["shapes"] == 5
    job_id = await db_session.scalar(select(Job.id).where(Job.task_id == resp.json()["task_id"]))
    for shape in await db_session.scalars(select(LabeledShape).where(LabeledShape.job_id == job_id)):
        shape.outside = True
    await db_session.flush()
    with pytest.raises(yolo.DatasetError) as error:
        await yolo.export_dataset(
            db_session, source_type="project", source_id=pid, scheme="segment",
            save_images=False, include_empty=False,
        )
    assert error.value.key == "training.no_annotations"
