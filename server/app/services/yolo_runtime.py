"""Single API process. Only the YOLO executor owns live detectors."""

from __future__ import annotations

import asyncio
import gc
import logging
import os
import time
from collections import OrderedDict, deque
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select

from app.core.config import settings
from app.core.i18n import LocalizedError
from app.models import TrainingRun
from app.services import training_slot

log = logging.getLogger(__name__)


class InferenceError(LocalizedError):
    @property
    def status(self):
        return {
            "inference.model_missing": 404,
            "inference.training": 409,
            "inference.conflict": 409,
            "inference.busy": 409,
            "inference.full": 429,
            "inference.timeout": 503,
            "inference.oom": 503,
            "inference.provider": 503,
        }.get(self.key, 400)


@dataclass(frozen=True)
class Weights:
    id: int
    path: str
    version: tuple[int, int]
    task: str = ""
    labels: tuple[str, ...] = ()

    @classmethod
    def of(cls, model):
        path = os.path.normcase(str(Path(model.weights_ref).resolve()))
        return cls(
            model.id,
            path,
            version(path),
            (getattr(model, "metrics", None) or {}).get("task", ""),
            tuple(getattr(model, "labels", None) or ()),
        )


def version(path):
    stat = Path(path).stat()
    return stat.st_mtime_ns, stat.st_size


def release_memory():
    import torch

    if torch.cuda.is_initialized():
        torch.cuda.synchronize(0)
    gc.collect()
    if torch.cuda.is_initialized():
        torch.cuda.empty_cache()


class Models:
    def __init__(self):
        self.entries = OrderedDict()

    def remove(self, key, reason):
        del self.entries[key]
        log.info("YOLO evicted model=%s reason=%s resident=%s", key.id, reason, len(self.entries))

    def purge(self, reason, ident=None):
        for key, (_, touched) in list(self.entries.items()):
            if ident is not None and key.id != ident:
                continue
            if reason == "idle" and time.monotonic() - touched < settings.yolo_idle_seconds:
                continue
            self.remove(key, reason)

    def clear(self, reason, ident=None):
        if reason == "training":
            import torch

            started = time.monotonic()
            before = (torch.cuda.memory_allocated(), torch.cuda.memory_reserved())
        count = len(self.entries)
        self.purge(reason, ident)
        if len(self.entries) < count or reason == "training":
            release_memory()
            log.info("YOLO %s resident=%s -> %s", reason, count, len(self.entries))
        if reason == "training":
            from app.services.training_queue import release_idle_cuda

            release_idle_cuda()
            log.info(
                "YOLO handoff %.3fs allocated/reserved=%s -> %s",
                time.monotonic() - started,
                before,
                (torch.cuda.memory_allocated(), torch.cuda.memory_reserved()),
            )

    def run(self, key, predict, *args):
        import torch

        from app.services.gpu import require_cuda

        if version(key.path) != key.version:
            raise InferenceError("inference.conflict")
        device = require_cuda()
        self.clear("idle")
        for attempt in range(2):
            try:
                return self.invoke(key, device, predict, *args)
            except Exception as exc:
                if not isinstance(exc, torch.cuda.OutOfMemoryError) and not any(
                    x in str(exc).lower()
                    for x in (
                        "out of memory",
                        "failed to allocate memory",
                        "cudaerrormemoryallocation",
                    )
                ):
                    raise
            # Leave the exception scope before collecting the failed predictor.
            self.purge("oom")
            release_memory()
            if attempt:
                raise InferenceError("inference.oom")

    def invoke(self, key, device, predict, *args):
        from app.services.yolo_outputs import load_detector

        started = time.monotonic()
        cold = key not in self.entries
        if cold:
            self.clear("version", key.id)
            while len(self.entries) >= settings.yolo_max_models:
                self.remove(next(iter(self.entries)), "capacity")
                release_memory()
            model = load_detector(key, device)
        else:
            model, _ = self.entries.pop(key)
        try:
            result = predict(model, device, *args)
        finally:
            predictor = getattr(model, "predictor", None)
            if predictor is not None:
                for attr in ("results", "batch", "dataset", "plotted_img"):
                    setattr(predictor, attr, None)
        self.entries[key] = model, time.monotonic()
        log.info(
            "YOLO model=%s cold=%s elapsed=%.3fs resident=%d",
            key.id,
            cold,
            time.monotonic() - started,
            len(self.entries),
        )
        return result


@dataclass(eq=False)
class Work:
    key: Weights
    args: tuple
    result: asyncio.Future
    queued_at: float
    context: object
    timer: asyncio.TimerHandle | None = None


