"""0.1.3 training and nested annotation integration tests (isolated PostgreSQL)."""

import hashlib
from types import SimpleNamespace as NS
from uuid import uuid4

import pytest
import yaml
from fastapi import HTTPException
from PIL import Image
from sqlalchemy import select

from app.api.v1 import admin, annotations, trainings
from app.core.config import settings
from app.models import Asset, Job, Label, LabeledShape, LabeledTag, Project, Task, User
from app.schemas.engine import LabelOut, LabelWrite
from app.services import backup, inference, labels, skeleton, yolo


@pytest.fixture
async def sample(db_session, tmp_path, monkeypatch):
    db = db_session
    for key in ("data_root", "datasets_root"):
        monkeypatch.setattr(settings, key, str(tmp_path))
    user = User(username=uuid4().hex, password_hash="!", role="superuser")
    db.add(user)
    await db.flush()
    project = Project(name="demo", owner_id=user.id)
    db.add(project)
    await db.flush()
    task = Task(
        name="demo",
        size=5,
        project_id=project.id,
        owner_id=user.id,
        stop_frame=4,
        deleted_frames=[4],
    )
    db.add(task)
    await db.flush()
    job = Job(task_id=task.id, start_frame=0, stop_frame=4)
    db.add(job)
    for i in range(5):
        file = tmp_path / f"{i}.png"
        Image.new("RGB", (100, 100), (0, 0, i)).save(file)
        db.add(
            Asset(
                task_id=task.id,
                frame=i,
                name=file.name,
                rel_path=file.name,
                sha256=hashlib.sha256(file.read_bytes()).hexdigest(),
                width=100,
                height=100,
            )
        )
    await db.flush()
    return db, project, task, job, user


async def test_total_images(sample):
    db, _, task, _, _ = sample
    before = await admin._counts(db)
    task.deleted_frames = []
    await db.flush()
    assert (await admin._counts(db))["images"] == before["images"] + 1


async def test_skeleton_crud_backup_export(sample):
    db, project, task, job, user = sample
    req = LabelWrite(
        name="person",
        type="skeleton",
        sublabels=[LabelWrite(name=name, type="points") for name in skeleton.COCO],
    )
    (root,) = await labels.create_labels(db, [req], project=project)
    assert len(LabelOut.model_validate(root).sublabels) == 17
    model = NS(labels=["person"], metrics={"task": "pose", "keypoints": {"0": skeleton.COCO}})
    mapping = await inference._label_map(db, task, None, model)
    detection = dict(
        type="skeleton",
        points=[],
        rotation=0,
        label_name="person",
        confidence=0.8,
        elements=[
            dict(points=[x, y], occluded=i == 1, outside=i == 2)
            for i, (x, y) in enumerate(skeleton.XY)
        ],
    )
    (row,) = inference.mapped([detection], mapping, 0, "pose")
    res = await annotations.patch_annotations(job.id, {"shapes": [row]}, db, user, "create")
    created = res["shapes"][0]
    assert len(created["elements"]) == 17
    created["elements"][0]["points"] = [1, 2]
    await annotations.patch_annotations(
        job.id, {"version": 1, "shapes": [created]}, db, user, "update"
    )
    saved = await annotations.get_annotations(job.id, db, user)
    assert len(saved["shapes"]) == 1 and saved["shapes"][0]["elements"][0]["points"] == [1, 2]
    result = await yolo.export_dataset(
        db, source_type="task", source_id=task.id, save_images=True, scheme="pose"
    )
    assert (
        yaml.safe_load((result.export_dir / "data.yaml").read_text("utf8"))["flip_idx"]
        == skeleton.FLIP
    )
    target = Project(name="target", owner_id=user.id)
    db.add(target)
    await db.flush()
    loaded = await yolo.import_dataset_zip(
        db,
        project=target,
        filename="pose.zip",
        owner=user,
        data=result.zip_path.read_bytes(),
        scheme="pose",
    )
    assert loaded.shapes == 1
    imported = await db.scalar(select(Job).where(Job.task_id == loaded.task_id))
    points = (await annotations.get_annotations(imported.id, db, user))["shapes"][0]["elements"]
    assert len(points) == 17 and points[1]["occluded"] and points[2]["outside"]
    meta, content, _ = await backup._task_archive_payload(db, task)
    restored = Project(name="restore", owner_id=user.id)
    db.add(restored)
    await db.flush()
    lookup = await backup._create_labels(db, meta["labels"], project_id=restored.id)
    other = Task(name="other", project_id=restored.id, owner_id=user.id, size=5, stop_frame=4)
    db.add(other)
    await db.flush()
    other_job = Job(task_id=other.id, start_frame=0, stop_frame=4)
    db.add(other_job)
    await db.flush()
    assert (await backup._import_annotations(db, [other_job], [content["0"]], lookup, 5))[0] == 1
    assert (
        len((await annotations.get_annotations(other_job.id, db, user))["shapes"][0]["elements"])
        == 17
    )
    await annotations.patch_annotations(
        job.id, {"version": 2, "shapes": [created]}, db, user, "delete"
    )
    assert not (await db.scalars(select(LabeledShape).where(LabeledShape.job_id == job.id))).all()


