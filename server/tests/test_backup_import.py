"""备份导入的格式契约测试（纯函数 + zip 级，不依赖数据库）。

覆盖的是「读上游 CVAT 备份」最容易出错的地方：字段白名单、分段推算、manifest 定序、
annotations 容器双形态。真实项目备份（2.59）的端到端导入在本地用实际 zip 验证过。
"""

from __future__ import annotations

import io
import json
import zipfile

import pytest

from app.services import backup


def _zip(files: dict[str, bytes]) -> zipfile.ZipFile:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    buffer.seek(0)
    return zipfile.ZipFile(buffer)


def _manifest(names: list[str]) -> bytes:
    lines = [json.dumps({"version": "1.1"}), json.dumps({"type": "images"})]
    for name in names:
        stem, _, ext = name.rpartition(".")
        lines.append(json.dumps({"name": stem, "extension": f".{ext}", "width": 10, "height": 10}))
    return ("\n".join(lines) + "\n").encode()


def test_prepare_meta_keeps_only_whitelist():
    raw = {
        "version": "1.0",
        "jobs": [],
        "segment_size": 48,
        "name": "t",
        "status": "annotation",
        "subset": "",
        "labels": [],
        "bug_tracker": "",
    }
    meta = backup._prepare_meta(backup._TASK_META_FIELDS, dict(raw))
    assert set(meta) == {"name", "bug_tracker", "status", "subset", "labels"}


def test_calculate_segment_size():
    size, overlap = backup._calculate_segment_size(
        [{"start_frame": 0, "stop_frame": 47, "type": "annotation"}]
    )
    assert (size, overlap) == (48, 0)

    size, overlap = backup._calculate_segment_size(
        [
            {"start_frame": 0, "stop_frame": 47},
            {"start_frame": 40, "stop_frame": 99},
        ]
    )
    assert (size, overlap) == (48, 8)


def test_calculate_segment_size_ignores_gt_jobs():
    size, overlap = backup._calculate_segment_size(
        [
            {"start_frame": 0, "stop_frame": 9, "type": "annotation"},
            {"start_frame": 0, "stop_frame": 9, "type": "ground_truth"},
        ]
    )
    assert (size, overlap) == (10, 0)


def test_parse_segment_frames_rejects_mismatch():
    with pytest.raises(backup.BackupError):
        backup._parse_segment_frames(
            [{"start_frame": 0, "stop_frame": 2, "files": ["a.jpg", "b.jpg"]}]
        )

    with pytest.raises(backup.BackupError):
        backup._parse_segment_frames([{"start_frame": 0, "stop_frame": 2}])


def test_manifest_entries_skips_header_lines():
    zf = _zip({"task_0/data/manifest.jsonl": _manifest(["b.jpg", "a.jpg"])})
    entries = backup._manifest_entries(zf, "task_0/")
    assert [f"{e['name']}{e['extension']}" for e in entries] == ["b.jpg", "a.jpg"]

    assert backup._manifest_entries(zf, "missing/") == []


def test_plan_media_follows_manifest_not_natural_order():
    # manifest 顺序是 lexicographical：img10 排在 img9 前面，自然序会反过来
    names = ["img10.jpg", "img9.jpg"]
    files = {f"task_0/data/{name}": name.encode() for name in names}
    files["task_0/data/manifest.jsonl"] = _manifest(names)
    zf = _zip(files)
    pool, ignored = backup._collect_media(zf, "task_0/")
    assert ignored == []

    plan, missing = backup._plan_media(
        backup._manifest_entries(zf, "task_0/"), pool, fallback_order=[]
    )
    assert missing == []
    assert [name for name, _ in plan] == names
    assert [data for _, data in plan] == [b"img10.jpg", b"img9.jpg"]


def test_plan_media_expands_nested_archive():
    inner = io.BytesIO()
    with zipfile.ZipFile(inner, "w") as nested:
        nested.writestr("shots/b.jpg", b"B")
        nested.writestr("shots/a.jpg", b"A")
    zf = _zip(
        {
            "task_0/data/manifest.jsonl": _manifest(["shots/b.jpg", "shots/a.jpg"]),
            "task_0/data/upload.zip": inner.getvalue(),
        }
    )
    pool, _ = backup._collect_media(zf, "task_0/")
    plan, missing = backup._plan_media(
        backup._manifest_entries(zf, "task_0/"), pool, fallback_order=[]
    )
    assert missing == []
    assert [data for _, data in plan] == [b"B", b"A"]


def test_collect_media_ignores_related_images():
    zf = _zip(
        {
            "task_0/data/a.jpg": b"A",
            "task_0/data/related_images/a.jpg/frame_000000.jpg": b"R",
            "task_0/data/manifest.jsonl": _manifest(["a.jpg"]),
        }
    )
    pool, ignored = backup._collect_media(zf, "task_0/")
    assert set(pool) == {"a.jpg"}
    assert ignored == []


def test_annotation_payloads_accepts_array_and_object():
    array = [{"shapes": [1]}, {"shapes": []}]
    assert backup._annotation_payloads(array) == array

    mapping = {"1": {"shapes": []}, "0": {"shapes": [1]}}
    assert backup._annotation_payloads(mapping) == [{"shapes": [1]}, {"shapes": []}]

    assert backup._annotation_payloads({}) == []

    with pytest.raises(backup.BackupError):
        backup._annotation_payloads("nope")
