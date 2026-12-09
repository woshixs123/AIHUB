"""重发验证邮件（``POST /api/auth/email/resend``）的契约测试。

上游 CVAT 的验证邮件重发走 allauth 的 ``/accounts/email``，前端页面只有一句
「Please, confirm your email」，没有重发入口。本项目把这个接口做成**免登录**，
因此必须满足三条硬约束（任务书阶段 5）：

1. 不论邮箱是否存在 / 是否已验证，一律 204（防账号枚举）；
2. 同一邮箱每分钟 1 次、同一 IP 每分钟 5 次，超过返回 429；
3. 已验证的账号不发信。

邮件发送用 monkeypatch 打桩，测试里只关心「有没有调用 / 调了几次」。
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1 import auth as auth_api
from app.db.base import get_db
from app.models import User
from app.services import mailer, rate_limit


@dataclass
class Harness:
    client: httpx.AsyncClient
    session: AsyncSession
    sent: list[dict] = field(default_factory=list)

    async def resend(self, email: str) -> httpx.Response:
        return await self.client.post("/auth/email/resend", json={"email": email})


@pytest.fixture
async def harness(db_session: AsyncSession, monkeypatch) -> AsyncIterator[Harness]:
    session = db_session

    sent: list[dict] = []

    async def fake_send(_db, to, username, link):  # noqa: ANN001 签名对齐 mailer.send_verification
        sent.append({"to": to, "username": username, "link": link})

    monkeypatch.setattr(mailer, "send_verification", fake_send)
    rate_limit.reset()

    app = FastAPI()
    app.include_router(auth_api.router)

    async def _db() -> AsyncIterator[AsyncSession]:
        yield session

    app.dependency_overrides[get_db] = _db

    harness = Harness(
        client=httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test"),
        session=session,
        sent=sent,
    )
    try:
        yield harness
    finally:
        await harness.client.aclose()
        rate_limit.reset()


async def _user(harness: Harness, *, verified: bool, email: str | None = None) -> User:
    user = User(
        username=f"u-{uuid.uuid4().hex[:8]}",
        password_hash="x",
        role="user",
        email=email or f"{uuid.uuid4().hex[:8]}@example.com",
        is_email_verified=verified,
    )
    harness.session.add(user)
    await harness.session.commit()
    return user


async def test_unverified_account_gets_a_new_email(harness: Harness):
    user = await _user(harness, verified=False)

    response = await harness.resend(user.email)

    assert response.status_code == 204
    assert response.content == b""
    assert len(harness.sent) == 1
    assert harness.sent[0]["to"] == user.email
    assert "/auth/email/confirm?token=" in harness.sent[0]["link"]


async def test_verified_account_gets_204_but_no_email(harness: Harness):
    user = await _user(harness, verified=True)

    response = await harness.resend(user.email)

    assert response.status_code == 204
    assert harness.sent == []


async def test_unknown_email_gets_204_but_no_email(harness: Harness):
    response = await harness.resend("nobody@example.com")

    assert response.status_code == 204
    assert harness.sent == []


async def test_invalid_address_is_still_uniform_204(harness: Harness):
    """不合法地址也走同一条路径：查不到用户 → 204，不泄露任何信息。"""
    response = await harness.resend("not-an-email")

    assert response.status_code == 204
    assert harness.sent == []


async def test_same_email_is_limited_to_one_per_minute(harness: Harness):
    user = await _user(harness, verified=False)

    first = await harness.resend(user.email)
    second = await harness.resend(user.email)

    assert first.status_code == 204
    assert second.status_code == 429
    assert second.json()["detail"] == "请求过于频繁，请稍后再试"
    assert len(harness.sent) == 1


async def test_ip_is_limited_to_five_per_minute(harness: Harness):
    for i in range(5):
        response = await harness.resend(f"ip-limit-{i}@example.com")
        assert response.status_code == 204, i

    blocked = await harness.resend("ip-limit-5@example.com")

    assert blocked.status_code == 429
    assert harness.sent == []


async def test_rate_limit_is_per_email_not_per_user_row(harness: Harness):
    """同一地址大小写不同也视为同一个邮箱（避免用大写绕过限流）。"""
    user = await _user(harness, verified=False)

    assert (await harness.resend(user.email)).status_code == 204
    assert (await harness.resend(user.email.upper())).status_code == 429
