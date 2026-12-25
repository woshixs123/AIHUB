"""Index version headings and byte ranges without keeping the Markdown in memory."""

import os
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from threading import Lock

from fastapi import HTTPException, Request, Response
from fastapi.responses import JSONResponse

PAGE_BYTES = 32 * 1024
HEADING = re.compile(rb"^##[ \t]+\[[^\]\r\n]+\]")
FENCE = re.compile(rb"^ {0,3}([`~]{3,})")
_index_lock = Lock()


@dataclass(frozen=True)
class Part:
    start: int
    end: int
    version: int
    fence: bytes


def _signature(file):
    stat = os.fstat(file.fileno())
    return stat.st_ino, stat.st_mtime_ns, stat.st_size


@lru_cache(maxsize=2)
def _index(path: Path, signature: tuple[int, ...]) -> tuple[Part, ...]:
    parts = []
    version = 0
    start = offset = 0
    fence = prefix = b""
    with path.open("rb") as file:
        while line := file.readline(PAGE_BYTES):
            # Rewind incomplete UTF-8 sequences on exceptionally long lines.
            if len(line) == PAGE_BYTES and not line.endswith(b"\n"):
                tail = len(line) - 1
                while tail and line[tail] & 0xC0 == 0x80:
                    tail -= 1
                if tail and line[tail] >= 0xC0:
                    file.seek(tail - len(line), 1)
                    line = line[:tail]
            heading = not fence and HEADING.match(line)
            if heading or offset + len(line) - start > PAGE_BYTES:
                if offset > start:
                    parts.append(Part(start, offset, version, prefix))
                start = offset
                prefix = fence
                if heading:
                    version += 1
            marker = FENCE.match(line)
            if marker:
                token = marker[1]
                if not fence:
                    fence = token
                elif token.startswith(fence) and not line[marker.end() :].strip():
                    fence = b""
            offset += len(line)
    if offset > start:
        parts.append(Part(start, offset, version, prefix))
    if not parts:
        raise HTTPException(404, "Empty changelog")
    return tuple(parts)


@lru_cache(maxsize=10)
def _pages(path: Path, signature: tuple[int, ...], page_size: int):
    parts = _index(path, signature)
    pages = []
    first = parts[0]
    for part in parts:
        if part.end - first.start > PAGE_BYTES or part.version - max(first.version, 1) >= page_size:
            pages.append((first, part.start))
            first = part
    pages.append((first, parts[-1].end))
    return pages


def read_page(path: Path, request: Request, page: int, page_size: int) -> Response:
    try:
        with path.open("rb") as file:
            signature = _signature(file)
            key = "-".join(map(str, signature))
            etag = f'W/"log-{path.stem}-{key}-{page_size}-{page}"'
            headers = {"ETag": etag, "Cache-Control": "no-cache"}
            if etag in request.headers.get("if-none-match", "").split(", "):
                return Response(status_code=304, headers=headers)
            with _index_lock:
                pages = _pages(path, signature, page_size)
            if page > len(pages):
                raise HTTPException(404, "Changelog page not found")
            first, end = pages[page - 1]
            file.seek(first.start)
            content = file.read(end - first.start).decode("utf-8-sig")
            if first.fence:
                content = first.fence.decode() + "\n" + content
            if signature != _signature(file) or path.stat().st_mtime_ns != signature[1]:
                raise HTTPException(503, "Changelog changed, please retry")
            return JSONResponse(
                {"page": page, "pages": len(pages), "markdown": content}, headers=headers
            )
    except (OSError, UnicodeError) as exc:
        raise HTTPException(404, "Changelog unavailable") from exc
