"""Bounded file executors and transaction-scoped PostgreSQL locks."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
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
