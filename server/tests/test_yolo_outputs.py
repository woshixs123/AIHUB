from types import SimpleNamespace as NS
from unittest.mock import Mock

import numpy as np
import pytest

from app.services.inference import _labels_v2, mapped, threshold
from app.services.yolo_outputs import check_session, coordinates, original_mask, predict_frame
from app.services.yolo_runtime import InferenceError, Models, Weights


def test_classification():
    result = NS(names={0: "dog", 1: "cat"}, probs=NS(top1=1, top1conf=0.6))
    model = NS(task="classify", predict=Mock(return_value=[result]))
    detections = predict_frame(model, "cuda:0", "img", 0.6)
    assert list(mapped(detections, {"cat": 42}, 9)) == [
        dict(frame=9, label_id=42, source="auto", attributes=[])
    ]
    assert predict_frame(model, "cuda:0", "img", 0.61) == []
    assert not list(mapped(detections, {"dog": 4}, 9))


def test_obb_and_degenerate():
    boxes = NS(
        xyxyxyxy=np.array([[[6, 8], [-3, 2], [6, 2], [-3, 8]]]),
        cls=np.array([0]),
        conf=np.array([0.5]),
    )
    result = NS(names={0: "car"}, obb=boxes, orig_shape=(7, 10))
    model = NS(task="obb", predict=Mock(return_value=[result]))
    (item,) = predict_frame(model, "cuda:0", "img", 0)
    assert item["type"] == "polygon" and item["points"] == [0, 2, 6, 2, 6, 7, 0, 7]
    assert not coordinates([[1, 1]] * 4, (20, 20), "obb")
    with pytest.raises(InferenceError):
        coordinates([[1, float("nan")], [2, 2]], (20, 20), "detect")


def test_mask_unpad():
    mask = np.zeros((8, 8), dtype=np.uint8)
    mask[2:4, 4:8] = 1
    for arr, shape in [(mask, (8, 16)), (mask.T, (16, 8))]:
        result = original_mask(arr, shape)
        assert result.shape == shape and result.sum() == 32
        assert (result if shape[0] == 8 else result.T)[:4, 8:].all()


def test_validation():
    assert threshold(0) == threshold("0") == 0
    assert threshold(None) == 0.5
    for bad in (-1, 2, "nan", "inf", False, []):
        with pytest.raises(InferenceError):
            threshold(bad)
    for task in ("pose", "unknown", None):
        with pytest.raises(InferenceError):
            _labels_v2(NS(metrics={"task": task}))
    with pytest.raises(InferenceError):
        check_session(NS(model=NS(session=NS(get_providers=lambda: ["CPUExecutionProvider"]))))


def test_lru_idle_and_version(monkeypatch, tmp_path):
    clock = Mock(return_value=1)
    monkeypatch.setattr("app.services.yolo_runtime.time", NS(monotonic=clock))
    monkeypatch.setattr("app.services.yolo_runtime.release_memory", Mock())
    load = Mock(side_effect=lambda *_: NS(predictor=NS()))
    monkeypatch.setattr("app.services.yolo_outputs.load_detector", load)
    models = Models()

    def run(key):
        models.invoke(key, "cuda:0", lambda *_: [])

    a, b, c = [Weights(n, "unused", (1, 1)) for n in range(3)]
    for key in (a, b, a, c):
        run(key)
    assert list(models.entries) == [a, c] and load.call_count == 3
    clock.return_value = 1201
    models.clear("idle")
    assert not models.entries
    run(a)
    run(Weights(a.id, "unused", (1, 2)))
    assert len(models.entries) == 1 and load.call_count == 5
