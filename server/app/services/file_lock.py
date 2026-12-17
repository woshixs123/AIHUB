import os
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def file_lock(root: Path, name: str):
    # Lock a bounded set of files. Kernel locks are released on process exit.
    with (root / name).open("a+b") as handle:
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        yield
