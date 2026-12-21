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

from fastapi import APIRouter, Query, status
from sqlalchemy import func, or_, select

from app.api.deps import CurrentUser, DbSession
from app.core.i18n import LocalizedError, api_error, api_error_from
from app.core.password import validate_password
from app.core.security import hash_password
from app.models import User
from app.schemas.common import Page
from app.schemas.user import UserOut, UserUpdate
from app.services import system_settings

router = APIRouter(prefix="/users", tags=["users"])


@router.get("", response_model=Page[UserOut])
async def list_users(
    db: DbSession, current: CurrentUser,
    search: str = "", limit: int | None = Query(None, ge=1, le=100),
    is_active: bool | None = None, user_id: int | None = Query(None, alias="id"),
) -> Page[UserOut]:
    stmt = select(User).order_by(User.id)
    # users.rego 的 base_filter：管理员看全部，普通用户只看自己（沙箱态）
    if current.role != "superuser":
        stmt = stmt.where(User.id == current.id)
    if user_id is not None:
        stmt = stmt.where(User.id == user_id)
    if is_active is not None:
        stmt = stmt.where(User.is_active == is_active)
    if term := search.strip():
        stmt = stmt.where(or_(
            User.username.icontains(term, autoescape=True),
            User.first_name.icontains(term, autoescape=True),
            User.last_name.icontains(term, autoescape=True),
        ))
    if limit is None:
        users = list(await db.scalars(stmt))
        return Page(count=len(users), results=users)
    rows = (await db.execute(stmt.add_columns(func.count().over()).limit(limit))).all()
    return Page(count=rows[0][1] if rows else 0, results=[row[0] for row in rows])


@router.get("/self", response_model=UserOut)
async def get_self(current: CurrentUser) -> User:
    """当前登录用户（CVAT 契约 ``GET /api/users/self``）。

    上游 ``cvat-core/src/server-proxy.ts::getSelf`` 打的就是这个路径；本项目的
    cvat-core 为了兼容早期后端把它改成了 ``/auth/me``（见 server-proxy 注释），
    两条都能用。保留这个别名有两个实际用途：外部脚本 / PAT 用户按 CVAT 文档调用，
    以及 ``api-check`` 能把「前端 /auth/me」与「后端 /users/self」分开对账。

    **必须声明在 `/{user_id}` 之前**：FastAPI 按注册顺序匹配，否则 "self" 会被
    当成 int 参数解析失败（405/422）。
    """
    return current


@router.patch("/{user_id}", response_model=UserOut)
async def update_user(
    user_id: int,
    payload: UserUpdate,
    db: DbSession,
    current: CurrentUser,
) -> User:
    user = await db.get(User, user_id)
    if user is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "user.not_found")

    is_admin = current.role == "superuser"
    is_self = user.id == current.id
    # users.rego：view 允许自己；update 只对 UPDATE_PERSONAL_DATA 放行给自己
    if not (is_admin or is_self):
        raise api_error(status.HTTP_403_FORBIDDEN, "user.self_only")

    if not is_admin:
        # update:email / update:permissions 没有 self 分支，只有 admin 有
        if payload.email is not None and payload.email != user.email:
            raise api_error(status.HTTP_403_FORBIDDEN, "user.email_admin_only")
        if payload.role is not None or payload.is_active is not None:
            raise api_error(status.HTTP_403_FORBIDDEN, "user.role_active_admin_only")
        # password 不在 rego 的 personal_data 映射里：本人改口令走
        # POST /api/auth/password/change（要校验旧口令），不能从 PATCH 绕过去
        if payload.password:
            raise api_error(
                status.HTTP_403_FORBIDDEN, "user.password_via_endpoint"
            )

    # 防止管理员把自己降权/停用后再也进不来（只能用脚本救）
    if is_admin and is_self and (payload.role is not None or payload.is_active is not None):
        raise api_error(
            status.HTTP_400_BAD_REQUEST,
            "user.role_admin_only",
        )

    if payload.email is not None and payload.email != user.email:
        dup = await db.scalar(select(User).where(User.email == payload.email, User.id != user.id))
        if dup is not None:
            raise api_error(status.HTTP_409_CONFLICT, "user.email_taken")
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
        except (ValueError, LocalizedError) as exc:
            raise api_error_from(status.HTTP_400_BAD_REQUEST, exc) from exc
        user.password_hash = hash_password(payload.password)

    await db.commit()
    await db.refresh(user)
    return user
