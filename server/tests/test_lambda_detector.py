"""单帧检测分支（``POST /api/lambda/functions/{id}``）的纯函数契约。

背景：这个端点早先只服务交互器（SAM），detector 一律回
「这个模型不是交互式分割模型（kind=interactor）」。魔法棒的 Auto-labeling
页签发的正是这个端点，于是标注页里点检测必然报错。现在按 `kind` 分派：

* interactor → SAM，回 mask RLE（逻辑原样保留）；
* detector  → 单帧推理，回 `{tags, shapes, tracks, version}`，形状类型
  由权重自身的任务决定（detect → rectangle，segment → polygon/mask，
  obb → 四点 polygon）。这层结构与上游 `DetectionResultConverter`
  （cvat/apps/lambda_manager/views.py）对齐，前端不用改。

这里只测不依赖 GPU / 权重的部分：标签声明类型与入参校验。
真实推理的端到端验证走 `POST /api/lambda/functions/{id}`（见交接说明）。
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from app.api.v1 import lambda_api
from app.services.inference import _labels_v2


def _model(*, metrics: dict | None = None, family: str = "", labels: list[str] | None = None):
    return SimpleNamespace(labels=labels or ["A", "B"], metrics=metrics, family=family)


@pytest.mark.parametrize(
    ("metrics", "family", "expected"),
    [
        # 导入时存下的 task 最准（onnx 导出件没有 train_args，family 会退化成空）
        ({"task": "segment"}, "", "mask"),
        ({"task": "detect"}, "", "rectangle"),
        ({"task": "obb"}, "", "polygon"),
        ({"task": "classify"}, "yolo11n-cls", "tag"),
    ],
)
def test_labels_v2_type_follows_task(metrics, family, expected):
    labels = _labels_v2(_model(metrics=metrics, family=family))
    assert [item["type"] for item in labels] == [expected, expected]
    assert [item["name"] for item in labels] == ["A", "B"]


@pytest.mark.parametrize(
    "payload",
    [
        {},  # 什么都没给
        {"task": 10},  # 缺 frame
        {"frame": 0},  # 缺 task
        {"task": "10", "frame": 0},  # 类型不对（前端传的是数字）
        {"task": 10, "frame": "0"},
    ],
)
def test_call_detector_requires_task_and_frame(payload):
    """入参不合法时在碰数据库之前就拒绝，避免把 None 传进查询。"""
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(lambda_api._call_detector(None, None, None, payload))
    assert excinfo.value.status_code == 400


async def test_detector_preserves_occlusion(monkeypatch, tmp_path):
    image = tmp_path / "frame.jpg"
    image.touch()
    db = SimpleNamespace(
        scalar=AsyncMock(return_value=SimpleNamespace(rel_path=image)), close=AsyncMock()
    )
    model = SimpleNamespace(id=1, weights_ref=str(image))
    monkeypatch.setattr(lambda_api.inference, "resolve_function", AsyncMock(return_value=model))
    monkeypatch.setattr(lambda_api.runtime, "refresh", AsyncMock())
    monkeypatch.setattr(lambda_api.runtime.models, "run", lambda key, fn, *args: fn(*args))
    monkeypatch.setattr(
        lambda_api, "get_visible_task", AsyncMock(return_value=SimpleNamespace(deleted_frames=[]))
    )
    monkeypatch.setattr(lambda_api.inference, "_label_map", AsyncMock(return_value={"A": 9}))
    shape = {
        "label_name": "A",
        "confidence": 0.6,
        "type": "rectangle",
        "points": [1, 2, 3, 4],
        "rotation": 0,
    }
    monkeypatch.setattr(
        lambda_api.inference, "predict_frame", lambda *_: [dict(shape, occluded=True), shape]
    )
    result = await lambda_api._call_detector(db, None, model, {"task": 10, "frame": 0})
    assert [item["occluded"] for item in result["shapes"]] == [True, False]
