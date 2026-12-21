# Copyright (C) CVAT.ai Corporation
# SPDX-License-Identifier: MIT
"""CVAT 2.84.1 engine/tus.py and UploadMixin adapted to FastAPI.

Task file membership and expected length live beside each temporary file.
The actual file length is the committed offset. Task routes lock the task row.
"""

import asyncio
import base64
import json
import logging
import os
import re
import shutil
import time
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from fastapi import Request, Response

from app.core.config import settings
from app.core.i18n import api_error
from app.services.file_lock import file_lock

HEADERS = {"Tus-Resumable": "1.0.0", "Tus-Version": "1.0.0", "Cache-Control": "no-store"}
CHUNK_LIMIT = 16 * 1024**2


def response(code, extra=None):
    return Response(status_code=code, headers=HEADERS | (extra or {}))


def root():
    return Path(settings.data_root) / "tmp" / "uploads"


def directory(task_id, user_id):
    return root() / str(task_id) / str(user_id)


def check_space(amount):
    free = shutil.disk_usage(settings.data_root).free
    need = amount + settings.upload_min_free_bytes
    if free < need:
        raise api_error(507, "upload.space", free=free // 2**20, need=(need + 2**20 - 1) // 2**20)


@contextmanager
def reserve(amount):
    # Serialize the free-space check with actual writes across workers.
    base = root()
    base.mkdir(parents=True, exist_ok=True)
    with file_lock(base, ".budget"):
        check_space(amount)
        yield


def metadata(request):
    try:
        length = int(request.headers["Upload-Length"])
        values = {}
        for field in request.headers.get("Upload-Metadata", "").split(","):
            key, _, value = field.strip().partition(" ")
            if key == "filename":
                values[key] = base64.b64decode(value, validate=True).decode("utf8")
        name = values["filename"]
        if length < 0 or not name or re.search(r"[/\\:\x00-\x1f]", name) or len(name) > 1024:
            raise ValueError
        return name, length
    except (KeyError, ValueError) as exc:
        raise api_error(
            400, "data.invalid_options", field="Upload-Length / Upload-Metadata"
        ) from exc


def stage(folder, name, size, source=None):
    if not isinstance(size, int) or size < 0:
        raise api_error(400, "upload.invalid", name=name)
    limit = (
        settings.upload_max_bytes if name.lower().endswith(".zip") else settings.upload_image_bytes
    )
    if size > min(limit, settings.upload_max_bytes):
        raise api_error(413, "upload.limit", name=name)
    folder.mkdir(parents=True, exist_ok=True)
    file_id = uuid4().hex
    path = folder / (file_id + ".bin")
    with reserve(size):
        with path.open("xb") as target:
            if source is not None:
                shutil.copyfileobj(source, target, 1024**2)
        # Publish the descriptor last. Unpublished files expire with the directory.
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps([time.time_ns(), name, size]), encoding="utf8")
        os.replace(tmp, path.with_suffix(".json"))
    return file_id


def pending(folder):
    entries = []
    for meta in folder.glob("*.json"):
        order, name, length = json.loads(meta.read_text(encoding="utf8"))
        path = meta.with_suffix(".bin")
        if not path.is_file() or path.stat().st_size != length:
            raise api_error(409, "upload.incomplete", name=name)
        entries.append((order, name, path))
    return [(name, path) for _, name, path in sorted(entries)]


def init_task(task_id, user_id, request):
    name, length = metadata(request)
    uid = stage(directory(task_id, user_id), name, length)
    location = f"{settings.api_prefix.rstrip('/')}/tasks/{task_id}/data/{uid}"
    return response(201, {"Location": location, "Upload-Filename": uid})


def _write(path, offset, data, length):
    with reserve(len(data)):
        actual = path.stat().st_size
        if offset != actual:
            return response(409, {"Upload-Offset": str(actual)})
        if length is not None and actual + len(data) > length:
            return response(413)
        with path.open("ab") as handle:
            handle.write(data)
        os.utime(path.parent, None)
    return response(204, {"Upload-Offset": str(actual + len(data))})


async def append(path: Path, request: Request, *, task=False):
    if not path.is_file():
        return response(404)
    length = None
    if task:
        meta = path.with_suffix(".json")
        if not meta.is_file():
            return response(404)
        _, _, length = json.loads(meta.read_text(encoding="utf8"))
    if request.method == "HEAD":
        headers = {"Upload-Offset": str(path.stat().st_size)}
        if length is not None:
            headers["Upload-Length"] = str(length)
        return response(200, headers)
    try:
        offset = int(request.headers["Upload-Offset"])
    except (ValueError, KeyError):
        return response(400)
    data = bytearray()
    async for part in request.stream():
        if task and len(data) + len(part) > CHUNK_LIMIT:
            return response(413)
        data.extend(part)
    return await asyncio.to_thread(_write, path, offset, data, length)


def discard(folder):
    shutil.rmtree(folder, ignore_errors=True)


def remove(task_ids):
    for task_id in task_ids:
        shutil.rmtree(root() / str(int(task_id)), ignore_errors=True)


CLEANUP_INTERVAL = 3600


def expire():
    cutoff = time.time() - settings.upload_ttl_hours * 3600
    if not root().is_dir():
        return
    for folder in root().glob("*/*"):
        if folder.name.isdecimal() and folder.parent.name.isdecimal() and folder.is_dir():
            if folder.stat().st_mtime < cutoff:
                shutil.rmtree(folder, ignore_errors=True)


async def watch_loop():
    from datetime import UTC, datetime, timedelta

    from app.db.base import async_session_factory
    from app.services import task_state
    from app.services.workers import lock, maintenance, offload
    while True:
        start = time.monotonic()
        try:
            async with async_session_factory() as db:
                if await lock(db,"upload_cleanup"):
                    await offload(maintenance,expire)
                    task_state.mark("upload_cleanup",duration_ms=round((time.monotonic()-start)*1000),
                                    next_run=datetime.now(UTC)+timedelta(seconds=CLEANUP_INTERVAL))
        except Exception as exc:
            task_state.mark(
                "upload_cleanup", ok=False, detail=str(exc),
                duration_ms=round((time.monotonic() - start) * 1000),
                next_run=datetime.now(UTC) + timedelta(seconds=CLEANUP_INTERVAL),
            )
            logging.getLogger(__name__).exception("Upload cleanup failed")
        await asyncio.sleep(CLEANUP_INTERVAL)
