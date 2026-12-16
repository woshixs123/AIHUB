"""Finalize only new uploads. Asset.frame is always a dense annotation index."""

import random
import re
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.i18n import api_error
from app.models import Asset, Job, Task


class Options(BaseModel):
    image_quality: int = Field(ge=0, le=100)
    use_cache: bool = True
    sorting_method: Literal["natural", "lexicographical", "predefined", "random"]
    start_frame: int = Field(default=0, ge=0)
    stop_frame: int | None = Field(default=None, ge=0)
    frame_filter: str = Field(default="", pattern=r"^(step=[1-9][0-9]{0,8})?$")
    chunk_size: int | None = Field(default=None, ge=1, le=2147483647)
    segment_size: int = Field(ge=0, le=2147483647)
    overlap: int = Field(ge=0, le=2147483647)

    @field_validator(
        "start_frame",
        "stop_frame",
        "segment_size",
        "overlap",
        "chunk_size",
        "image_quality",
        mode="before",
    )
    @classmethod
    def integer(cls, value):
        if isinstance(value, (float, bool)):
            raise ValueError
        return value


def chunk_size(width: int | None, height: int | None) -> int:
    return max(2, min(72, 36 * 1920 * 1080 // (width * height))) if width and height else 36


def segments(size: int, length: int, overlap: int):
    return [(i, min(i + length, size) - 1) for i in range(0, size - overlap, length - overlap)]


def data_frame(task: Task, index: int) -> int:
    return task.start_frame + index * int(task.frame_filter.removeprefix("step=") or 1)


async def finalize(task: Task, payload: dict, db: AsyncSession) -> None:
    defaults = dict(
        image_quality=task.image_quality,
        sorting_method=task.sorting_method,
        segment_size=task.segment_size,
        overlap=task.overlap or 0,
    )
    try:
        options = Options.model_validate(defaults | payload)
    except ValidationError as exc:
        raise api_error(400, "data.invalid_options", field=exc.errors()[0]["loc"][0]) from exc
    await db.flush()
    assets = list(
        await db.scalars(select(Asset).where(Asset.task_id == task.id).order_by(Asset.frame))
    )
    stop = len(assets) - 1 if options.stop_frame is None else options.stop_frame
    if not options.start_frame <= stop < len(assets):
        raise api_error(400, "data.invalid_options", field="start_frame / stop_frame")
    if options.sorting_method == "lexicographical":
        assets.sort(key=lambda a: a.name)
    elif options.sorting_method == "natural":
        assets.sort(
            key=lambda a: [
                int(s) if s.isdecimal() else s.casefold() for s in re.split(r"(\d+)", a.name)
            ]
        )
    elif options.sorting_method == "random":
        random.SystemRandom().shuffle(assets)
    step = int(options.frame_filter.removeprefix("step=") or 1)
    selected = assets[options.start_frame : stop + 1 : step]
    size = len(selected)
    length = min(options.segment_size or size, size)
    overlap = min(options.overlap, length // 2) if size > length else 0
    if options.overlap and not options.segment_size:
        raise api_error(400, "data.invalid_options", field="overlap / segment_size")
    # Move temporary indices out of the unique (task_id, frame) range before permuting.
    if size != len(assets) or any(a.frame != i for i, a in enumerate(selected)):
        for asset in assets:
            asset.frame = -asset.frame - 1
        await db.flush()
        for i, asset in enumerate(selected):
            asset.frame = i
        await db.flush()
        await db.execute(delete(Asset).where(Asset.task_id == task.id, Asset.frame < 0))
    task.start_frame = options.start_frame
    task.frame_filter = options.frame_filter
    task.stop_frame = data_frame(task, size - 1)
    task.size = size
    task.segment_size = length
    task.overlap = overlap
    task.image_quality = options.image_quality
    task.sorting_method = options.sorting_method
    task.use_cache = options.use_cache
    task.data_chunk_size = options.chunk_size or chunk_size(selected[0].width, selected[0].height)
    task.chunks_updated_date = datetime.now(UTC)
    db.add_all(
        Job(
            task_id=task.id,
            start_frame=start,
            stop_frame=end,
            assignee_id=task.assignee_id or task.owner_id,
        )
        for start, end in segments(size, length, overlap)
    )
