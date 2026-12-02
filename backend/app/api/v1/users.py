"""用户路由（管理员）。"""

from __future__ import annotations

from fastapi import APIRouter
from sqlalchemy import select

from app.api.deps import DbSession, SuperUser
from app.models import User
from app.schemas.common import Page
from app.schemas.user import UserOut

router = APIRouter(prefix="/users", tags=["users"])


@router.get("", response_model=Page[UserOut])
async def list_users(db: DbSession, _: SuperUser) -> Page[UserOut]:
    users = list(await db.scalars(select(User).order_by(User.id)))
    return Page(count=len(users), results=users)
