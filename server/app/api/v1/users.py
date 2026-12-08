"""用户路由（管理员）：列表 + 改角色 / 启停 / 重置口令。

普通用户只能看到自己（/api/auth/me），这里全部要求 superuser。
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select

from app.api.deps import DbSession, SuperUser
from app.core.password import validate_password
from app.core.security import hash_password
from app.models import User
from app.schemas.common import Page
from app.schemas.user import UserOut, UserUpdate
from app.services import system_settings

router = APIRouter(prefix="/users", tags=["users"])


@router.get("", response_model=Page[UserOut])
async def list_users(db: DbSession, _: SuperUser) -> Page[UserOut]:
    users = list(await db.scalars(select(User).order_by(User.id)))
    return Page(count=len(users), results=users)


@router.patch("/{user_id}", response_model=UserOut)
async def update_user(
    user_id: int,
    payload: UserUpdate,
    db: DbSession,
    admin: SuperUser,
) -> User:
    user = await db.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "用户不存在")

    # 防止管理员把自己降权/停用后再也进不来（只能用脚本救）
    if user.id == admin.id and (payload.role is not None or payload.is_active is not None):
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "不能修改自己的角色或启用状态，请让另一位管理员操作",
        )

    if payload.email is not None and payload.email != user.email:
        dup = await db.scalar(
            select(User).where(User.email == payload.email, User.id != user.id)
        )
        if dup is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, "邮箱已被其他账号使用")
        user.email = payload.email or None

    if payload.role is not None:
        user.role = payload.role
    if payload.is_active is not None:
        user.is_active = payload.is_active
    if payload.last_name is not None:
        user.last_name = payload.last_name.strip()
    if payload.first_name is not None:
        user.first_name = payload.first_name.strip()
    if payload.password:
        # 长度上限/纯数字等规则由后台配置决定，见 app/core/password.py
        cfg = await system_settings.load(db)
        try:
            validate_password(payload.password, cfg["password_min_length"])
        except ValueError as exc:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
        user.password_hash = hash_password(payload.password)

    await db.commit()
    await db.refresh(user)
    return user
