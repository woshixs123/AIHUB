"""登出接口（``POST /api/auth/logout``）的契约测试。

为什么单独测这一件事：登出失败的典型症状不是报错，而是**静默无效** ——
``delete_cookie`` 的属性与 ``set_cookie`` 对不上时浏览器不会删旧 cookie，
表现成"点退出、刷新一下又回到首页"。所以这里断言三件事：

1. 响应里真的带清除 cookie 的 Set-Cookie（Max-Age=0 + 过去时间）；
2. 清除用的属性与下发时逐项一致（path / httponly / samesite / secure）；
3. 幂等：没带 cookie、没带 Authorization 也返回 204。

不连数据库：``logout`` handler 不依赖 DbSession，把 auth router 挂到空 app 上即可。
"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.responses import Response as StarletteResponse

from app.api.v1.auth import COOKIE_NAME, _cookie_attrs, _issue_token, router
from app.models import User

# 与 cookie 值无关、只描述"作用域"的属性；Max-Age / Expires 单独断言
SCOPE_ATTRS = ("path", "httponly", "samesite", "secure")


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def _parse_set_cookie(header: str | None) -> dict[str, str]:
    """把 ``aihub_token=...; Path=/; SameSite=lax; HttpOnly`` 拆成属性字典。

    只保留作用域属性（SCOPE_ATTRS），键统一小写；无值属性（HttpOnly）记为 ``"true"``。
    """
    if not header:
        return {}
    parts = [item.strip() for item in header.split(";") if item.strip()]
    attrs: dict[str, str] = {}
    for part in parts[1:]:  # parts[0] 是 "name=value"
        key, _, value = part.partition("=")
        attrs[key.strip().lower()] = value.strip().lower() or "true"
    return {key: attrs[key] for key in SCOPE_ATTRS if key in attrs}


def test_logout_clears_cookie():
    client = _client()
    client.cookies.set(COOKIE_NAME, "dummy-token")
    response = client.post("/auth/logout")

    assert response.status_code == 204
    header = response.headers.get("set-cookie")
    assert header is not None, "登出必须回 Set-Cookie，否则浏览器不会删掉 aihub_token"
    assert header.startswith(f"{COOKIE_NAME}=")
    # starlette 的 delete_cookie = set_cookie(max_age=0, expires=0)，
    # 真正让浏览器删除的是 Max-Age=0（expires=0 只表示"立即过期"，不是 1970）
    assert "max-age=0" in header.lower()


def test_logout_is_idempotent_without_cookie():
    """未登录 / cookie 已过期也要 204：前端把 204 当"登出成功"。"""
    response = _client().post("/auth/logout")
    assert response.status_code == 204
    assert response.headers["set-cookie"].startswith(f"{COOKIE_NAME}=")


def test_logout_attributes_match_login_cookie():
    """清除时的属性必须与下发时完全一致，否则浏览器匹配不到旧 cookie。"""
    issued = StarletteResponse()
    _issue_token(issued, User(id=1, username="t", password_hash="x", role="user"))
    issued_attrs = _parse_set_cookie(issued.headers.get("set-cookie"))

    cleared_attrs = _parse_set_cookie(_client().post("/auth/logout").headers.get("set-cookie"))

    assert issued_attrs == cleared_attrs, f"下发={issued_attrs} 清除={cleared_attrs}"


def test_cookie_attrs_reads_settings():
    """secure 不在两处写死，统一来自 settings.cookie_secure。"""
    from app.core.config import settings

    attrs = _cookie_attrs()
    assert attrs["secure"] is settings.cookie_secure
    assert attrs["path"] == "/"
    assert attrs["httponly"] is True
    assert attrs["samesite"] == "lax"
