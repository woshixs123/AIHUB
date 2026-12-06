"""运行时配置（管理后台可改，改完即生效）。

CVAT 的同类配置全部是 Django settings 常量 + 环境变量（``ACCOUNT_EMAIL_VERIFICATION``、
``EMAIL_*``、``AUTH_PASSWORD_VALIDATORS``、``LOGO_FILENAME`` 等），只能重启生效。
AIHUB 后端没有 --reload，重启成本高，所以把「管理员会在界面上调」的那部分落进
``system_settings`` 表：

    读取顺序：DB 有值 → 用 DB；否则回退到这里声明的默认值（默认值取自 pydantic
    settings，即仍可用环境变量覆盖）。

敏感项（SMTP 密码）用 Fernet 加密后入库，密钥从 ``settings.jwt_secret`` 派生，
界面只显示「已配置 / 未配置」，不回显明文。
"""

from __future__ import annotations

import base64
import json
import logging
from hashlib import sha256
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.core.config import settings
from app.models import SystemSetting

logger = logging.getLogger(__name__)

_ENC_PREFIX = "enc:"

# 每个配置项：type 决定存取转换，choices 限制枚举，group/label 供后台分组展示。
SCHEMA: dict[str, dict[str, Any]] = {
    # ---- 品牌与站点 ----
    "site_name": {
        "type": "str",
        "group": "branding",
        "label": "站点全称",
        "default": "Artificial Intelligence Hub",
        "max": 128,
    },
    "site_short_name": {
        "type": "str",
        "group": "branding",
        "label": "站点短名",
        "default": "AIHUB",
        "max": 64,
    },
    "site_subtitle": {
        "type": "str",
        "group": "branding",
        "label": "副标题",
        "default": "图片标注 · YOLO 训练 · 自动标注",
        "max": 256,
    },
    "site_description": {
        "type": "str",
        "group": "branding",
        "label": "站点描述",
        "default": (
            "AIHUB 是面向 YOLO 的图片标注与训练一体化平台，标注工作台移植自 CVAT"
            "（MIT License），新增数据集导出、模型训练与自动标注闭环。"
        ),
        "max": 1024,
    },
    # ---- 邮件服务（对应 CVAT 的 EMAIL_* 系列）----
    "smtp_host": {"type": "str", "group": "mail", "label": "SMTP 服务器", "default": "", "max": 255},
    "smtp_port": {"type": "int", "group": "mail", "label": "端口", "default": 587, "min": 1, "max": 65535},
    "smtp_security": {
        "type": "str",
        "group": "mail",
        "label": "加密方式",
        "default": "starttls",
        "choices": ["none", "starttls", "ssl"],
    },
    "smtp_username": {
        "type": "str",
        "group": "mail",
        "label": "登录账号",
        "default": "",
        "max": 255,
    },
    "smtp_password": {
        "type": "secret",
        "group": "mail",
        "label": "登录密码",
        "default": "",
    },
    "smtp_from_email": {
        "type": "str",
        "group": "mail",
        "label": "发件人地址",
        "default": "",
        "max": 255,
    },
    "smtp_from_name": {
        "type": "str",
        "group": "mail",
        "label": "发件人名称",
        "default": "AIHUB",
        "max": 128,
    },
    "email_verification": {
        "type": "str",
        "group": "mail",
        "label": "邮箱验证策略",
        # 对应 CVAT settings/base.py: ACCOUNT_EMAIL_VERIFICATION = "none"
        "default": "none",
        "choices": ["none", "optional", "mandatory"],
    },
    # ---- 账号策略 ----
    "allow_registration": {
        "type": "bool",
        "group": "account",
        "label": "允许自助注册",
        "default": settings.allow_registration,
    },
    "password_min_length": {
        "type": "int",
        "group": "account",
        "label": "密码最小长度",
        # 对应 CVAT cvat/apps/iam/password_validation.py: DEFAULT_MIN_PASSWORD_LENGTH = 8
        "default": 8,
        "min": 4,
        "max": 64,
    },
}


