"""安全工具：bcrypt 密码哈希 + PyJWT 令牌。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import bcrypt
import jwt

from app.core.config import settings


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))
    except ValueError:
        return False


def create_access_token(user_id: int, role: str) -> str:
    expire = datetime.now(UTC) + timedelta(minutes=settings.jwt_expires_minutes)
    payload: dict[str, Any] = {"sub": str(user_id), "role": role, "exp": expire, "jti": uuid4().hex}
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_token(token: str) -> dict[str, Any]:
    return jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])


def create_scoped_token(
    user_id: int,
    scope: str,
    expires_minutes: int,
    extra: dict[str, Any] | None = None,
) -> str:
    """一次性用途的短寿命令牌（邮箱验证 / 密码重置）。

    与登录令牌共用签名密钥，但带 ``scope`` 声明，解码方必须显式校验 scope，
    这样验证链接不会被当成登录凭据使用。

    ``extra`` 用于附加用途相关的声明（例：密码重置把密码哈希指纹塞进 ``pfp``，
    改密后旧链接自动失效，等价 Django ``default_token_generator`` 把 password 计入 token）。
    """
    expire = datetime.now(UTC) + timedelta(minutes=expires_minutes)
    payload: dict[str, Any] = {"sub": str(user_id), "scope": scope, "exp": expire}
    if extra:
        payload.update(extra)
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_scoped_token(token: str, scope: str) -> int:
    """校验 scope 后返回 user_id；scope 不符或过期抛异常。"""
    payload = decode_token(token)
    if payload.get("scope") != scope:
        raise ValueError("unexpected token scope")
    return int(payload["sub"])
