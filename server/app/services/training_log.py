"""Bounded trainer output and byte-safe, rotation-aware tail reads."""

import codecs
import os
import threading
from functools import lru_cache
from logging.handlers import RotatingFileHandler
from pathlib import Path

LIMIT = 64 * 1024
_locks = [threading.Lock() for _ in range(32)]


_byte_lock = threading.Lock()
_bytes_read = 0


def read_bytes():
    with _byte_lock:
        return _bytes_read


class TrainingOutput:
    encoding = "utf-8"

    def __init__(self, path, limit=20 * 1024 * 1024):
        self.handler = RotatingFileHandler(
            path, maxBytes=limit, backupCount=3, encoding=self.encoding, errors="replace"
        )
        self._size = path.stat().st_size

    def isatty(self):
        return False

    def write(self, value):
        # Preserve bare CR progress updates and partial print() calls.
        h = self.handler
        h.acquire()
        try:
            for i in range(0, len(value), max(1, h.maxBytes // 4)):
                chunk = value[i : i + max(1, h.maxBytes // 4)]
                size = len(chunk.replace("\n", os.linesep).encode("utf-8", "replace"))
                if self._size + size > h.maxBytes:
                    h.doRollover()
                    self._size = 0
                h.stream.write(chunk)
                self._size += size
            if "\r" in value or "\n" in value:
                h.flush()
            return len(value)
        finally:
            h.release()

    def flush(self):
        self.handler.flush()

    def close(self):
        self.handler.close()


@lru_cache(maxsize=64)
def _read(path, generation, size, modified, start, tail):
    with path.open("rb") as f:
        current = os.fstat(f.fileno())
        if _generation(current) != generation or current.st_size < size:
            return None
        f.seek(start)
        raw = f.read(min(size - start, LIMIT))
        global _bytes_read
        with _byte_lock:
            _bytes_read += len(raw)
    if tail and start:
        raw_start = 0
        while raw_start < len(raw) and raw[raw_start] & 0xC0 == 0x80:
            raw_start += 1
    else:
        raw_start = 0
    text, used = codecs.utf_8_decode(raw[raw_start:], "replace", False)
    if tail:
        text = "".join(text.splitlines(keepends=True)[-400:])
    return text, start + raw_start + used, len(raw)


def _generation(st):
    return f"{st.st_dev:x}-{st.st_ino:x}-{getattr(st, 'st_birthtime_ns', 0):x}"


def tail_log(path: Path, offset=None, generation=None):
    with _locks[hash(path) % len(_locks)]:
        for _ in range(3):
            try:
                stat = path.stat()
                size, key = stat.st_size, _generation(stat)
                reset = offset is None or offset > size or generation != key
                start = max(0, size - LIMIT) if reset else offset
                data = (
                    _read(path, key, size, stat.st_mtime_ns, start, reset)
                    if size > start
                    else ("", start, 0)
                )
                if data is None:
                    continue
                text, end, consumed = data
                return dict(
                    text=text,
                    offset=end,
                    file_size=size,
                    generation=key,
                    reset=reset,
                    unchanged=not text and not reset,
                    has_more=start + consumed < size,
                )
            except FileNotFoundError:
                continue
        return dict(
            text="",
            offset=0,
            file_size=0,
            generation="",
            reset=True,
            unchanged=False,
            has_more=False,
        )
