"""Bounded, disposable image chunks. Only called after job authorization."""

import asyncio
import hashlib
import io
import os
import shutil
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from pathlib import Path

from PIL import Image, ImageOps

from app.core.config import settings
from app.models import Asset, Job, Task
from app.services.storage import resolve_path

_pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="image-chunk")


def _root() -> Path:
    return Path(settings.data_root) / "cache" / "chunks"


@contextmanager
def _lock(root: Path, name: str):
    # Lock a bounded set of files. Kernel locks are released on process exit.
    with (root / name).open("a+b") as handle:
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        yield


_encoders = ThreadPoolExecutor(max_workers=4, thread_name_prefix="image-encode")


def _encode(asset: Asset, quality: int) -> tuple[str, bytes]:
    path = resolve_path(asset.rel_path)
    with Image.open(path) as source:
        # Avoid a second full 4K copy on the common RGB path.
        image = ImageOps.exif_transpose(source) if source.getexif().get(274, 1) != 1 else source
        alpha = "A" in image.getbands() or "transparency" in image.info
        output = io.BytesIO()
        if alpha:
            image.convert("RGBA").save(output, "PNG")
            return "png", output.getvalue()
        if image.mode != "RGB":
            image = image.convert("RGB")
        image.save(output, "JPEG", quality=quality)
        return "jpg", output.getvalue()


def _pack(assets: list[Asset], quality: int | None) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        if quality is None:
            for asset in assets:
                path = resolve_path(asset.rel_path)
                archive.write(path, arcname=f"{asset.frame:09d}{path.suffix}")
        else:
            # Keep submissions bounded even for very large manual chunks.
            for start in range(0, len(assets), 4):
                batch = assets[start : start + 4]
                encoded = [_encoders.submit(_encode, asset, quality) for asset in batch]
                for asset, future in zip(batch, encoded, strict=True):
                    suffix, data = future.result()
                    archive.writestr(f"{asset.frame:09d}.{suffix}", data)
    return buffer.getvalue()


def _publish(target: Path, content: bytes) -> None:
    root = target.parent
    budget = settings.chunk_cache_bytes
    if len(content) > budget:
        return
    with _lock(root, ".budget"):
        # No other writer can reserve or publish while the budget is held.
        for orphan in root.glob("*.tmp"):
            orphan.unlink(missing_ok=True)
        if shutil.disk_usage(root).free - len(content) < settings.chunk_cache_min_free_bytes:
            return
        files = []
        for path in root.glob("*.zip"):
            with suppress(FileNotFoundError):
                stat = path.stat()
                files.append((stat.st_mtime_ns, stat.st_size, path))
        total = sum(size for _, size, _ in files) + len(content)
        for _, size, path in sorted(files):
            if total <= budget:
                break
            path.unlink(missing_ok=True)
            total -= size
        with tempfile.NamedTemporaryFile(dir=root, suffix=".tmp", delete=False) as temp:
            temp.write(content)
        try:
            os.replace(temp.name, target)
        finally:
            Path(temp.name).unlink(missing_ok=True)


def _cached(key: str, assets: list[Asset], quality: int) -> bytes:
    root = _root()
    target = root / key
    content = None
    try:
        root.mkdir(parents=True, exist_ok=True)
        with _lock(root, ".slot-" + key[-6:-4]):
            try:
                if target.stat().st_size <= settings.chunk_cache_bytes:
                    data = target.read_bytes()
                    with zipfile.ZipFile(io.BytesIO(data)) as archive:
                        if len(archive.infolist()) == len(assets) and archive.testzip() is None:
                            os.utime(target, None)
                            return data
            except (OSError, zipfile.BadZipFile, RuntimeError, ValueError):
                pass
            content = _pack(assets, quality)
            _publish(target, content)
    except OSError:
        # Cache is optional, including on read-only volumes.
        if content is None:
            return _pack(assets, quality)
    return content


async def get(task: Task, job: Job, assets: list[Asset], quality: str) -> bytes:
    loop = asyncio.get_running_loop()
    if quality == "original" or not task.use_cache or settings.chunk_cache_bytes <= 0:
        return await loop.run_in_executor(
            _pool, _pack, assets, None if quality == "original" else task.image_quality
        )
    identity = (
        1,
        job.id,
        job.start_frame,
        job.stop_frame,
        task.data_chunk_size,
        task.image_quality,
        task.chunks_updated_date.isoformat(),
        [(a.frame, a.sha256) for a in assets],
    )
    key = f"{task.id}-" + hashlib.sha256(repr(identity).encode()).hexdigest() + ".zip"
    return await loop.run_in_executor(_pool, _cached, key, assets, task.image_quality)


def _remove(ids: set[str]) -> None:
    root = _root()
    if ids and root.is_dir():
        with suppress(OSError), _lock(root, ".budget"):
            for path in root.glob("*.zip"):
                if path.name.partition("-")[0] in ids:
                    path.unlink(missing_ok=True)


async def remove(task_ids: list[int]) -> None:
    await asyncio.to_thread(_remove, set(map(str, task_ids)))
