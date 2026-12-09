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

bearer_scheme = HTTPBearer(auto_error=False)

DbSession = Annotated[AsyncSession, Depends(get_db)]
COOKIE_NAME = "aihub_token"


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
    try:
        payload = decode_token(token)
        user_id = int(payload["sub"])
    except Exception as exc:
        raise api_error(status.HTTP_401_UNAUTHORIZED, "auth.token_invalid") from exc

    user = await db.get(User, user_id)
    if user is None or not user.is_active:
        raise api_error(status.HTTP_401_UNAUTHORIZED, "auth.user_not_found_or_inactive")
    return user


async def get_current_superuser(
    user: Annotated[User, Depends(get_current_user)],
) -> User:
    if user.role != "superuser":
        raise api_error(status.HTTP_403_FORBIDDEN, "auth.admin_required")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]
SuperUser = Annotated[User, Depends(get_current_superuser)]
