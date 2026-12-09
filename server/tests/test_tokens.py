"""个人访问令牌（PAT）的契约测试。

对齐上游 ``cvat/apps/access_tokens/``：``AccessTokenAuthentication``（Bearer + 令牌）、
``AccessTokenReadSerializer`` 的字段形状、``access_tokens.rego`` 与
``access_token_plugin.access_tokens.rego`` 的权限规则。

这里**不**覆盖 ``get_current_user``：测试走真实认证依赖（JWT 用 ``create_access_token``
现签，PAT 用创建接口拿明文），否则测不到「PAT 分支」这个本阶段的重点。

连接的是真实 PostgreSQL，会话绑外层事务、``join_transaction_mode="create_savepoint"``，
结束后整体回滚（见 conftest.py）。
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1 import projects as projects_api
from app.api.v1 import tokens as tokens_api
from app.core.config import settings
from app.core.security import create_access_token
from app.db.base import get_db
from app.models import AccessToken, User
from app.schemas.token import AccessTokenOut
from app.services import access_tokens


@dataclass
class Harness:
    client: httpx.AsyncClient
    session: AsyncSession
    user: User
    other: User
    store: dict = field(default_factory=dict)

    def jwt(self, user: User | None = None) -> dict[str, str]:
        """现签一条 JWT（与 /api/auth/login 下发的是同一个签发函数）。"""
        target = user or self.user
        return {"Authorization": f"Bearer {create_access_token(target.id, target.role)}"}

    async def create(self, token_name="t", read_only=True, expiry_date=None, **headers):
        return await self.client.post(
            "/auth/access_tokens",
            json={"name": token_name, "read_only": read_only, "expiry_date": expiry_date},
            headers=headers or self.jwt(),
        )

    async def create_pat(self, read_only=True) -> str:
        """建一条令牌并返回明文。"""
        response = await self.create(token_name=f"pat-{uuid.uuid4().hex[:6]}", read_only=read_only)
        assert response.status_code == 201, response.text
        return response.json()["value"]


@pytest.fixture
async def harness(db_session: AsyncSession) -> AsyncIterator[Harness]:
    session = db_session
    user = User(username=f"pat-{uuid.uuid4().hex[:8]}", password_hash="x", role="user")
    other = User(username=f"pat-{uuid.uuid4().hex[:8]}", password_hash="x", role="user")
    session.add_all([user, other])
    await session.commit()

    app = FastAPI()
    app.include_router(tokens_api.router)
    # projects 路由用于验证「只读令牌不能写业务数据」（这里只要 POST 能通/被挡）
    app.include_router(projects_api.router)

    async def _db() -> AsyncIterator[AsyncSession]:
        yield session

    app.dependency_overrides[get_db] = _db

    harness = Harness(
        client=httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test"),
        session=session,
        user=user,
        other=other,
    )
    try:
        yield harness
    finally:
        await harness.client.aclose()


# --------------------------------------------------------------------------- #
# 纯函数层
# --------------------------------------------------------------------------- #


def test_token_format_and_hash():
    raw, prefix, hashed = access_tokens.generate_token()
    assert raw.startswith(access_tokens.PAT_PREFIX)
    assert len(raw) == len(access_tokens.PAT_PREFIX) + 40
    assert prefix == raw[: len(access_tokens.PAT_PREFIX) + 8]
    assert prefix in raw
    # 库里只有哈希：明文不会成为哈希的一部分
    assert hashed == access_tokens.hash_token(raw)
    assert len(hashed) == 64 and raw not in hashed
    # 两次生成必须不同（160 bit 随机）
    assert access_tokens.generate_token()[0] != raw


def test_looks_like_pat_only_matches_own_prefix():
    assert access_tokens.looks_like_pat("aihub_pat_abc")
    assert not access_tokens.looks_like_pat("eyJhbGciOiJIUzI1NiJ9.x.y")
    assert not access_tokens.looks_like_pat("")
    assert not access_tokens.looks_like_pat("Bearer aihub_pat_x")


def test_is_expired_semantics():
    now = datetime.now(UTC)
    never = AccessToken(name="a", prefix="p", hashed_key="h", read_only=True, expiry_date=None)
    past = AccessToken(
        name="b", prefix="p", hashed_key="h", read_only=True, expiry_date=now - timedelta(minutes=1)
    )
    future = AccessToken(
        name="c", prefix="p", hashed_key="h", read_only=True, expiry_date=now + timedelta(minutes=1)
    )
    assert access_tokens.is_expired(never, now) is False
    assert access_tokens.is_expired(past, now) is True
    assert access_tokens.is_expired(future, now) is False


def test_token_out_field_names():
    """对外字段与上游 ReadSerializer 一致；``value`` 默认为空。"""
    payload = {
        "id": 7,
        "name": "n",
        "created_at": "2026-01-02T03:04:05Z",
        "updated_at": "2026-01-02T03:04:05Z",
        "expiry_date": None,
        "last_used_date": None,
        "read_only": True,
        "owner": None,
    }
    out = AccessTokenOut.model_validate(payload)
    dumped = out.model_dump(mode="json")
    assert dumped["created_date"].startswith("2026-01-02T03:04:05")
    assert dumped["value"] is None
    assert set(dumped) == {
        "id",
        "name",
        "created_date",
        "updated_date",
        "expiry_date",
        "last_used_date",
        "read_only",
        "owner",
        "value",
    }


# --------------------------------------------------------------------------- #
# HTTP 层
# --------------------------------------------------------------------------- #


async def test_create_returns_plaintext_once_and_lists_without_it(harness: Harness):
    created = await harness.create(token_name="first")
    assert created.status_code == 201, created.text
    body = created.json()
    raw = body["value"]
    assert raw.startswith("aihub_pat_")
    assert body["read_only"] is True  # 默认只读（上游默认 True）
    assert body["last_used_date"] is None
    assert body["owner"]["username"] == harness.user.username

    listed = await harness.client.get("/auth/access_tokens", headers=harness.jwt())
    assert listed.status_code == 200
    tokens = listed.json()["results"]
    assert [t["name"] for t in tokens] == ["first"]
    assert listed.json()["count"] == 1
    assert tokens[0]["value"] is None, "列表不能回明文"
    # 库里存的是哈希，明文任何列都不该出现
    row = await harness.session.get(AccessToken, tokens[0]["id"])
    assert row.hashed_key == access_tokens.hash_token(raw)
    assert row.hashed_key != raw


async def test_pat_authenticates_like_a_login(harness: Harness):
    raw = await harness.create_pat()
    me = await harness.client.get("/projects", headers={"Authorization": f"Bearer {raw}"})
    assert me.status_code == 200
    assert me.json()["count"] == 0  # 只是「认得出这个人」：他自己的项目还是空的
    # /auth/access_tokens/self 只有 PAT 能调
    self_info = await harness.client.get(
        "/auth/access_tokens/self", headers={"Authorization": f"Bearer {raw}"}
    )
    assert self_info.status_code == 200
    assert self_info.json()["value"] is None
    by_jwt = await harness.client.get("/auth/access_tokens/self", headers=harness.jwt())
    assert by_jwt.status_code == 401


async def test_unknown_or_expired_pat_is_rejected(harness: Harness):
    bogus = await harness.client.get(
        "/projects", headers={"Authorization": f"Bearer {access_tokens.PAT_PREFIX}deadbeef"}
    )
    assert bogus.status_code == 401

    raw = await harness.create_pat()
    token_id = (await harness.client.get("/auth/access_tokens", headers=harness.jwt())).json()[
        "results"
    ][0]["id"]
    past = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()
    patched = await harness.client.patch(
        f"/auth/access_tokens/{token_id}", json={"expiry_date": past}, headers=harness.jwt()
    )
    assert patched.status_code == 200, patched.text
    expired = await harness.client.get("/projects", headers={"Authorization": f"Bearer {raw}"})
    assert expired.status_code == 401
    assert expired.json()["detail"] == "访问令牌已过期"


async def test_revoked_pat_stops_working(harness: Harness):
    raw = await harness.create_pat()
    token_id = (await harness.client.get("/auth/access_tokens", headers=harness.jwt())).json()[
        "results"
    ][0]["id"]
    assert (
        await harness.client.delete(f"/auth/access_tokens/{token_id}", headers=harness.jwt())
    ).status_code == 204
    assert (
        await harness.client.get("/projects", headers={"Authorization": f"Bearer {raw}"})
    ).status_code == 401
    listed = await harness.client.get("/auth/access_tokens", headers=harness.jwt())
    assert listed.json()["count"] == 0


async def test_read_only_pat_cannot_write(harness: Harness):
    ro = await harness.create_pat(read_only=True)
    rw = await harness.create_pat(read_only=False)

    # 只读令牌：读可以
    assert (await harness.client.get("/projects", headers={"Authorization": f"Bearer {ro}"})).status_code == 200
    # 只读令牌：写业务数据被挡（403 + 明确文案，不是 401 —— 身份是认得的）
    blocked = await harness.client.post(
        "/projects", json={"name": "nope"}, headers={"Authorization": f"Bearer {ro}"}
    )
    assert blocked.status_code == 403
    assert "只读" in blocked.json()["detail"]
    # 非只读令牌：同样的写可以过
    allowed = await harness.client.post(
        "/projects", json={"name": "ok"}, headers={"Authorization": f"Bearer {rw}"}
    )
    assert allowed.status_code == 201, allowed.text


async def test_read_only_pat_can_still_use_safe_methods(harness: Harness):
    """HEAD / OPTIONS 也算安全方法（对齐 DRF SAFE_METHODS）。

    FastAPI 不会给 ``GET`` 路由自动注册 ``HEAD``，所以实际状态码是 405。
    这里要断言的是「不是被只读规则挡下的 403」——405 说明已经过了鉴权。
    """
    raw = await harness.create_pat(read_only=True)
    headers = {"Authorization": f"Bearer {raw}"}
    for method in ("head", "options"):
        response = await getattr(harness.client, method)("/projects", headers=headers)
        assert response.status_code != 403, f"{method.upper()} 不该被只读令牌挡住"


async def test_pat_cannot_create_update_or_delete_tokens(harness: Harness):
    """PAT 会话只能读令牌，不能管理 —— 上游 plugin rego 只 allow list / view。"""
    raw = await harness.create_pat()
    pat_headers = {"Authorization": f"Bearer {raw}"}

    assert (await harness.client.get("/auth/access_tokens", headers=pat_headers)).status_code == 200
    created = await harness.client.post(
        "/auth/access_tokens", json={"name": "from-pat"}, headers=pat_headers
    )
    assert created.status_code == 403
    token_id = (await harness.client.get("/auth/access_tokens", headers=pat_headers)).json()[
        "results"
    ][0]["id"]
    assert (
        await harness.client.patch(
            f"/auth/access_tokens/{token_id}", json={"name": "x"}, headers=pat_headers
        )
    ).status_code == 403
    assert (
        await harness.client.delete(f"/auth/access_tokens/{token_id}", headers=pat_headers)
    ).status_code == 403


async def test_tokens_are_private_to_their_owner(harness: Harness):
    await harness.create_pat()
    token_id = (await harness.client.get("/auth/access_tokens", headers=harness.jwt())).json()[
        "results"
    ][0]["id"]

    other_headers = harness.jwt(harness.other)
    # 别人的令牌一律按 404（不暴露存在性）
    assert (
        await harness.client.get(f"/auth/access_tokens/{token_id}", headers=other_headers)
    ).status_code == 404
    assert (
        await harness.client.patch(
            f"/auth/access_tokens/{token_id}", json={"name": "x"}, headers=other_headers
        )
    ).status_code == 404
    assert (
        await harness.client.delete(f"/auth/access_tokens/{token_id}", headers=other_headers)
    ).status_code == 404
    # 列表也看不到
    assert (await harness.client.get("/auth/access_tokens", headers=other_headers)).json()["count"] == 0


async def test_per_user_limit(harness: Harness, monkeypatch):
    monkeypatch.setattr(settings, "access_token_max_per_user", 2, raising=False)
    assert (await harness.create(token_name="a")).status_code == 201
    assert (await harness.create(token_name="b")).status_code == 201
    third = await harness.create(token_name="c")
    assert third.status_code == 400
    assert "2" in third.json()["detail"]
    # 上限只算自己的：别人照样能建
    assert (
        await harness.client.post(
            "/auth/access_tokens", json={"name": "other"}, headers=harness.jwt(harness.other)
        )
    ).status_code == 201


async def test_update_fields_and_patch_semantics(harness: Harness):
    created = (await harness.create(token_name="orig", read_only=True)).json()
    token_id = created["id"]

    renamed = await harness.client.patch(
        f"/auth/access_tokens/{token_id}", json={"name": "renamed"}, headers=harness.jwt()
    )
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "renamed"
    assert renamed.json()["read_only"] is True  # 没传的字段不动

    unlocked = await harness.client.patch(
        f"/auth/access_tokens/{token_id}", json={"read_only": False}, headers=harness.jwt()
    )
    assert unlocked.json()["read_only"] is False

    future = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    dated = await harness.client.patch(
        f"/auth/access_tokens/{token_id}", json={"expiry_date": future}, headers=harness.jwt()
    )
    assert dated.json()["expiry_date"] is not None
    # 显式传 null = 改回永不过期
    cleared = await harness.client.patch(
        f"/auth/access_tokens/{token_id}", json={"expiry_date": None}, headers=harness.jwt()
    )
    assert cleared.json()["expiry_date"] is None


async def test_last_used_date_is_throttled(harness: Harness, monkeypatch):
    """两次请求之间间隔小于阈值时不重复写库（上游同样有节流）。"""
    raw = await harness.create_pat()
    headers = {"Authorization": f"Bearer {raw}"}
    assert (await harness.client.get("/projects", headers=headers)).status_code == 200
    token_id = (await harness.client.get("/auth/access_tokens", headers=harness.jwt())).json()[
        "results"
    ][0]["id"]
    first = (await harness.client.get(f"/auth/access_tokens/{token_id}", headers=harness.jwt())).json()[
        "last_used_date"
    ]
    assert first is not None

    # 把阈值放大到 1 小时：紧接着的请求不应再更新
    monkeypatch.setattr(settings, "access_token_last_use_interval_seconds", 3600, raising=False)
    assert (await harness.client.get("/projects", headers=headers)).status_code == 200
    second = (await harness.client.get(f"/auth/access_tokens/{token_id}", headers=harness.jwt())).json()[
        "last_used_date"
    ]
    assert second == first

    # 阈值调成 0：下一次请求必须更新
    monkeypatch.setattr(settings, "access_token_last_use_interval_seconds", 0, raising=False)
    assert (await harness.client.get("/projects", headers=headers)).status_code == 200
    third = (await harness.client.get(f"/auth/access_tokens/{token_id}", headers=harness.jwt())).json()[
        "last_used_date"
    ]
    assert third > first


async def test_deactivated_user_token_is_rejected(harness: Harness):
    """用户被停用后，手里已有的令牌立刻失效（上游同样只认 active 用户）。"""
    raw = await harness.create_pat()
    harness.user.is_active = False
    await harness.session.commit()
    response = await harness.client.get("/projects", headers={"Authorization": f"Bearer {raw}"})
    assert response.status_code == 401
