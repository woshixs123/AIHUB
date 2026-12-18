"""Process lifetime guard. Only a worker authorized by a committed claim may train."""

import asyncio
import os
from pathlib import Path

import psutil

_slot = None
_job = None


def acquire(root):
    handle = (root / ".training.lock").open("a+b")
    try:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle


def available(root):
    root.mkdir(parents=True, exist_ok=True)
    handle = acquire(root)
    if not handle:
        return False
    handle.close()
    return True


def windows_job():
    # Kill data loader processes when the worker exits, including forced termination.
    import ctypes as ct
    from ctypes import wintypes as wt

    class Limits(ct.Structure):
        _fields_ = [
            ("process_time", ct.c_longlong),
            ("job_time", ct.c_longlong),
            ("flags", wt.DWORD),
            ("min", ct.c_size_t),
            ("max", ct.c_size_t),
            ("count", wt.DWORD),
            ("affinity", ct.c_size_t),
            ("priority", wt.DWORD),
            ("scheduling", wt.DWORD),
            ("io", ct.c_ulonglong * 6),
            ("memory", ct.c_size_t * 4),
        ]

    kernel = ct.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = wt.HANDLE
    handle = kernel.CreateJobObjectW(None, None)
    limits = Limits(flags=0x2000)
    if (
        not handle
        or not kernel.SetInformationJobObject(
            wt.HANDLE(handle), 9, ct.byref(limits), ct.sizeof(limits)
        )
        or not kernel.AssignProcessToJobObject(wt.HANDLE(handle), wt.HANDLE(-1))
    ):
        raise ct.WinError(ct.get_last_error())
    return handle


async def authorized(config, identity):
    from sqlalchemy import select

    from app.db.base import async_session_factory, engine
    from app.models import TrainingRun

    try:
        async with async_session_factory() as db:
            run = await db.scalar(
                select(TrainingRun)
                .where(
                    TrainingRun.id == config["run_id"],
                    TrainingRun.status == "running",
                    TrainingRun.phase == "starting",
                    TrainingRun.config["token"].astext == config["token"],
                    TrainingRun.cancel_requested_at.is_(None),
                )
                .with_for_update()
            )
            if not run or run.config.get("pid") not in (None, identity["pid"]):
                return False
            if run.config.get("launcher_pid") not in (None, os.getppid(), identity["pid"]):
                return False
            run.config = {**run.config, **identity}
            run.phase = "training"
            await db.commit()
            return True
    finally:
        await engine.dispose()


def enter(config):
    from app.services.training import _write_state

    global _slot, _job
    directory = Path(config["run_dir"])
    _slot = acquire(directory.parent)
    if not _slot:
        return False
    if os.name == "nt":
        _job = windows_job()
    proc = psutil.Process()
    identity = {"token": config["token"], "pid": proc.pid, "pid_created": proc.create_time()}
    _write_state(directory / "identity.json", identity)
    return asyncio.run(authorized(config, identity))
