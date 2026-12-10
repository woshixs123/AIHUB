"""登录凭据与注册响应契约（问题 B）。

三条与上游对齐的行为：

1. 登录同时接受用户名与邮箱（上游 ``ACCOUNT_LOGIN_METHODS = {"username", "email"}``），
   前端凭据含 ``@`` 就发 ``email``，否则发 ``username``。
2. 登录失败一律同一文案 / 同一状态码，不区分「账号不存在」与「密码错误」。
3. 注册响应带 ``email`` / ``email_verification_required``，且反映**最终**状态
   （强制验证但邮件发不出去时，后端会把账号自动置为已验证）。
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

import httpx
import pytest
from fastapi import FastAPI
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1 import auth as auth_api
from app.core.security import hash_password
from app.db.base import get_db
from app.models import User
from app.schemas.auth import LoginRequest
from app.services import mailer, rate_limit, system_settings

# --------------------------------------------------------------------------- #
# schema 层
# --------------------------------------------------------------------------- #


def test_login_request_accepts_username_or_email():
    assert LoginRequest(username="admin", password="x").username == "admin"
    assert LoginRequest(email="a@b.com", password="x").email == "a@b.com"


@pytest.mark.parametrize("payload", [{}, {"username": "   "}, {"email": ""}])
def test_login_request_requires_one_credential(payload):
    with pytest.raises(ValidationError):
        LoginRequest(password="x", **payload)


def test_login_request_requires_password():
    with pytest.raises(ValidationError):
        LoginRequest(username="admin")


# --------------------------------------------------------------------------- #
# HTTP 层（需要 PostgreSQL；连不上就跳过）
# --------------------------------------------------------------------------- #


@dataclass
class Harness:
    client: httpx.AsyncClient
    session: AsyncSession
    user: User
    sent: list[dict] = field(default_factory=list)


def _settings(**overrides) -> dict:
    base = {
        "allow_registration": True,
        "password_min_length": 8,
        "email_verification": "none",
        "mail_address": "",
        "mail_host": "",
        "mail_port": 465,
        "mail_security": "ssl",
        "mail_auth_code": "",
        "mail_from_name": "",
    }
    base.update(overrides)
    return base


@pytest.fixture
async def harness(db_session: AsyncSession, monkeypatch) -> AsyncIterator[Harness]:
    session = db_session
    rate_limit.reset()

    user = User(
        username=f"login-{uuid.uuid4().hex[:8]}",
        email=f"login-{uuid.uuid4().hex[:8]}@Example.COM",
        password_hash=hash_password("Abcdef123!"),
        role="user",
        is_active=True,
        is_email_verified=True,
    )
    session.add(user)
    await session.commit()

    sent: list[dict] = []

    async def fake_send(_db, to, username, link):  # noqa: ANN001
        sent.append({"to": to, "username": username, "link": link})

    monkeypatch.setattr(mailer, "send_verification", fake_send)

    async def fake_load(_db):  # noqa: ANN001 - 签名对齐 system_settings.load
        return dict(_settings_override)

    monkeypatch.setattr(system_settings, "load", fake_load)

    app = FastAPI()
    app.include_router(auth_api.router)

    async def _db() -> AsyncIterator[AsyncSession]:
        yield session

    app.dependency_overrides[get_db] = _db

    harness = Harness(
        client=httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test"),
        session=session,
        user=user,
        sent=sent,
    )
    try:
        yield harness
    finally:
        await harness.client.aclose()
        rate_limit.reset()


_settings_override: dict = {}


@pytest.fixture(autouse=True)
def default_settings():
    global _settings_override  # noqa: PLW0603
    _settings_override = _settings()
    yield
    _settings_override = _settings()


async def _login(harness: Harness, **payload) -> httpx.Response:
    return await harness.client.post("/auth/login", json={"password": "Abcdef123!", **payload})


async def test_login_with_username(harness: Harness):
    response = await _login(harness, username=harness.user.username)
    assert response.status_code == 200, response.text
    assert response.json()["access_token"]


async def test_login_with_email_is_case_insensitive(harness: Harness):
    mixed = harness.user.email.swapcase()
    response = await _login(harness, email=mixed)
    assert response.status_code == 200, response.text
    assert response.json()["access_token"]

    # 前后空格也容忍（用户复制粘贴常见）
    response = await _login(harness, email=f"  {harness.user.email}  ")
    assert response.status_code == 200, response.text


async def test_wrong_password_and_unknown_account_are_indistinguishable(harness: Harness):
    bad_password = await harness.client.post(
        "/auth/login", json={"username": harness.user.username, "password": "wrong-one"}
    )
    unknown = await harness.client.post(
        "/auth/login", json={"username": "definitely-not-a-user", "password": "wrong-one"}
    )
    unknown_email = await harness.client.post(
        "/auth/login", json={"email": "nobody@example.com", "password": "wrong-one"}
    )
    # 三条路径的状态码与文案必须完全一致（防账号枚举）
    for response in (bad_password, unknown, unknown_email):
        assert response.status_code == 401
        assert response.json()["detail"] == bad_password.json()["detail"]


async def test_register_keeps_names_and_reports_verification_state(harness: Harness):
    username = f"reg-{uuid.uuid4().hex[:8]}"
    response = await harness.client.post(
        "/auth/register",
        json={
            "username": username,
            "email": f"{username}@example.com",
            "password": "Abcdef123!",
            "first_name": "三",
            "last_name": "张",
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["username"] == username
    assert body["email"] == f"{username}@example.com"
    assert (body["first_name"], body["last_name"]) == ("三", "张")
    # email_verification=none → 注册即验证，前端不该把用户引到「等邮件」页
    assert body["email_verification_required"] is False
    assert body["access_token"]


async def test_register_mandatory_reports_unverified(harness: Harness):
    global _settings_override  # noqa: PLW0603
    _settings_override = _settings(email_verification="mandatory")

    username = f"regv-{uuid.uuid4().hex[:8]}"
    response = await harness.client.post(
        "/auth/register",
        json={"username": username, "email": f"{username}@example.com", "password": "Abcdef123!"},
    )
    assert response.status_code == 201, response.text
    assert response.json()["email_verification_required"] is True
    assert harness.sent, "强制验证应当发信"


async def test_register_mandatory_falls_back_when_mail_fails(harness: Harness, monkeypatch):
    """发信失败时后端自动置为已验证，响应里的 email_verification_required 必须跟着变。"""
    global _settings_override  # noqa: PLW0603
    _settings_override = _settings(email_verification="mandatory")

    async def boom(*_args, **_kwargs):
        raise mailer.MailNotConfigured("no smtp")

    monkeypatch.setattr(mailer, "send_verification", boom)

    username = f"regf-{uuid.uuid4().hex[:8]}"
    response = await harness.client.post(
        "/auth/register",
        json={"username": username, "email": f"{username}@example.com", "password": "Abcdef123!"},
    )
    assert response.status_code == 201, response.text
    assert response.json()["email_verification_required"] is False

    created = await harness.session.scalar(select(User).where(User.username == username))
    assert created is not None
    assert created.is_email_verified is True
