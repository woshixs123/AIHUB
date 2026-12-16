"""多任务项目导出目录结构的回归测试。

ultralytics 只按 data.yaml 里的相对路径找图（images/train、images/val）。
旧实现把多任务项目的帧写进 images/task{id}/train 等子目录，导致训练启动前
直接报 `images not found, missing path .../images/val`。这里钉住修复后的结构：
所有图片/标签都落在 images|labels/{train,val} 下，跨任务用 task{id}_ 文件名前缀
区分，manifest 与 data.yaml 的路径都能在磁盘上找到。
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models import Asset, Job, Label, LabeledShape, Project, Task, User
from app.services import yolo


@pytest.fixture
def roots(tmp_path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    data = tmp_path / "data"
    datasets = tmp_path / "datasets"
    (data / "images").mkdir(parents=True)
    datasets.mkdir()
    monkeypatch.setattr(settings, "data_root", str(data), raising=False)
    monkeypatch.setattr(settings, "datasets_root", str(datasets), raising=False)
    return data, datasets


async def test_multi_task_project_export_uses_flat_split_dirs_and_task_prefix(
    db_session: AsyncSession, roots: tuple[Path, Path]
) -> None:
    data, _ = roots
    owner = User(
        username=f"export-owner-{uuid.uuid4().hex[:8]}",
        password_hash="x",
        role="user",
    )
    db_session.add(owner)
    await db_session.flush()

    project = Project(name=f"multi-{uuid.uuid4().hex[:8]}", owner_id=owner.id)
    db_session.add(project)
    await db_session.flush()

    label = Label(
        project_id=project.id,
        name="crack",
        color="#ff0000",
        type="rectangle",
    )
    db_session.add(label)
    await db_session.flush()

    tasks: list[Task] = []
    for task_index in (1, 2):
        task = Task(
            name=f"task-{task_index}",
            project_id=project.id,
            owner_id=owner.id,
            size=6,
            stop_frame=5,
        )
        db_session.add(task)
        await db_session.flush()
        tasks.append(task)

        job = Job(task_id=task.id, start_frame=0, stop_frame=5)
        db_session.add(job)
        await db_session.flush()

        for frame in range(6):
            # 故意让两个任务的原始文件名相同，验证前缀避免互相覆盖
            sha = f"{task_index * 100 + frame:064x}"
            rel_path = f"images/{sha[:2]}/{sha}.jpg"
            src = data / rel_path
            src.parent.mkdir(parents=True, exist_ok=True)
            src.write_bytes(b"fake-image")
            db_session.add(
                Asset(
                    task_id=task.id,
                    frame=frame,
                    name=f"frame_{frame}.jpg",
                    rel_path=rel_path,
                    sha256=sha,
                    width=100,
                    height=50,
                )
            )
            db_session.add(
                LabeledShape(
                    job_id=job.id,
                    label_id=label.id,
                    type="rectangle",
                    frame=frame,
                    points=[10, 10, 40, 30],
                )
            )
    await db_session.commit()

    result = await yolo.export_dataset(
        db_session,
        source_type="project",
        source_id=project.id,
        save_images=True,
    )

    export_dir = result.export_dir
    yaml_text = (export_dir / "data.yaml").read_text(encoding="utf-8")
    assert 'train: "images/train"' in yaml_text
    assert 'val: "images/val"' in yaml_text

    # ultralytics 按 data.yaml 找的路径必须真实存在，且不能再有 task{id} 子目录
    assert (export_dir / "images" / "train").is_dir()
    assert (export_dir / "images" / "val").is_dir()
    assert not list((export_dir / "images").glob("task*"))
    assert not list((export_dir / "labels").glob("task*"))

    manifest = json.loads((export_dir / "manifest.json").read_text(encoding="utf-8"))
    split = manifest["stats"]["split"]
    assert split["val"] > 0
    assert split["train"] + split["val"] == 12

    images: set[str] = set()
    for frame in manifest["frames"]:
        image_path = export_dir / "images" / frame["image"]
        label_path = export_dir / "labels" / frame["label"]
        assert image_path.is_file(), frame["image"]
        assert label_path.is_file(), frame["label"]
        assert Path(frame["image"]).parts[0] == frame["split"]
        assert Path(frame["label"]).parts[0] == frame["split"]
        assert image_path.stem.startswith(f"task{tasks[0].id}_") or image_path.stem.startswith(
            f"task{tasks[1].id}_"
        )
        assert image_path.stem == label_path.stem
        assert label_path.read_text(encoding="utf-8").startswith("0 ")
        images.add(image_path.name)

    assert len(images) == 12, "两个任务的同名原始文件不能互相覆盖"
    assert f"task{tasks[0].id}_frame_0.jpg" in images
    assert f"task{tasks[1].id}_frame_0.jpg" in images
    assert result.image_count == 12
