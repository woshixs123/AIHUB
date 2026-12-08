"""后台操作审计。

只负责「往 audit_logs 里写一条」，事务由调用方提交（和业务改动同一个事务，
避免出现「改了但没记」）。actor_username 存快照，用户被删后仍能读出来是谁干的。
"""

from __future__ import annotations

from fastapi import Request

from app.models import AuditLog, User


def client_ip(request: Request) -> str:
    """局域网环境通常没有反代；有 X-Forwarded-For 时取第一段。"""
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else ""


def record(
    db,
    *,
    actor: User | None,
    action: str,
    target_type: str = "",
    target_id: str | int = "",
    summary: str = "",
    request: Request | None = None,
) -> AuditLog:
    entry = AuditLog(
        actor_id=actor.id if actor else None,
        actor_username=actor.username if actor else "",
        action=action,
        target_type=target_type,
        target_id=str(target_id),
        summary=summary,
        ip=client_ip(request) if request else "",
    )
    db.add(entry)
    return entry
