"""SAM cache, initialization and admission control without a GPU."""

import asyncio
import sys
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException

from app.api.v1 import lambda_api
from app.services import inference, sam, training_queue, workers


def test_cache_budget_lru_and_expiry(monkeypatch):
    torch = pytest.importorskip("torch")
    cache = sam._FrameCache()
    monkeypatch.setattr(sam.settings, "sam_max_cached_frames", 2)
    monkeypatch.setattr(sam.settings, "sam_cache_max_mib", 1)
    monkeypatch.setattr(sam.settings, "sam_cache_ttl_seconds", 10)
    clock = Mock(return_value=0)
    monkeypatch.setattr(sam, "time", SimpleNamespace(monotonic=clock))
    t = torch.ones((1, 8, 64, 64), requires_grad=True).to(memory_format=torch.channels_last)
    features = {"image_embed": t, "high_res_feats": [t, (t,)]}
    a, b, c = ("sam2", 1), ("sam1", 2), ("sam2", 3)
    cache.put(a, features, (64, 64))
    cache.put(b, t, (64, 64))
    clock.return_value = 4
    saved = cache.get(a).features
    assert saved["image_embed"].stride() == t.stride()
    assert not saved["high_res_feats"][1][0].requires_grad
    clock.return_value = 6
    cache.put(c, t, (64, 64))
    assert cache.get(b) is None
    assert cache.size == 4 * t.numel() * t.element_size()
    clock.return_value = 14
    assert cache.expire() == 1
    assert cache.get(a) is None
    clock.return_value = 16
    assert cache.get(c) is None and cache.size == 0
    cache.put(a, t, (64, 64))
    cache.put(b, torch.zeros(262144), (64, 64))
    assert cache.get(a) is None and cache.size == 1024**2
    cache.put(c, torch.zeros(262145), (64, 64))
    assert cache.get(c) is None
    cache.forget("sam1")
    assert cache.size == 0


async def test_cancelled_worker_keeps_slot_and_queue_is_bounded():
    pool = workers.SamWorkers(timeout=0.2)
    event = threading.Event()
    started = asyncio.Event()
    loop = asyncio.get_running_loop()

    def work():
        loop.call_soon_threadsafe(started.set)
        event.wait(5)

    try:
        first = asyncio.create_task(pool.run("A", work))
        await asyncio.wait_for(started.wait(), 2)
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        calls = Mock()
        pending = [asyncio.create_task(pool.run("A", calls)) for _ in range(8)]
        await asyncio.sleep(0)
        with pytest.raises(workers.SamQueueFull):
            await pool.run("A", calls)
        pending[0].cancel()
        assert await pool.run("B", lambda: 4) == 4
        results = await asyncio.gather(*pending, return_exceptions=True)
        assert isinstance(results[0], asyncio.CancelledError)
        assert all(isinstance(r, workers.SamQueueTimeout) for r in results[1:])
        calls.assert_not_called()
        event.set()
        assert await pool.run("A", lambda: 5) == 5
        assert not pool.gates
    finally:
        event.set()
        await pool.shutdown()


async def test_global_capacity_timeout_does_not_leave_queued_work():
    pool = workers.SamWorkers(workers=1, timeout=0.05)
    event = threading.Event()
    try:
        task = asyncio.create_task(pool.run("A", event.wait, 3))
        await asyncio.sleep(0)
        fn = Mock()
        with pytest.raises(workers.SamQueueTimeout):
            await pool.run("B", fn)
        event.set()
        await task
        fn.assert_not_called()
        assert await pool.run("B", lambda: 7) == 7
        assert not pool.gates
    finally:
        event.set()
        await pool.shutdown()


async def test_warmup_deduplicates_and_retries(tmp_path, monkeypatch, caplog):
    weights = tmp_path / "sam.pt"
    weights.touch()
    key = sam.weights_key(str(weights))
    load = Mock(side_effect=[RuntimeError("bad weights"), SimpleNamespace(device="cuda:0")])
    monkeypatch.setattr(sam, "engine_for", load)
    monkeypatch.setattr(inference, "_SAM_WARMED", set())
    inference.schedule_sam_warmup(str(weights))
    inference.schedule_sam_warmup(str(weights))
    await inference._SAM_WARMING[key]
    assert key not in inference._SAM_WARMED and "bad weights" in caplog.text
    inference.schedule_sam_warmup(str(weights))
    await inference._SAM_WARMING[key]
    inference.schedule_sam_warmup(str(weights))
    assert key in inference._SAM_WARMED and load.call_count == 2


@pytest.mark.parametrize("error,code", [(workers.SamQueueFull, 429), (workers.SamQueueTimeout, 503)])
async def test_request_releases_connection_before_waiting(tmp_path, monkeypatch, error, code):
    image = tmp_path / "frame.jpg"
    image.touch()
    model = SimpleNamespace(id=3, kind="interactor", weights_ref="sam.pt")
    asset = SimpleNamespace(sha256="new-sha", rel_path="frame.jpg")
    db = SimpleNamespace(scalar=AsyncMock(return_value=asset), close=AsyncMock())
    monkeypatch.setattr(inference, "resolve_function", AsyncMock(return_value=model))
    monkeypatch.setattr(lambda_api, "get_visible_task", AsyncMock())
    monkeypatch.setattr(lambda_api.storage, "resolve_path", lambda _: image)

    async def submit(*args, **kwargs):
        db.close.assert_awaited_once()
        assert args[-1] == (3, 5, 7, "new-sha")
        raise error

    monkeypatch.setattr(workers.sam_workers, "run", submit)
    with pytest.raises(HTTPException) as exc:
        await lambda_api.call_function("sam", {"task": 5, "frame": 7}, db, None)
    assert exc.value.status_code == code


def test_release_only_initialized_cuda(monkeypatch, caplog):
    cuda = Mock()
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(cuda=cuda))
    cuda.is_initialized.return_value = False
    training_queue.release_idle_cuda()
    cuda.empty_cache.assert_not_called()
    cuda.is_initialized.return_value = True
    cuda.empty_cache.side_effect = RuntimeError("unavailable")
    training_queue.release_idle_cuda()
    cuda.empty_cache.assert_called_once()
    assert "Could not release" in caplog.text


async def test_shutdown_during_monitor_connection_timeout(monkeypatch):
    from app.services.system_monitor import Monitor

    monitor = Monitor()
    started = asyncio.Event()

    async def interrupted():
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            raise TimeoutError

    monkeypatch.setattr(monitor, "coordinate", interrupted)
    task = asyncio.create_task(monitor.run())
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, 1)
