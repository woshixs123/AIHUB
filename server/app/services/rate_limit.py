"""进程内滑动窗口限流（给免登录接口用）。

为什么是内存计数：本项目默认单进程 uvicorn（``aihub run``），一个字典足够；
换多进程 / 多副本部署时**必须**改成 Redis 或数据库计数，否则每个 worker
各算各的，实际额度会被放大到 N 倍。

接口刻意保持同步、无 await：单事件循环下「读窗口 → 判断 → 记一次」之间没有
让出点，也就没有竞态，不需要额外的锁。窗口是滑动窗口（按时间戳列表裁剪），
不是固定窗口，避免临界点突刺。
"""

from __future__ import annotations

import time
from collections import defaultdict, deque

# scope -> key -> 命中时间戳（单调时钟，不受系统时间调整影响）
_HITS: dict[str, dict[str, deque[float]]] = defaultdict(dict)
_CALLS = 0
_SWEEP_EVERY = 1024


def hit(scope: str, key: str, limit: int, window_seconds: float) -> bool:
    """记一次访问，返回「是否已被限流」。

    注意返回值语义：超限时**不**记录本次，调用方直接拒绝即可；
    未超限时记录本次并返回 False。
    """
    global _CALLS

    now = time.monotonic()
    bucket = _HITS[scope]
    hits = bucket.get(key)
    if hits is None:
        hits = deque()
        bucket[key] = hits

    while hits and now - hits[0] >= window_seconds:
        hits.popleft()

    if len(hits) >= limit:
        return True

    hits.append(now)

    _CALLS += 1
    if _CALLS % _SWEEP_EVERY == 0:
        _sweep(now, max(window_seconds, 60.0))
    return False


def _sweep(now: float, window_seconds: float) -> None:
    """把整个窗口都没命中的 key 丢掉，防止内存随随机 key（如伪造邮箱）无限增长。"""
    for bucket in _HITS.values():
        for key, hits in list(bucket.items()):
            while hits and now - hits[0] >= window_seconds:
                hits.popleft()
            if not hits:
                del bucket[key]


def reset(scope: str | None = None) -> None:
    """清空计数（测试用；生产代码不要调用）。"""
    if scope is None:
        _HITS.clear()
    else:
        _HITS.pop(scope, None)
