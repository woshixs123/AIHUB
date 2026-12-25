import asyncio
import threading
from types import SimpleNamespace

import pytest

from app.core.config import settings
from app.services.yolo_runtime import Dispatcher, InferenceError


async def test_fifo_batch_fairness_and_real_completion(monkeypatch):
    scheduler = Dispatcher()
    monkeypatch.setattr(settings, "yolo_queue_size", 8)
    started = threading.Event()
    release = threading.Event()
    calls = []

    def predict(key):
        calls.append(key.id)
        if key.id == 0:
            started.set()
            assert release.wait(5)
        return key.id

    monkeypatch.setattr(scheduler.models, "run", predict)

    def submit(i, **kw):
        return scheduler.submit(SimpleNamespace(id=i), **kw)

    try:
        running = submit(0)
        assert await asyncio.to_thread(started.wait, 2)
        waiting = [submit(i + 1) for i in range(8)]
        with pytest.raises(InferenceError) as full:
            submit(9)
        assert full.value.status == 429
        scheduler.active = 1
        batch = submit(10, batch=True)
        client = asyncio.create_task(scheduler.wait(running))
        await asyncio.sleep(0)
        client.cancel()
        with pytest.raises(asyncio.CancelledError):
            await client
        assert scheduler.current is running
        release.set()
        await asyncio.gather(*(scheduler.wait(w) for w in [batch, *waiting]))
        assert calls == [0, 1, 2, 3, 10, 4, 5, 6, 7, 8]
    finally:
        release.set()
        await scheduler.shutdown()


async def test_timeout_and_training_drain(monkeypatch):
    scheduler = Dispatcher()
    monkeypatch.setattr(settings, "yolo_queue_timeout", 0.015)
    key = SimpleNamespace(id=1)
    async with scheduler.admission:
        with pytest.raises(InferenceError) as timeout:
            await scheduler.wait(scheduler.submit(key))
        assert timeout.value.status == 503
        waiting = scheduler.submit(key)
        scheduler.block(True)
        with pytest.raises(InferenceError) as blocked:
            await scheduler.wait(waiting)
        assert blocked.value.status == 409
        assert not scheduler.singles
    await scheduler.shutdown()
