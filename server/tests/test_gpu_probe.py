"""GPU 探测的缓存语义（阶段 16 修 504 的配套用例）。

为什么专门测这个：`GET /api/trainings/presets` 会先问「有没有卡」，而回答这个问题要
`import torch`——Windows 冷启动几十秒。原来这行直接跑在事件循环线程里，把同一个
worker 上并行的 `GET /api/trainings` 一起卡住，nginx 60s 后回 504，前端就显示
「加载训练列表失败：504 Gateway Time-out」。

修法是两层：接口层丢线程池（在 `api/v1/trainings.py`）+ 进程内缓存（这里）。
用例只覆盖缓存这一层：同样的问题不能问第二遍。
"""

from __future__ import annotations

import sys
import types

import pytest

from app.services import gpu


class _FakeCuda:
    def __init__(self) -> None:
        self.available_calls = 0
        self.name_calls = 0

    def is_available(self) -> bool:
        self.available_calls += 1
        return True

    def get_device_name(self, index: int) -> str:
        self.name_calls += 1
        return "Fake GPU"


@pytest.fixture()
def fake_torch(monkeypatch: pytest.MonkeyPatch) -> _FakeCuda:
    cuda = _FakeCuda()
    module = types.SimpleNamespace(cuda=cuda)
    monkeypatch.setitem(sys.modules, "torch", module)
    gpu.is_cuda_available.cache_clear()
    gpu.cuda_name.cache_clear()
    yield cuda
    gpu.is_cuda_available.cache_clear()
    gpu.cuda_name.cache_clear()


def test_is_cuda_available_is_probed_once(fake_torch: _FakeCuda) -> None:
    assert gpu.is_cuda_available() is True
    assert gpu.is_cuda_available() is True
    assert gpu.is_cuda_available() is True
    # 第一次之后不再碰 torch：这正是冷启动只付一次代价的原因
    assert fake_torch.available_calls == 1


def test_cuda_name_is_cached_and_reused(fake_torch: _FakeCuda) -> None:
    assert gpu.cuda_name() == "Fake GPU"
    assert gpu.cuda_name() == "Fake GPU"
    # get_device_name 走一次；is_available 的问询也被上面的缓存吃掉
    assert fake_torch.name_calls == 1
    assert fake_torch.available_calls == 1


def test_device_hint_answers_both_questions(fake_torch: _FakeCuda) -> None:
    assert gpu.device_hint() == {"cuda": True, "device_name": "Fake GPU"}


def test_device_hint_without_cuda(monkeypatch: pytest.MonkeyPatch) -> None:
    cuda = _FakeCuda()
    cuda.is_available = lambda: False  # type: ignore[method-assign]
    monkeypatch.setitem(sys.modules, "torch", types.SimpleNamespace(cuda=cuda))
    gpu.is_cuda_available.cache_clear()
    gpu.cuda_name.cache_clear()
    try:
        assert gpu.device_hint() == {"cuda": False, "device_name": ""}
    finally:
        gpu.is_cuda_available.cache_clear()
        gpu.cuda_name.cache_clear()


def test_missing_torch_reports_no_cuda(monkeypatch: pytest.MonkeyPatch) -> None:
    """没装 train extra 的镜像：返回「没有卡」，而不是抛 ImportError。"""
    monkeypatch.setitem(sys.modules, "torch", None)
    gpu.is_cuda_available.cache_clear()
    gpu.cuda_name.cache_clear()
    try:
        assert gpu.device_hint() == {"cuda": False, "device_name": ""}
    finally:
        gpu.is_cuda_available.cache_clear()
        gpu.cuda_name.cache_clear()
