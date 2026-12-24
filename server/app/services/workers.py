"""Bounded file executors and transaction-scoped PostgreSQL locks."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from dataclasses import dataclass, field
from functools import partial

from sqlalchemy import text

exports = ThreadPoolExecutor(2, thread_name_prefix="dataset")
maintenance = ThreadPoolExecutor(1, thread_name_prefix="reclaim")


async def offload(pool, fn, *args, **kwargs):
    future = asyncio.get_running_loop().run_in_executor(
        pool, copy_context().run, partial(fn, *args, **kwargs)
    )
    try:
        return await asyncio.shield(future)
    except asyncio.CancelledError:
        # Do not release the transaction lock while a filesystem mutation is still running.
        await future
        raise


async def lock(db, key, *, shared=False, wait=False):
    name = "pg_" + ("" if wait else "try_") + "advisory_xact_lock" + ("_shared" if shared else "")
    held = await db.scalar(
        text(f"SELECT {name}(hashtextextended(:key,0))"), {"key": "aihub:" + key}
    )
    return wait or held


async def image_locks(db, shas, *, shared=True):
    keys = sorted({int(s[:4], 16) % 512 for s in shas if s})
    fn = "pg_advisory_xact_lock_shared" if shared else "pg_advisory_xact_lock"
    if keys:
        await db.execute(
            text(f"SELECT {fn}(17619,x) FROM unnest(CAST(:keys AS integer[])) AS x"), {"keys": keys}
        )


class SamQueueFull(Exception):
    pass


class SamQueueTimeout(Exception):
    pass


@dataclass
class _SamGate:
    slot: asyncio.Semaphore = field(default_factory=lambda: asyncio.Semaphore(1))
    waiting: int = 0


class SamWorkers:
    """Only submit when both a predictor and a real worker are available."""

    def __init__(self, workers=2, max_waiting=8, timeout=5):
        self.pool = ThreadPoolExecutor(workers, thread_name_prefix="sam")
        self.slots = asyncio.Semaphore(workers)
        self.gates: dict[str, _SamGate] = {}
        self.max_waiting = max_waiting
        self.timeout = timeout

    async def run(self, key, fn, *args, **kwargs):
        gate = self.gates.setdefault(key, _SamGate())
        if gate.waiting >= self.max_waiting:
            raise SamQueueFull
        gate.waiting += 1
        try:
            async with asyncio.timeout(self.timeout):
                await gate.slot.acquire()
                try:
                    await self.slots.acquire()
                except BaseException:
                    gate.slot.release()
                    raise
        except TimeoutError as exc:
            raise SamQueueTimeout from exc
        finally:
            gate.waiting -= 1
            if not gate.waiting and not gate.slot.locked():
                self.gates.pop(key, None)

        def release():
            self.slots.release()
            gate.slot.release()
            if not gate.waiting:
                self.gates.pop(key, None)

        try:
            future = asyncio.get_running_loop().run_in_executor(
                self.pool, copy_context().run, partial(fn, *args, **kwargs)
            )
        except BaseException:
            release()
            raise

        def finished(done):
            # A disconnected HTTP client cannot cancel a running CUDA operation.
            release()
            if not done.cancelled():
                done.exception()  # observe errors even when the caller has gone

        future.add_done_callback(finished)
        return await asyncio.shield(future)

    async def shutdown(self):
        await asyncio.to_thread(self.pool.shutdown, cancel_futures=True)


sam_workers = SamWorkers()
