"""最近一次后台任务心跳，进程重启后清空。"""

from __future__ import annotations

from datetime import UTC, datetime

TASKS: dict[str, dict] = {}


def mark(
    name: str,
    *,
    ok: bool = True,
    detail: str = "",
    next_run: datetime | None = None,
    duration_ms: int | None = None,
    freed_bytes: int | None = None,
    interval_seconds: int | None = None,
) -> None:
    # Replace the last result so a failed attempt cannot retain earlier statistics.
    item = {
        "last_run_at": datetime.now(UTC).isoformat(),
        "next_run_at": next_run.isoformat() if next_run else None,
        "ok": ok,
    }
    if detail:
        item["detail"] = detail
    if duration_ms is not None:
        item["duration_ms"] = duration_ms
    if freed_bytes is not None:
        item["freed_bytes"] = freed_bytes
    if interval_seconds is not None:
        item["interval_seconds"] = interval_seconds
    TASKS[name] = item


def snapshot() -> dict[str, dict]:
    return {name: dict(item) for name, item in TASKS.items()}
