"""YOLO 标签行生成与训练参数校验的纯函数测试。

分割标签的格式约束（ultralytics 的 `verify_image_label` 会真的去解析它）：
`cls x1 y1 x2 y2 ... xn yn`，坐标按图像宽高归一化到 [0, 1]，且至少 3 个点。
写错不会报错，只会让训练集变成「没有实例」——所以这里逐条钉死。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from app.models import LabeledShape
from app.services import training
from app.services.yolo import _shape_polygon, _yolo_line, _yolo_seg_line


def shape(kind: str, points: list, occluded: bool = False) -> LabeledShape:
    return LabeledShape(
        job_id=1, label_id=1, type=kind, frame=0, points=points, occluded=occluded, outside=False,
    )


# --------------------------------------------------------------------------- #
# 分割标签
# --------------------------------------------------------------------------- #


def test_polygon_keeps_all_vertices_normalized():
    polygon = shape("polygon", [0, 0, 100, 0, 100, 50, 50, 100, 0, 50])

    assert _shape_polygon(polygon) == [(0, 0), (100, 0), (100, 50), (50, 100), (0, 50)]
    line = _yolo_seg_line(polygon, 2, 200, 100)
    assert line is not None
    cls, *coords = line.split(" ")
    assert cls == "2"
    assert len(coords) == 10  # 5 个点 × 2 个坐标
    assert coords[0] == "0.000000" and coords[1] == "0.000000"
    # x=100/200=0.5，y=50/100=0.5
    assert coords[4] == "0.500000" and coords[5] == "0.500000"


def test_rectangle_becomes_four_corner_polygon():
    rect = shape("rectangle", [10, 20, 60, 80])

    line = _yolo_seg_line(rect, 0, 100, 100)

    assert line == (
        "0 0.100000 0.200000 0.600000 0.200000 0.600000 0.800000 0.100000 0.800000"
    )


def test_points_and_polyline_are_skipped_for_segment():
    # 点和折线没有可填充面积，拿 bbox 当遮罩只会训出错误结果
    assert _shape_polygon(shape("points", [10, 10])) is None
    assert _shape_polygon(shape("polyline", [0, 0, 10, 10, 20, 0])) is None
    assert _yolo_seg_line(shape("points", [10, 10]), 0, 100, 100) is None


def test_two_point_polygon_has_no_area():
    assert _shape_polygon(shape("polygon", [0, 0, 10, 10])) is None


def test_segment_coordinates_are_clamped_into_image():
    # 标注可能超出画面（拖到边缘外），ultralytics 要求 0..1
    line = _yolo_seg_line(shape("polygon", [-20, -20, 300, -20, 300, 300]), 1, 100, 100)

    assert line is not None
    values = [float(v) for v in line.split(" ")[1:]]
    assert min(values) == 0.0
    assert max(values) == 1.0


def test_detect_line_still_uses_bbox():
    # 分割改造不能动检测（老的 yolo11n 训练仍按框导出）
    assert _yolo_line((10, 20, 60, 80), 0, 100, 100) == "0 0.350000 0.500000 0.500000 0.600000"


# --------------------------------------------------------------------------- #
# 权重解析与任务判定
# --------------------------------------------------------------------------- #


def test_task_follows_weight_name():
    assert training._task_of(Path("/models/yolo11n.pt")) == "detect"
    assert training._task_of(Path("/models/yolo11n-seg.pt")) == "segment"
    assert training._task_of(Path("/models/yolo11n-obb.pt")) == "obb"
    assert training._task_of(Path("/models/yolo11n-pose.pt")) == "pose"
    assert training._task_of(Path("/models/yolov8s-cls.pt")) == "classify"
    # 自定义文件名：没后缀就是检测
    assert training._task_of(Path("/models/my-best.pt")) == "detect"


def test_supported_tasks_exclude_pose_and_classify():
    """只有 detect/segment/obb 有数据集格式；另外两类必须在入口被拒。"""
    assert set(training.SUPPORTED_TASKS) == {"detect", "segment", "obb"}


def test_resolve_weights_accepts_explicit_path(tmp_path):
    weights = tmp_path / "custom.pt"
    weights.write_bytes(b"x")

    assert training._resolve_weights(str(weights)) == weights.resolve()


def test_resolve_weights_reports_missing_catalog_entry(monkeypatch, tmp_path):
    # 换到干净的工作目录：仓库根曾经残留过旧版本「下载到 cwd」的 yolo11n.pt，
    # 用例不该被那类残留影响
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("app.core.config.settings.models_root", str(tmp_path / "models"), raising=False)
    # 内置权重根同样要隔离：开发机上 server/builtin_models 里真有 yolo11n.pt，
    # 不隔离的话这条「缺失」断言永远不成立
    monkeypatch.setattr(
        "app.core.config.settings.builtin_models_root",
        str(tmp_path / "builtin_models"),
        raising=False,
    )

    with pytest.raises(training.TrainingError) as exc:
        training._resolve_weights("yolo11n.pt")

    assert exc.value.key == "training.base_missing"


# --------------------------------------------------------------------------- #
# 训练参数（Pydantic 层）
# --------------------------------------------------------------------------- #


def test_train_request_rejects_unknown_field():
    from app.api.v1.trainings import TrainRequest

    with pytest.raises(ValidationError):
        TrainRequest(project_id=1, epoch=10)  # 少个 s 也不能悄悄变成默认值


def test_train_request_keeps_only_explicit_advanced_args():
    from app.api.v1.trainings import TrainRequest

    args = TrainRequest(project_id=1, optimizer="AdamW", lr0=0.005, mosaic=0.0).to_train_args()

    # mosaic=0.0 是显式值（关掉 mosaic），不能被当成「没传」丢掉
    assert args == {"optimizer": "AdamW", "lr0": 0.005, "mosaic": 0.0}
    assert "momentum" not in args


def test_train_request_bounds():
    from app.api.v1.trainings import TrainRequest

    for bad in (
        {"lr0": 0},
        {"lr0": 2},
        {"momentum": 1.5},
        {"patience": -1},
        {"degrees": 200},
        {"fliplr": 1.2},
        {"optimizer": "Lion"},
        {"epochs": 0},
        {"imgsz": 32},
    ):
        with pytest.raises(ValidationError):
            TrainRequest(project_id=1, **bad)


def test_train_request_defaults_are_ultralytics_defaults():
    from app.api.v1.trainings import TrainRequest

    payload = TrainRequest(project_id=1)

    assert payload.epochs == 50
    assert payload.imgsz == 640
    assert payload.batch == 8
    # 一个高级参数都没传时，train_args 必须是空的（交给 ultralytics 自己定）
    assert payload.to_train_args() == {}


# --------------------------------------------------------------------------- #
# 显存不足（CUDA OOM）的可读报错
# --------------------------------------------------------------------------- #

def test_oom_detected_from_torch_exception_type():
    from app.services.trainer_worker import _is_oom

    class OutOfMemoryError(RuntimeError):  # 与 torch.cuda.OutOfMemoryError 同名
        pass

    assert _is_oom(OutOfMemoryError("CUDA out of memory."))
    # 类名对得上就够，消息里没有 out of memory 也算（torch 的 __str__ 有时被改写）
    assert _is_oom(OutOfMemoryError("boom"))


def test_oom_detected_from_runtime_message():
    from app.services.trainer_worker import _is_oom

    # ultralytics 在 dataloader / 验证阶段抛的是普通 RuntimeError
    assert _is_oom(RuntimeError("CUDA error: out of memory"))
    assert _is_oom(RuntimeError("torch.OutOfMemoryError: CUDA out of memory."))


def test_non_oom_errors_keep_the_generic_message():
    from app.services.trainer_worker import _is_oom

    assert not _is_oom(FileNotFoundError("data.yaml not found"))
    assert not _is_oom(ValueError("dataset is empty"))


def test_oom_message_is_translated_and_actionable():
    from app.core.i18n import translate

    zh = translate("training.oom", locale="zh")
    en = translate("training.oom", locale="en")

    # 文案要告诉用户「改 batch 或 imgsz」，这是训练页上唯一能动的两个旋钮
    assert "batch" in zh and "imgsz" in zh
    assert "batch" in en and "image size" in en
    # 不能带占位符：调用处是 _tr("training.oom")，没有参数可填
    assert "{" not in zh and "{" not in en