class Dispatcher:
    def __init__(self):
        self.generation = 0
        self.pool = ThreadPoolExecutor(1, thread_name_prefix="yolo")
        self.models = Models()
        self.admission = asyncio.Lock()
        self.singles = deque()
        self.batch = None
        self.current = None
        self.active = None
        self.canceling = None
        self.streak = 0
        self.blocked = False
        self.batches = asyncio.Semaphore(1)
        self.available = asyncio.Event()
        self.available.set()
        self.tasks = {}
        self.deleting = set()
        self.last_state = None
        self.dispatch_task = None

    def uses(self, ident):
        return any(w and w.key.id == ident for w in [self.current, self.batch, *self.singles])

    def state(self):
        return dict(
            available=not self.blocked,
            reason="training" if self.blocked else None,
            waiting_for_annotation=self.blocked and self.active is not None,
        )

    def publish(self):
        state = self.state()
        if self.last_state == state:
            return
        self.last_state = state
        from app.services.streams import encode, hub

        for sub in tuple(hub.clients):
            if sub.topic == "trainings":
                sub.send(encode("yolo", availability=state))

    def block(self, value):
        if self.blocked != value:
            self.generation += 1
        self.blocked = value
        if value:
            self.available.clear()
            while self.singles:
                self.fail(self.singles[0], "inference.training")
        else:
            self.available.set()
        self.publish()

    async def refresh(self, db):
        pending = await db.scalar(
            select(TrainingRun.id).where(TrainingRun.status.in_(("queued", "running"))).limit(1)
        )
        self.block(
            bool(pending)
            or not await asyncio.to_thread(training_slot.available, Path(settings.training_root))
        )

    def check(self):
        if self.blocked:
            raise InferenceError("inference.training")

    def fail(self, w, reason=None):
        if self.current is w or w.result.done():
            return
        if w.timer:
            w.timer.cancel()
        if w is self.batch:
            self.batch = None
        elif w in self.singles:
            self.singles.remove(w)
        if reason:
            w.result.set_exception(InferenceError(reason))
        else:
            w.result.cancel()

    def submit(self, key, *args, batch=False):
        loop = asyncio.get_running_loop()
        if key.id in self.deleting:
            raise InferenceError("inference.model_missing")
        w = Work(key, args, loop.create_future(), time.monotonic(), copy_context())
        if batch:
            assert self.batch is None and self.active is not None
            # A cancellation can commit as the frame's read session is closing.
            if self.canceling == self.active:
                raise InferenceError("inference.canceling")
            self.batch = w
        else:
            self.check()
            if len(self.singles) >= settings.yolo_queue_size:
                raise InferenceError("inference.full")
            self.singles.append(w)
            w.timer = loop.call_later(
                settings.yolo_queue_timeout, self.fail, w, "inference.timeout"
            )
        if self.dispatch_task is None or self.dispatch_task.done():
            self.dispatch_task = loop.create_task(self.drain())
        return w

    async def drain(self):
        while True:
            async with self.admission:
                if self.batch and (not self.singles or self.streak >= 4):
                    w, self.batch = self.batch, None
                    self.streak = 0
                elif self.singles and not self.blocked:
                    w = self.singles.popleft()
                    w.timer.cancel()
                    self.streak += 1
                else:
                    return
                self.current = w
            try:
                log.info("YOLO model=%s waited=%.3fs", w.key.id, time.monotonic() - w.queued_at)
                value = await asyncio.get_running_loop().run_in_executor(
                    self.pool, w.context.run, self.models.run, w.key, *w.args
                )
                w.result.set_result(value)
                del value
            except Exception as exc:
                log.exception("YOLO model=%s failed", w.key.id)
                # A chained backend error can otherwise retain a predictor and its CUDA tensors.
                exc.__cause__ = exc.__context__ = None
                w.result.set_exception(exc.with_traceback(None))
            finally:
                self.current = None
                if self.blocked:
                    wake_training()

    async def wait(self, w, disconnected=None):
        try:
            while disconnected and not w.result.done():
                if await disconnected():
                    raise asyncio.CancelledError
                await asyncio.wait([w.result], timeout=0.15)
            return await asyncio.shield(w.result)
        except asyncio.CancelledError:
            self.fail(w)
            w.result.add_done_callback(lambda f: None if f.cancelled() else f.exception())
            raise

    async def clear(self, reason, ident=None):
        await asyncio.shield(
            asyncio.get_running_loop().run_in_executor(self.pool, self.models.clear, reason, ident)
        )

    async def shutdown(self):
        self.block(True)
        for task in list(self.tasks.values()):
            task.cancel()
        await asyncio.gather(*list(self.tasks.values()), return_exceptions=True)
        if self.dispatch_task:
            await self.dispatch_task
        await self.clear("shutdown")
        await asyncio.to_thread(self.pool.shutdown)
        self.__init__()


def wake_training():
    from app.services import training

    training.wakeup.set()


runtime = Dispatcher()
