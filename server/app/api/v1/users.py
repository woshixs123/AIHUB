"""用户路由：列表（管理员）+ 改资料（本人或管理员）+ 角色 / 启停 / 重置口令（管理员）。

权限对齐 CVAT 的 `cvat/apps/engine/rules/users.rego`：

    allow if { input.scope in {UPDATE_PERSONAL_DATA, DELETE}
               input.auth.user.id == input.resource.id }

也就是说**本人可以改自己的个人资料**（first_name / last_name），其余 scope
（`update:email`、`update:permissions`）只由 `utils.is_admin` 放行。前端个人
信息页把邮箱与用户名渲染成 disabled，走的是同一个判断（`UserSerializer`
只在 is_self 或超管时返回全字段）。
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select

from app.api.deps import CurrentUser, DbSession
from app.core.password import validate_password
from app.core.security import hash_password
from app.models import User
from app.schemas.common import Page
from app.schemas.user import UserOut, UserUpdate
from app.services import system_settings

router = APIRouter(prefix="/users", tags=["users"])


@router.get("", response_model=Page[UserOut])
async def list_users(db: DbSession, current: CurrentUser) -> Page[UserOut]:
    stmt = select(User).order_by(User.id)
    # users.rego 的 base_filter：管理员看全部，普通用户只看自己（沙箱态）
    if current.role != "superuser":
        stmt = stmt.where(User.id == current.id)
    users = list(await db.scalars(stmt))
    return Page(count=len(users), results=users)


@router.patch("/{user_id}", response_model=UserOut)
async def update_user(
    user_id: int,
    payload: UserUpdate,
    db: DbSession,
    current: CurrentUser,
) -> User:
    user = await db.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "用户不存在")

    is_admin = current.role == "superuser"
    is_self = user.id == current.id
    # users.rego：view 允许自己；update 只对 UPDATE_PERSONAL_DATA 放行给自己
    if not (is_admin or is_self):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "只能修改自己的资料")

    if not is_admin:
        # update:email / update:permissions 没有 self 分支，只有 admin 有
        if payload.email is not None and payload.email != user.email:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "邮箱只能由管理员修改")
        if payload.role is not None or payload.is_active is not None:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "角色与启用状态只能由管理员修改")
        # password 不在 rego 的 personal_data 映射里：本人改口令走
        # POST /api/auth/password/change（要校验旧口令），不能从 PATCH 绕过去
        if payload.password:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN, "请通过修改密码接口（/api/auth/password/change）操作"
            )

    # 防止管理员把自己降权/停用后再也进不来（只能用脚本救）
    if is_admin and is_self and (payload.role is not None or payload.is_active is not None):
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "不能修改自己的角色或启用状态，请让另一位管理员操作",
        )

    if payload.email is not None and payload.email != user.email:
        dup = await db.scalar(select(User).where(User.email == payload.email, User.id != user.id))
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
