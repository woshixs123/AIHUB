"""后台常驻任务的心跳（管理后台「系统状态」用）。

三个循环（训练守护、请求淘汰、导出缓存清理）原本只能靠看日志判断死活。
这里维护一份进程内快照，每次循环结束就更新一次；重启后端后自然归零，
因此"上次运行时间"为空本身就说明任务还没跑过。
"""

from __future__ import annotations

from datetime import UTC, datetime

TASKS: dict[str, dict] = {}


def mark(
    name: str,
    *,
    ok: bool = True,
    detail: str = "",
    next_run: datetime | None = None,
) -> None:
    item = TASKS.setdefault(name, {"runs": 0})
    item["runs"] = item.get("runs", 0) + 1
    item["last_run_at"] = datetime.now(UTC).isoformat()
    item["ok"] = ok
    if detail:
        item["detail"] = detail
    elif ok:
        item.pop("detail", None)
    item["next_run_at"] = next_run.isoformat() if next_run else None


def snapshot() -> dict[str, dict]:
    return {name: dict(item) for name, item in TASKS.items()}
