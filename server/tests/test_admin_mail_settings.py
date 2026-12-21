"""后台「邮件服务」保存的授权码语义（问题 D）。

前端已把「保存授权码」按钮合并进底部统一的「保存」，因此后端必须保证：

- payload 里**没有** ``mail_auth_code`` 键 → 已保存的授权码保持不变；
- 有值 → 覆盖；
- 空串 → 清除。

同时授权码是 secret：任何响应、审计记录里都不能出现明文（原来是「单独按钮保存」，
合并后走的是同一条 ``PUT /admin/settings``）。
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.api.v1 import admin as admin_api
from app.db.base import get_db
from app.models import AuditLog, SystemSetting, User

CODE_1 = "authcode-one-9f3a"
CODE_2 = "authcode-two-77bc"


@dataclass
class Harness:
    client: httpx.AsyncClient
    session: AsyncSession
    admin: User

    async def put(self, values: dict) -> httpx.Response:
        return await self.client.put("/admin/settings", json={"values": values})

    async def get(self) -> dict:
        response = await self.client.get("/admin/settings")
        assert response.status_code == 200, response.text
        return response.json()

    async def stored(self) -> str | None:
        return await self.session.scalar(
            select(SystemSetting.value).where(SystemSetting.key == "mail_auth_code")
        )


@pytest.fixture
async def harness(db_session: AsyncSession) -> AsyncIterator[Harness]:
    session = db_session
    admin = User(
        username=f"mail-admin-{uuid.uuid4().hex[:8]}",
        password_hash="x",
        role="superuser",
        is_active=True,
    )
    session.add(admin)
    await session.commit()

    app = FastAPI()
    app.include_router(admin_api.router)

    async def _db() -> AsyncIterator[AsyncSession]:
        yield session

    async def _current() -> User:
        return admin

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_user] = _current

    harness = Harness(
        client=httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test"),
        session=session,
        admin=admin,
    )
    try:
        yield harness
    finally:
        await harness.client.aclose()


async def test_auth_code_survives_saving_other_fields(harness: Harness):
    # 先确保验证策略不是 mandatory，否则「发不出邮件」的前置校验会挡住保存
    assert (await harness.put({"email_verification": "none"})).status_code == 200
    assert (await harness.put({"mail_auth_code": CODE_1})).status_code == 200
    assert (await harness.get())["secret_set"]["mail_auth_code"] is True

    # 只改地址，不带 mail_auth_code（前端「留空就不发这个键」）
    response = await harness.put({"mail_address": "ops@example.com"})
    assert response.status_code == 200, response.text
    body = await harness.get()
    assert body["secret_set"]["mail_auth_code"] is True
    assert body["values"]["mail_address"] == "ops@example.com"
    assert CODE_1 not in await harness.stored()


async def test_auth_code_can_be_overwritten(harness: Harness):
    assert (await harness.put({"email_verification": "none"})).status_code == 200
    assert (await harness.put({"mail_auth_code": CODE_1})).status_code == 200
    first = await harness.stored()

    assert (await harness.put({"mail_auth_code": CODE_2})).status_code == 200
    second = await harness.stored()
    assert second != first
    assert CODE_1 not in second and CODE_2 not in second


async def test_empty_auth_code_clears(harness: Harness):
    assert (await harness.put({"email_verification": "none"})).status_code == 200
    assert (await harness.put({"mail_auth_code": CODE_1})).status_code == 200
    assert (await harness.get())["secret_set"]["mail_auth_code"] is True

    # 空串 = 明确清除（界面暂时没有这个入口，但接口语义要立住）
    assert (await harness.put({"mail_auth_code": ""})).status_code == 200
    assert (await harness.get())["secret_set"]["mail_auth_code"] is False


async def test_no_plaintext_leaks_in_response_or_audit(harness: Harness):
    assert (await harness.put({"email_verification": "none"})).status_code == 200
    response = await harness.put({"mail_auth_code": CODE_1})
    assert response.status_code == 200
    assert CODE_1 not in response.text

    body = await harness.get()
    assert CODE_1 not in json.dumps(body)
    assert body["values"]["mail_auth_code"] == ""

    rows = list(await harness.session.scalars(select(AuditLog)))
    dumped = json.dumps([str(getattr(row, "details", "")) for row in rows])
    assert CODE_1 not in dumped


@pytest.mark.parametrize("locale", ["zh", "en"])
async def test_training_template_preview_override_and_reset(harness: Harness, locale: str):
    url = "/admin/mail-templates/training_finished"
    templates = (await harness.client.get("/admin/mail-templates")).json()["templates"]
    item = next(item for item in templates if item["key"] == "training_finished")
    assert set(item["locales"]) == {"zh", "en"}
    assert {"training_name", "epoch", "epochs", "duration"} <= set(item["variables"])

    async def preview():
        response = await harness.client.post(url + "/preview", json={"locale": locale})
        assert response.status_code == 200
        return response.json()

    initial = await preview()
    assert "288 / 600" in initial["html"] and "YOLO11s" in initial["subject"]
    patch = {"subject": "Done {{training_name}}", "body": "<b>{{username}}</b>", "locale": locale}
    assert (await harness.client.put(url, json=patch)).status_code == 200
    assert await preview() == {"subject": "Done YOLO11s", "html": "<b>zhangsan</b>"}
    assert (await harness.client.delete(url, params={"locale": locale})).status_code == 200
    assert await preview() == initial
