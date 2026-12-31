from types import SimpleNamespace

import numpy as np
import pytest

from app.services import inference, roi, sam, yolo


def convert(mask, scheme="segment"):
    stats = dict(extra_contours=0, holes_lost=0, degenerate_contours=0)
    lines, reason = yolo._mask_lines(
        sam.mask_to_cvat_rle(mask), 2, *mask.shape[::-1], scheme, stats
    )
    return lines, reason, stats


def test_masks_with_holes_and_islands():
    mask = np.zeros((16, 24), dtype=bool)
    mask[:10, :10] = mask[12:, 20:] = True
    mask[3:6, 3:6] = False
    lines, reason, stats = convert(mask)
    assert reason is None and len(lines) == 2
    assert stats["holes_lost"] == stats["extra_contours"] == 1
    assert all(
        row.startswith("2 ") and all(0 <= float(n) <= 1 for n in row.split()[1:]) for row in lines
    )
    assert convert(mask, "detect")[0] == ["2 0.500000 0.500000 1.000000 1.000000"]
    assert len(convert(mask, "obb")[0][0].split()) == 9
    mask.fill(False)
    assert convert(mask)[1] == "empty_mask"
    mask[0, 0] = True
    assert convert(mask)[1] == "degenerate_mask"


@pytest.mark.parametrize(
    "points", [[0, 2, 0, 0, 2, 2], [-1, 0, 0, 0, 0], [0, 9, 0, 0, 2, 5], [1.5, 0, 0, 0, 0]]
)
def test_bad_masks(points):
    with pytest.raises(ValueError):
        yolo._mask_lines(points, 0, 3, 3, "segment", {})


@pytest.mark.parametrize(
    "region", [[1, 1, 1, 3], [0, 0, 4, 5], [False, 0, 2, 2], [0.5, 1, 2, 2], []]
)
def test_invalid_roi(region):
    with pytest.raises(inference.InferenceError):
        inference.checked_roi(region, 5, 4, 4)


def test_roi_offsets_and_protection(monkeypatch):
    region = [3, 4, 8, 10]
    assert roi.crop(np.zeros((10, 12, 3)), region).shape == (6, 5, 3)
    assert roi.restore([0, 2, 0, 0, 1, 0], region, mask=True) == [0, 2, 3, 4, 4, 4]
    assert roi.restore([0, 0, 5, 6], region) == region
    for task, cleanup in (("classify", False), ("segment", True)):
        with pytest.raises(inference.InferenceError):
            inference.checked_roi(region, 0, 10, 10, task, cleanup)
    monkeypatch.setattr(sam, "engine_for", lambda _: SimpleNamespace(segment=lambda *a, **kw: kw))
    args = sam.segment(
        "x",
        "file",
        0,
        pos_points=[[5, 5]],
        neg_points=[[3, 4]],
        obj_bbox=[[3, 4], [8, 10]],
        roi=region,
    )
    assert args["points"].tolist() == [[[0, 0], [5, 6], [2, 1], [0, 0]]]
    assert args["roi"] == tuple(region)
    with pytest.raises(sam.SamError):
        sam.segment("x", "file", 0, pos_points=[[1, 1]], roi=region)


def test_mixed_export_and_empty_protection(tmp_path):
    import json

    from PIL import Image

    path = tmp_path / "a.png"
    Image.new("RGB", (24, 16)).save(path)
    mask = np.zeros((16, 24), dtype=bool)
    mask[:10, :10] = mask[12:, 20:] = True
    mask[3:6, 3:6] = False
    shape = SimpleNamespace(
        id=6, type="mask", label_id=1, points=sam.mask_to_cvat_rle(mask), outside=False
    )
    polygon = SimpleNamespace(
        id=7, type="polygon", label_id=2, points=[0, 0, 4, 2, 2, 5], outside=False
    )
    rows = [
        dict(
            frame=n,
            task_id=42,
            job_id=23,
            shapes=shapes,
            asset=SimpleNamespace(
                frame=n, name=f"{n}.png", rel_path=str(path), width=24, height=16
            ),
        )
        for n, shapes in enumerate([[shape, polygon], []])
    ]

    def export(name, include):
        yolo._write_export(
            rows,
            ["mask", "polygon"],
            {1: 0, 2: 1},
            "task",
            42,
            "test",
            "segment",
            None,
            None,
            0,
            include,
            True,
            False,
            tmp_path / name,
        )
        return json.loads((tmp_path / name / "manifest.json").read_text("utf8"))

    manifest = export("mixed", True)
    assert manifest["stats"]["images"] == 2 and manifest["stats"]["boxes"] == 3
    assert manifest["stats"]["conversion"]["converted"] == 2 and manifest["warnings"]
    assert shape.points == sam.mask_to_cvat_rle(mask)
    rows[0]["shapes"] = [shape]
    assert export("pure", False)["stats"]["images"] == 1
    for points, code in [
        ([0, 1, 0, 0, 0, 0], "dataset.conversion_failed"),
        ([99, 0, 0, 0, 0], "dataset.invalid_mask"),
    ]:
        shape.points = points
        with pytest.raises(yolo.DatasetError) as error:
            export("failed", True)
        assert error.value.key == code


def test_unexpected_geometry_rejected():
    with pytest.raises(inference.InferenceError):
        list(inference.mapped([dict(type="rectangle", label_name="cat")], {"cat": 2}, 0, "segment"))


def test_public_docs_schema():
    from app.main import app

    paths = app.openapi()["paths"]
    license = paths["/api/server/license"]["get"]
    assert "text/plain" in license["responses"]["200"]["content"]
    assert "/api/server/license/" not in paths
    log = paths["/api/server/changelog"]["get"]
    assert "ETag" in log["responses"]["200"]["headers"]
    assert "304" in log["responses"]
    assert {"lang", "page", "page_size", "If-None-Match"} <= {p["name"] for p in log["parameters"]}