async def test_cls_roundtrip(sample, tmp_path):
    db, project, task, job, user = sample
    for i, name in enumerate(["安全帽", "A/B"]):
        label = Label(project_id=project.id, type="tag", name=name)
        db.add(label)
        await db.flush()
        for frame in [2 * i, 2 * i, 2 * i + 1]:
            db.add(LabeledTag(frame=frame, job_id=job.id, label_id=label.id))
    await db.flush()
    summary = await trainings.preview(db, user, project.id, "classify")
    assert summary["distribution"] == {"安全帽": 2, "A/B": 2}
    options = dict(source_type="task", source_id=task.id, save_images=True, scheme="classify")
    result = await yolo.export_dataset(db, training_dir=tmp_path / "train_ds", **options)
    assert result.storage_stats["linked_images"] == 4 and result.split == {"train": 2, "val": 2}
    assert not (result.export_dir / "data.yaml").exists()
    target = Project(name="target", owner_id=user.id)
    db.add(target)
    await db.flush()
    loaded = await yolo.import_dataset_zip(
        db,
        project=target,
        filename="classes.zip",
        owner=user,
        data=result.zip_path.read_bytes(),
        scheme="classify",
    )
    assert loaded.shapes == 4 and loaded.labels == ["安全帽", "A/B"]
    db.add(LabeledTag(frame=0, job_id=job.id, label_id=label.id))
    await db.flush()
    with pytest.raises(yolo.DatasetError, match="0"):
        await yolo.export_dataset(db, **options)


def test_copy_once(tmp_path, monkeypatch):
    a = tmp_path / "a"
    a.write_bytes(b"data")
    warnings = []
    stats = yolo._LinkStats(on_copy=lambda: warnings.append(1))
    assert yolo._link_or_copy(a, tmp_path / "same", stats)
    assert a.samefile(tmp_path / "same")

    def fail(*_):
        raise OSError("cross volume")

    monkeypatch.setattr(yolo.os, "link", fail)
    for i in range(2):
        assert yolo._link_or_copy(a, tmp_path / str(i), stats)
    assert warnings == [1] and stats.copied_files == 2 and stats.copied_bytes == 8
    monkeypatch.setattr(yolo.shutil, "disk_usage", lambda _: NS(free=1))
    with pytest.raises(yolo.DatasetError):
        yolo._link_or_copy(a, tmp_path / "full", stats)


@pytest.mark.parametrize(
    "unsafe", ["<script>bad</script>", "<image />", "<circle data-node-id='5'/>"]
)
def test_svg_rejects_invalid(unsafe):
    with pytest.raises(HTTPException):
        skeleton.safe_svg(unsafe, [NS(id=1, name="point")])


def test_classify_no_leakage():
    def row(i):
        return (dict(task_id=1, frame=i, asset=NS(sha256=str(i))), None, 1, 1, ["0"])

    split = yolo._classification_split([row(1), row(1), row(2)], ["test"], 0.2, True)
    assert (0 in split) == (1 in split)
    with pytest.raises(yolo.DatasetError):
        yolo._classification_split([row(1), row(1)], ["test"], 0.2, True)
