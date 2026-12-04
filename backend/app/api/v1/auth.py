"""认证路由：注册 / 登录 / 当前用户。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Response, status
from sqlalchemy import select

from app.api.deps import COOKIE_NAME, CurrentUser, DbSession
from app.core.config import settings
from app.core.security import create_access_token, hash_password, verify_password
from app.models import User
from app.schemas.auth import LoginRequest, RegisterRequest, Token
from app.schemas.user import UserOut

router = APIRouter(prefix="/auth", tags=["auth"])


def _issue_token(response: Response, user: User) -> Token:
    """签发 JWT：body 里给前端 axios 用，同时写 cookie 供原生下载使用。"""
    token = create_access_token(user.id, user.role)
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=settings.jwt_expires_minutes * 60,
        httponly=True,
        samesite="lax",
        path="/",
    )
    return Token(access_token=token)


@router.post(
    "/register",
    response_model=Token,
    status_code=status.HTTP_201_CREATED,
    # 关闭注册时同时从 OpenAPI 里摘掉该路由：cvat-ui 靠 schema 判断是否显示
    # 「注册账号」入口（reducers/server-api-reducer.ts）。
    include_in_schema=settings.allow_registration,
)
async def register(payload: RegisterRequest, response: Response, db: DbSession) -> Token:
    if not settings.allow_registration:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "管理员已关闭自助注册，请联系管理员开通账号",
        )
    exists = await db.scalar(select(User).where(User.username == payload.username))
    if exists is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "用户名已存在")

    user = User(
        username=payload.username,
        email=payload.email,
        password_hash=hash_password(payload.password),
        role="user",  # 注册账号固定普通用户
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return _issue_token(response, user)


@router.post("/login", response_model=Token)
async def login(payload: LoginRequest, response: Response, db: DbSession) -> Token:
    user = await db.scalar(select(User).where(User.username == payload.username))
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "用户名或密码错误")
    if not user.is_active:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "账号已禁用")
    return _issue_token(response, user)


@router.get("/me", response_model=UserOut)
async def me(user: CurrentUser) -> User:
    return user
