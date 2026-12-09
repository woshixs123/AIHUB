"""FastAPI 公共依赖：当前用户 / 超级管理员。"""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.i18n import api_error
from app.core.security import decode_token
from app.db.base import get_db
from app.models import User
from app.services import access_tokens

bearer_scheme = HTTPBearer(auto_error=False)

DbSession = Annotated[AsyncSession, Depends(get_db)]
COOKIE_NAME = "aihub_token"
# 只读 PAT 放行的方法（对齐 DRF 的 SAFE_METHODS）
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def _extract_token(request: Request, credentials: HTTPAuthorizationCredentials | None) -> str:
    """三种取凭据的方式，按优先级：

    1. Authorization: Bearer —— 前端 axios 正常请求
    2. Cookie —— 登录时下发，供浏览器原生导航/下载（`<a href>` 带不了请求头）
    3. ?token= —— 极少数需要把链接直接贴到 <img>/<video> 的地方
    """
    if credentials is not None and credentials.credentials:
        return credentials.credentials
    cookie = request.cookies.get(COOKIE_NAME)
    if cookie:
        return cookie
    return request.query_params.get("token") or ""


async def get_current_user(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    db: DbSession,
) -> User:
    token = _extract_token(request, credentials)
    if not token:
        raise api_error(status.HTTP_401_UNAUTHORIZED, "auth.credentials_missing")

    # PAT 分支：序列以 aihub_pat_ 开头（JWT 是三段 base64url，不会撞）
    if access_tokens.looks_like_pat(token):
        return await _authenticate_pat(request, db, token)

    try:
        payload = decode_token(token)
        user_id = int(payload["sub"])
    except Exception as exc:
        raise api_error(status.HTTP_401_UNAUTHORIZED, "auth.token_invalid") from exc

    user = await db.get(User, user_id)
    if user is None or not user.is_active:
        raise api_error(status.HTTP_401_UNAUTHORIZED, "auth.user_not_found_or_inactive")
    return user


async def _authenticate_pat(request: Request, db: AsyncSession, raw: str) -> User:
    """用个人访问令牌认证（对齐上游 ``AccessTokenAuthentication``）。

    与 JWT 的三点差别：
    1. 令牌可能过期，且可以被持有者随时删掉 —— 每次都查库；
    2. ``read_only`` 的令牌只允许安全方法（GET / HEAD / OPTIONS），
       对齐上游「read-only or not」的基本访问控制；
    3. 认证成功要记 ``last_used_date``（有写入节流）。
    """
    token = await access_tokens.find_by_raw(db, raw)
    if token is None:
        # 与 JWT 失效同一套文案：不区分「不存在」和「哈希对不上」，避免探测
        raise api_error(status.HTTP_401_UNAUTHORIZED, "auth.token_invalid")
    if access_tokens.is_expired(token):
        raise api_error(status.HTTP_401_UNAUTHORIZED, "token.expired")

    user = await db.get(User, token.owner_id)
    if user is None or not user.is_active:
        raise api_error(status.HTTP_401_UNAUTHORIZED, "auth.user_not_found_or_inactive")

    if token.read_only and request.method.upper() not in SAFE_METHODS:
        # 先判权限再记 last_used：被拒的写请求不算「使用过」
        raise api_error(status.HTTP_403_FORBIDDEN, "token.read_only")

    # 供令牌相关端点识别「这次请求是 PAT 发起的」（PAT 不能管理 PAT）
    request.state.pat_id = token.id
    request.state.pat_read_only = token.read_only
    await access_tokens.touch(db, token)
    return user


async def ensure_not_pat(request: Request) -> None:
    """禁止「用 PAT 登录的会话」管理 PAT（对齐上游
    ``access_tokens/permissions.py`` 里 token-authenticated clients 的限制）。

    密码修改等敏感操作也用得上，所以做成独立依赖而不是塞进 get_current_user。
    """
    if getattr(request.state, "pat_id", None) is not None:
        raise api_error(status.HTTP_403_FORBIDDEN, "token.cannot_manage")


async def get_current_superuser(
    user: Annotated[User, Depends(get_current_user)],
) -> User:
    if user.role != "superuser":
        raise api_error(status.HTTP_403_FORBIDDEN, "auth.admin_required")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]
SuperUser = Annotated[User, Depends(get_current_superuser)]
NotPat = Annotated[None, Depends(ensure_not_pat)]
