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
    detail_key: str = "",
    detail_params: dict | None = None,
    next_run: datetime | None = None,
    **stats,
) -> None:
    """更新一次心跳。

    ``detail`` 是**已经成文**的字符串（通常是异常信息），前端原样显示；
    ``detail_key`` + ``detail_params`` 是结构化版本，由前端用 t() 渲染
    （如「清理 12 条」）。两者互斥：传了 detail_key 就清掉旧的 detail，
    反之亦然，避免快照里同时留着上一轮的中文串。
    """
    item = TASKS.setdefault(name, {"runs": 0})
    item.update(stats)
    item["runs"] = item.get("runs", 0) + 1
    item["last_run_at"] = datetime.now(UTC).isoformat()
    item["ok"] = ok
    if detail_key:
        item["detail_key"] = detail_key
        item["detail_params"] = dict(detail_params or {})
        item.pop("detail", None)
    elif detail:
        item["detail"] = detail
        item.pop("detail_key", None)
        item.pop("detail_params", None)
    elif ok:
        item.pop("detail", None)
        item.pop("detail_key", None)
        item.pop("detail_params", None)
    item["next_run_at"] = next_run.isoformat() if next_run else None


def snapshot() -> dict[str, dict]:
    return {name: dict(item) for name, item in TASKS.items()}
