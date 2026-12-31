"""数据集导出格式（Detection / Segmentation / OBB）的纯函数层用例。

对齐的上游事实（`cvat-src/cvat/apps/dataset_manager/formats/yolo.py` +
`site/content/en/docs/dataset_management/formats/format-yolo-ultralytics.md`）：

- Detection：`cls cx cy rw rh`
- Segmentation：`cls x1 y1 x2 y2 ...`
- Oriented boxes：`cls x1 y1 x2 y2 x3 y3 x4 y4`

上游还导出 Detection Track / Pose / Classification，但本项目没有 track 字段、
没有骨架标签、也没有图级分类目录，所以只提供上面三种（理由见 plan-16.md）。
"""

from __future__ import annotations

import pytest

from app.models import LabeledShape
from app.services import yolo


def _shape(kind: str, points: list[float], rotation: float = 0.0) -> LabeledShape:
    """只用于几何计算的对象；不入库，所以不受外键约束影响。"""
    return LabeledShape(
        label_id=1,
        frame=0,
        type=kind,
        points=points,
        rotation=rotation,
    )


# --------------------------------------------------------------------------- #
# 格式注册表
# --------------------------------------------------------------------------- #


def test_formats_match_upstream_names():
    names = [item.name for item in yolo.FORMATS]
    assert names == [
        "Ultralytics YOLO Detection 1.0",
        "Ultralytics YOLO Segmentation 1.0",
        "Ultralytics YOLO Oriented Bounding Boxes 1.0",
        "Ultralytics YOLO Pose 1.0",
        "Ultralytics YOLO Classification 1.0",
    ]
    assert {item.scheme for item in yolo.FORMATS} == set(yolo._SCHEMES)


def test_resolve_format_defaults_and_legacy():
    # 老前端/老请求带的是 "YOLO 1.1"，仍按检测处理
    assert yolo.resolve_format(None).scheme == "detect"
    assert yolo.resolve_format("").scheme == "detect"
    assert yolo.resolve_format(yolo.LEGACY_FORMAT).scheme == "detect"
    assert yolo.resolve_format("Ultralytics YOLO Segmentation 1.0").scheme == "segment"
    assert yolo.resolve_format("Ultralytics YOLO Oriented Bounding Boxes 1.0").scheme == "obb"


def test_resolve_format_rejects_unknown_with_choices():
    with pytest.raises(yolo.DatasetError) as exc:
        yolo.resolve_format("Ultralytics YOLO Detection Track 1.0")
    assert exc.value.key == "dataset.format_unsupported"
    # 报错里要带可选项，前端才不用翻文档
    assert "Detection 1.0" in str(exc.value.params.get("available", ""))


# --------------------------------------------------------------------------- #
# 标签行
# --------------------------------------------------------------------------- #


def test_detect_line_normalizes_center_and_size():
    line = yolo._yolo_line((0.0, 0.0, 100.0, 50.0), cls=2, w=200, h=100)
    assert line == "2 0.250000 0.250000 0.500000 0.500000"


def test_segment_line_keeps_polygon_vertices():
    shape = _shape("polygon", [0, 0, 40, 0, 40, 20])
    assert yolo._yolo_seg_line(shape, 0, 200, 100) == "0 0.000000 0.000000 0.200000 0.000000 0.200000 0.200000"


def test_segment_line_uses_box_corners_for_rectangle():
    shape = _shape("rectangle", [0, 0, 100, 50])
    assert yolo._yolo_seg_line(shape, 1, 200, 100) == (
        "1 0.000000 0.000000 0.500000 0.000000 0.500000 0.500000 0.000000 0.500000"
    )


def test_obb_line_without_rotation_is_axis_aligned():
    shape = _shape("rectangle", [0, 0, 100, 50])
    assert yolo._yolo_obb_line(shape, 0, 200, 100) == (
        "0 0.000000 0.000000 0.500000 0.000000 0.500000 0.500000 0.000000 0.500000"
    )


def test_rotated_corners_rotates_around_center():
    shape = _shape("rectangle", [0, 0, 100, 50], rotation=90)
    corners = yolo._rotated_corners(shape)
    assert corners is not None
    # 绕中心 (50, 25) 顺时针 90°（画面 y 轴向下）
    assert [(round(x, 6), round(y, 6)) for x, y in corners] == [
        (75.0, -25.0),
        (75.0, 75.0),
        (25.0, 75.0),
        (25.0, -25.0),
    ]


def test_obb_line_clamps_rotated_corners_to_image():
    shape = _shape("rectangle", [0, 0, 100, 50], rotation=90)
    line = yolo._yolo_obb_line(shape, 3, 200, 100)
    assert line is not None
    coords = [float(v) for v in line.split()[1:]]
    # 旋转后有两个角点跑出图像（y = -25），必须夹到边界内
    assert all(0.0 <= value <= 1.0 for value in coords)
    assert coords[0:2] == [0.375, 0.0]


def test_obb_line_fits_min_area_rect_to_polygon():
    """本项目的标注是 SAM 2 多边形，只认矩形会让真实数据导出成空的。

    轴对齐三角形的外接旋转框就是它的 bbox，四个角点顺序与矩形分支一致。
    """
    shape = _shape("polygon", [0, 0, 100, 0, 0, 50])
    assert yolo._yolo_obb_line(shape, 0, 200, 100) == (
        "0 0.000000 0.000000 0.500000 0.000000 0.500000 0.500000 0.000000 0.500000"
    )


def test_obb_line_rotates_rect_for_diamond():
    """菱形（旋转 45° 的正方形）的最小外接矩形应当是它自己，而不是轴对齐外框。"""
    shape = _shape("polygon", [50, 0, 100, 50, 50, 100, 0, 50])
    corners = yolo._rotated_corners(shape)
    assert corners is not None
    got = sorted((round(x, 6), round(y, 6)) for x, y in corners)
    assert got == [(0.0, 50.0), (50.0, 0.0), (50.0, 100.0), (100.0, 50.0)]


def test_obb_line_skips_shapes_without_area():
    """points / polyline 没有面积，拟合不出框。"""
    assert yolo._yolo_obb_line(_shape("points", [5, 5]), 0, 100, 100) is None
    assert yolo._yolo_obb_line(_shape("polyline", [0, 0, 10, 10]), 0, 100, 100) is None
