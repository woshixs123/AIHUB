"""个人访问令牌（PAT）接口。

对齐上游 ``cvat/apps/access_tokens/views.py::AccessTokensViewSet``：挂在
``/api/auth/access_tokens`` 下（``cvat/apps/access_tokens/urls.py`` 把 viewset
注册成 ``auth/access_tokens``），前端 ``server-proxy.ts`` 打的正是这个前缀。

路径与语义：

- ``GET    /auth/access_tokens``        我的令牌列表（只列可用的：未过期）
- ``POST   /auth/access_tokens``        新建，响应里**只此一次**给明文 ``value``
- ``GET    /auth/access_tokens/{id}``   单条
- ``PATCH  /auth/access_tokens/{id}``   改名 / 改有效期 / 改只读
- ``DELETE /auth/access_tokens/{id}``   撤销（删行）
- ``GET    /auth/access_tokens/self``   当前请求所用令牌的详情（只能用 PAT 调）

权限：
- 一律只能看/改**自己**的令牌（不是自己的按 404，避免枚举）；
- 用 PAT 认证的会话**只能读**令牌（列表 / 详情 / ``self``），不能新建、修改、撤销 ——
  对应上游 ``rules/access_token_plugin.access_tokens.rego`` 里只 allow ``list`` / ``view``
  的两条规则；
- 每人可用令牌数有上限（``settings.access_token_max_per_user``）。
"""

from __future__ import annotations

from fastapi import APIRouter, Query, Request, status
from sqlalchemy import select

from app.api.deps import CurrentUser, DbSession, NotPat
from app.core.config import settings
from app.core.i18n import api_error
from app.models import AccessToken
from app.schemas.common import Page
from app.schemas.token import AccessTokenCreate, AccessTokenOut, AccessTokenUpdate
from app.services import access_tokens

router = APIRouter(prefix="/auth/access_tokens", tags=["auth"])


def _out(token: AccessToken, raw: str | None = None) -> AccessTokenOut:
    item = AccessTokenOut.model_validate(token)
    item.value = raw  # 只有创建时调用方传明文
    return item


async def _get_own_token(token_id: int, db: DbSession, user: CurrentUser) -> AccessToken:
    token = await db.get(AccessToken, token_id)
    if token is None or token.owner_id != user.id:
        raise api_error(status.HTTP_404_NOT_FOUND, "token.not_found")
    return token


@router.get("", response_model=Page[AccessTokenOut])
async def list_tokens(
    db: DbSession,
    user: CurrentUser,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=100, ge=1, le=500),
    search: str | None = Query(default=None, max_length=128),
) -> Page[AccessTokenOut]:
    """我的令牌列表。

    上游用 ``get_usable_keys()``：过期的不列（已过期但没删的行不该出现在界面上）。
    排序 ``-id``（上游 ``ordering = "-id"``）。
    分页参数照 DRF 的 ``page`` / ``page_size``，前端 ``fetchAllPaginated`` 会带。
    """
    stmt = (
        select(AccessToken)
        .where(AccessToken.owner_id == user.id, access_tokens.usable_stmt())
        .order_by(AccessToken.id.desc())
    )
    if search:
        stmt = stmt.where(AccessToken.name.ilike(f"%{search}%"))

    all_rows = list(await db.scalars(stmt))
    start = (page - 1) * page_size
    rows = all_rows[start:start + page_size]
    return Page(count=len(all_rows), results=[_out(token) for token in rows])


@router.post("", response_model=AccessTokenOut, status_code=status.HTTP_201_CREATED)
async def create_token(
    payload: AccessTokenCreate,
    db: DbSession,
    user: CurrentUser,
    _: NotPat,
) -> AccessTokenOut:
    """新建令牌。明文只在这次响应里出现，之后库里只剩哈希。"""
    total = await access_tokens.count_usable(db, user.id)
    limit = settings.access_token_max_per_user
    if 0 <= limit <= total:
        raise api_error(status.HTTP_400_BAD_REQUEST, "token.max_count", limit=limit)

    raw, prefix, hashed = access_tokens.generate_token()
    token = AccessToken(
        name=payload.name,
        prefix=prefix,
        hashed_key=hashed,
        read_only=payload.read_only,
        expiry_date=payload.expiry_date,
        owner_id=user.id,
    )
    db.add(token)
    await db.commit()
    await db.refresh(token, attribute_names=["owner"])
    return _out(token, raw)


@router.get("/self", response_model=AccessTokenOut)
async def get_self_token(request: Request, db: DbSession, user: CurrentUser) -> AccessTokenOut:
    """当前请求所用令牌的详情（上游 ``@action(detail=False) def self``）。

    必须声明在 ``/{token_id}`` 之前，否则 "self" 会被当成 id 解析。
    上游这个 action 只挂 ``AccessTokenAuthentication``，JWT / 浏览器 cookie 请求
    在认证阶段就被挡掉（401），这里同样返回 401。
    """
    token_id = getattr(request.state, "pat_id", None)
    if token_id is None:
        raise api_error(status.HTTP_401_UNAUTHORIZED, "token.self_required")
    token = await db.get(AccessToken, token_id)
    if token is None or token.owner_id != user.id:
        raise api_error(status.HTTP_404_NOT_FOUND, "token.not_found")
    return _out(token)


@router.get("/{token_id}", response_model=AccessTokenOut)
async def get_token(token_id: int, db: DbSession, user: CurrentUser) -> AccessTokenOut:
    return _out(await _get_own_token(token_id, db, user))


@router.patch("/{token_id}", response_model=AccessTokenOut)
async def update_token(
    token_id: int,
    payload: AccessTokenUpdate,
    db: DbSession,
    user: CurrentUser,
    _: NotPat,
) -> AccessTokenOut:
    """改名 / 改有效期 / 改只读；没传的字段不动（PATCH 语义）。"""
    token = await _get_own_token(token_id, db, user)
    fields = payload.model_dump(exclude_unset=True)
    if "name" in fields and fields["name"] is not None:
        token.name = fields["name"]
    if "read_only" in fields and fields["read_only"] is not None:
        token.read_only = fields["read_only"]
    if "expiry_date" in fields:
        # 显式传 null 表示「改成永不过期」，与「没传」区分开
        token.expiry_date = fields["expiry_date"]
    await db.commit()
    await db.refresh(token)
    return _out(token)


@router.delete("/{token_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_token(token_id: int, db: DbSession, user: CurrentUser, _: NotPat) -> None:
    token = await _get_own_token(token_id, db, user)
    await db.delete(token)
    await db.commit()
