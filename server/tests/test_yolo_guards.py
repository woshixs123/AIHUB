"""Detector requests must fail closed before they can replace annotations."""

from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException

from app.api.v1 import lambda_api as api
from app.services import inference as inf
from app.services.yolo_runtime import InferenceError


@pytest.mark.parametrize("field", ["cleanup", "conv_mask_to_poly"])
@pytest.mark.parametrize("value", ["false", "0", 0, None, []])
async def test_invalid_flag_never_enqueues(monkeypatch, field, value):
    start = AsyncMock()
    monkeypatch.setattr(api, "get_visible_task", AsyncMock())
    monkeypatch.setattr(inf, "start_annotation", start)
    monkeypatch.setattr(inf, "request_to_json", lambda *_: {})
    with pytest.raises(HTTPException) as exc:
        await api.create_request({"task": 1, "function": "7", field: value}, None, None)
    assert exc.value.status_code == 400
    start.assert_not_awaited()


async def test_single_rejects_string_flag_before_inference(monkeypatch, tmp_path):
    path = tmp_path / "test.pt"
    path.touch()
    model = Obj(id=1, weights_ref=str(path), kind="detector")
    db = Obj(scalar=AsyncMock(return_value=Obj(rel_path=path)), close=AsyncMock())
    monkeypatch.setattr(api, "get_visible_task", AsyncMock(return_value=Obj(deleted_frames=[])))
    monkeypatch.setattr(inf, "resolve_function", AsyncMock(return_value=model))
    monkeypatch.setattr(inf, "_label_map", AsyncMock(return_value={"car": 1}))
    monkeypatch.setattr(api.runtime, "refresh", AsyncMock())
    submit = Mock()
    monkeypatch.setattr(api.runtime, "submit", submit)
    monkeypatch.setattr(api.runtime, "wait", AsyncMock(return_value=[]))
    with pytest.raises(HTTPException) as exc:
        await api.call_function("1", {"task": 1, "frame": 0, "conv_mask_to_poly": "false"}, db, None)
    assert exc.value.status_code == 400
    submit.assert_not_called()


@pytest.mark.parametrize("bad", [
    {"unknown": {"name": "car"}},
    {"dog": {"name": "missing"}},
    {"dog": {"name": "tag"}},
    {"dog": None},
    {"dog": {}},
])
async def test_explicit_mapping_all_or_nothing(bad):
    db = Obj(scalars=AsyncMock(return_value=[
        Obj(name="car", id=1, type="rectangle"), Obj(name="tag", id=2, type="tag"),
    ]))
    model = Obj(metrics={"task": "detect"}, labels=["car", "dog"])
    selected = {"car": {"name": "car"}}
    for valid in (None, selected):
        assert await inf._label_map(db, Obj(id=1), valid, model) == {"car": 1}
    with pytest.raises(InferenceError):
        await inf._label_map(db, Obj(id=1), {**selected, **bad}, model)


async def test_legacy_onnx_repairs_stale_task_once(tmp_path, monkeypatch):
    import onnx
    from onnx import TensorProto, helper

    path = tmp_path / "best.onnx"

    def tensor(name, shape):
        return helper.make_tensor_value_info(name, TensorProto.FLOAT, shape)

    graph = helper.make_graph([], "segment", [tensor("images", [1, 3, 64, 64])], [
        tensor("boxes", [1, 37, 84]), tensor("masks", [1, 32, 16, 16]),
    ])
    weights = helper.make_model(graph)
    helper.set_model_props(weights, {"task": "segment", "names": "{0: 'car'}", "imgsz": "[64,64]"})
    onnx.save(weights, path)
    model = Obj(kind="detector", weights_ref=str(path), metrics={"task": "detect", "map": 0.9},
                labels=["old"])
    await inf.ensure_metadata(model)
    assert model.metrics["task"] == "segment"
    assert model.metrics["map"] == 0.9
    assert model.labels == ["car"]
    monkeypatch.setattr(onnx, "load", Mock(side_effect=AssertionError("already inspected")))
    await inf.ensure_metadata(model)