def _fernet() -> Fernet:
    """密钥从 jwt_secret 派生：换 secret 会导致已存密码失效（需重填）。"""
    digest = sha256(settings.jwt_secret.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def _encrypt(value: str) -> str:
    return _ENC_PREFIX + _fernet().encrypt(value.encode()).decode()


def _decrypt(stored: str) -> str:
    if not stored.startswith(_ENC_PREFIX):
        return stored
    try:
        return _fernet().decrypt(stored[len(_ENC_PREFIX) :].encode()).decode()
    except (InvalidToken, ValueError):
        logger.warning("配置项解密失败（jwt_secret 可能已更换），按未配置处理")
        return ""


def _encode(key: str, value: Any) -> str:
    kind = SCHEMA[key]["type"]
    if kind == "secret":
        return _encrypt(str(value))
    return json.dumps(value, ensure_ascii=False)


def _decode(key: str, raw: str) -> Any:
    if SCHEMA[key]["type"] == "secret":
        return _decrypt(raw)
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return SCHEMA[key]["default"]


def _coerce(key: str, value: Any) -> Any:
    """按 schema 校验并归一化，非法值抛 ValueError（由 API 层转 400）。"""
    spec = SCHEMA[key]
    kind = spec["type"]
    if kind == "bool":
        if isinstance(value, bool):
            return value
        if isinstance(value, str) and value.lower() in ("true", "false", "1", "0"):
            return value.lower() in ("true", "1")
        raise ValueError(f"{spec['label']} 必须是布尔值")
    if kind == "int":
        try:
            number = int(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{spec['label']} 必须是整数") from exc
        if not spec["min"] <= number <= spec["max"]:
            raise ValueError(f"{spec['label']} 需要在 {spec['min']}~{spec['max']} 之间")
        return number
    text = "" if value is None else str(value).strip()
    if "choices" in spec and text not in spec["choices"]:
        raise ValueError(f"{spec['label']} 只能取 {', '.join(spec['choices'])}")
    if len(text) > spec.get("max", 4096):
        raise ValueError(f"{spec['label']} 超过 {spec['max']} 个字符")
    return text


async def load(db) -> dict[str, Any]:
    """读取全部配置（DB 覆盖默认值）。未入库的键回落默认值。"""
    values = {key: spec["default"] for key, spec in SCHEMA.items()}
    rows = (await db.scalars(select(SystemSetting))).all()
    for row in rows:
        if row.key in SCHEMA:
            values[row.key] = _decode(row.key, row.value)
    return values


async def get(db, key: str) -> Any:
    """读取单个配置。"""
    if key not in SCHEMA:
        raise KeyError(key)
    row = await db.scalar(select(SystemSetting).where(SystemSetting.key == key))
    return SCHEMA[key]["default"] if row is None else _decode(key, row.value)


async def update(db, changes: dict[str, Any], actor_id: int | None) -> list[str]:
    """批量写入；返回实际变更的键。``None`` 表示「保持不变」（用于 secret 留空）。

    secret 语义：``None`` 不变、``""`` 清除、其它值覆盖。
    """
    touched: list[str] = []
    for key, value in changes.items():
        if key not in SCHEMA:
            raise ValueError(f"未知配置项：{key}")
        if value is None:
            continue
        normalized = _coerce(key, value)
        stmt = (
            pg_insert(SystemSetting)
            .values(key=key, value=_encode(key, normalized), updated_by_id=actor_id)
            .on_conflict_do_update(
                index_elements=[SystemSetting.key],
                set_={
                    "value": _encode(key, normalized),
                    "updated_by_id": actor_id,
                    "updated_at": func.now(),
                },
            )
        )
        await db.execute(stmt)
        touched.append(key)
    return touched


def public_schema() -> list[dict[str, Any]]:
    """给前端渲染用的配置元信息（不含默认值中的敏感内容）。"""
    return [
        {
            "key": key,
            "group": spec["group"],
            "label": spec["label"],
            "type": spec["type"],
            "choices": spec.get("choices"),
            "min": spec.get("min"),
            "max": spec.get("max"),
        }
        for key, spec in SCHEMA.items()
    ]
