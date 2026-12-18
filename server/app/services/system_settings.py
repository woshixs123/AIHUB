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
from app.core.constants import TRAINING_LAST_PARAMS_KEY
from app.core.i18n import LocalizedError, label_of
from app.models import SystemSetting
from app.services import mail_template

logger = logging.getLogger(__name__)

_ENC_PREFIX = "enc:"

# 每个配置项：type 决定存取转换，choices 限制枚举，group/label 供后台分组展示。
SCHEMA: dict[str, dict[str, Any]] = {
    # ---- 品牌与站点 ----
    "site_name": {
        "type": "str",
        "group": "branding",
        "label": {"zh": "站点全称", "en": "Site name"},
        "default": "Artificial Intelligence Hub",
        "max": 128,
    },
    "site_short_name": {
        "type": "str",
        "group": "branding",
        "label": {"zh": "站点短名", "en": "Short name"},
        "default": "AIHUB",
        "max": 64,
    },
    # site_subtitle / site_description 已移除：它们是给人读的散文，单值配置在
    # 英文界面下只会显示中文。改为前端 i18n 固定文案（登录页与「关于」弹窗），
    # /api/server/about 的两个字段由 core.i18n 按 X-Locale 返回（见 api/v1/server.py）。
    # 库里遗留的旧行不会被读（load 只认 SCHEMA 内的键），也不影响启动。
    # ---- 邮件服务（对应 CVAT 的 EMAIL_* 系列）----
    #
    # 设计取舍：CVAT 的 SMTP 要填 host/port/security/username/password 五项，
    # 对「用 QQ/163 邮箱发通知」这种最常见的场景太重。AIHUB 改成**只填邮箱地址 + 授权码**：
    # 服务器、端口、加密方式按邮箱域名自动推断（见 services/mailer.py 的 SMTP_PRESETS），
    # 只有自建邮件服务器才需要展开「高级」手动覆盖。
    "mail_address": {
        "type": "str",
        "group": "mail",
        "label": {"zh": "系统邮箱地址", "en": "System email address"},
        "default": "",
        "max": 255,
    },
    "mail_auth_code": {
        "type": "secret",
        "group": "mail",
        "label": {"zh": "邮箱授权码", "en": "Mailbox auth code"},
        "default": "",
    },
    "mail_from_name": {
        "type": "str",
        "group": "mail",
        "label": {"zh": "发件人名称", "en": "Sender name"},
        "default": "AIHUB",
        "max": 128,
    },
    # 高级覆盖：留空 / 0 / "" 表示按域名自动推断
    "mail_host": {
        "type": "str",
        "group": "mail_advanced",
        "label": {"zh": "SMTP 服务器（留空自动）", "en": "SMTP server (empty = automatic)"},
        "default": "",
        "max": 255,
    },
    "mail_port": {
        "type": "int",
        "group": "mail_advanced",
        "label": {"zh": "端口（0 自动）", "en": "Port (0 = automatic)"},
        "default": 0,
        "min": 0,
        "max": 65535,
    },
    "mail_security": {
        "type": "str",
        "group": "mail_advanced",
        "label": {"zh": "加密方式（自动）", "en": "Encryption (automatic)"},
        "default": "",
        "choices": ["", "none", "starttls", "ssl"],
    },
    "email_verification": {
        "type": "str",
        "group": "mail",
        "label": {"zh": "邮箱验证策略", "en": "Email verification policy"},
        # 对应 CVAT settings/base.py: ACCOUNT_EMAIL_VERIFICATION = "none"
        "default": "none",
        "choices": ["none", "optional", "mandatory"],
    },
    # ---- 旧版 SMTP 配置（仅用于读取迁移，后台不展示）----
    "smtp_host": {
        "type": "str", "group": "mail_legacy", "label": {"zh": "SMTP 服务器", "en": "SMTP server"}, "default": "", "max": 255, "hidden": True,
    },
    "smtp_port": {
        "type": "int", "group": "mail_legacy", "label": {"zh": "端口", "en": "Port"}, "default": 587, "min": 1, "max": 65535, "hidden": True,
    },
    "smtp_security": {
        "type": "str",
        "group": "mail_legacy",
        "label": {"zh": "加密方式", "en": "Encryption"},
        "default": "starttls",
        "choices": ["none", "starttls", "ssl"],
        "hidden": True,
    },
    "smtp_username": {
        "type": "str", "group": "mail_legacy", "label": {"zh": "登录账号", "en": "Username"}, "default": "", "max": 255, "hidden": True,
    },
    "smtp_password": {
        "type": "secret", "group": "mail_legacy", "label": {"zh": "登录密码", "en": "Password"}, "default": "", "hidden": True,
    },
    "smtp_from_email": {
        "type": "str", "group": "mail_legacy", "label": {"zh": "发件人地址", "en": "From address"}, "default": "", "max": 255, "hidden": True,
    },
    "smtp_from_name": {
        "type": "str", "group": "mail_legacy", "label": {"zh": "发件人名称", "en": "Sender name"}, "default": "AIHUB", "max": 128, "hidden": True,
    },
    # ---- 账号策略 ----
    "allow_registration": {
        "type": "bool",
        "group": "account",
        "label": {"zh": "允许自助注册", "en": "Allow self-registration"},
        "default": settings.allow_registration,
    },
    "password_min_length": {
        "type": "int",
        "group": "account",
        "label": {"zh": "密码最小长度", "en": "Minimum password length"},
        # 对应 CVAT cvat/apps/iam/password_validation.py: DEFAULT_MIN_PASSWORD_LENGTH = 8
        "default": 8,
        "min": 4,
        "max": 64,
    },
    # ---- 训练 ----
    # 「上次成功创建训练时提交的参数」，只由 `POST /api/trainings` 在同一事务里写。
    # 放这里而不是新建表：它就是一个全局单值，和站点配置同生命周期；
    # `hidden` 让它不进后台配置表单，也不出现在 public_schema 里。
    TRAINING_LAST_PARAMS_KEY: {
        "type": "json",
        "group": "training",
        "label": {"zh": "上次训练参数", "en": "Last training parameters"},
        "default": {},
        "hidden": True,
    },
}

# 邮件模板（主题 + 正文）也走同一张配置表，好处是「保存即生效、和 SMTP 一起回滚」，
# 但它们由 /admin/mail-templates 单独维护，不出现在配置页的通用表单里。
# i18n 改造后每个模板有 zh / en 两份（docs/i18n-plan.md §4.9），键名带语言档。
for _name, _spec in mail_template.TEMPLATES.items():
    for _locale in mail_template.LOCALES:
        _subject_key, _body_key = mail_template.settings_keys(_name, _locale)
        _label = _spec["label"][_locale]
        SCHEMA[_subject_key] = {
            "type": "str",
            "group": "mail_template",
            "label": {
                "zh": f"{_spec['label']['zh']} · 主题（{_locale}）",
                "en": f"{_spec['label']['en']} · subject ({_locale})",
            },
            "default": _spec["subject"][_locale],
            "max": 512,
            "hidden": True,
        }
        SCHEMA[_body_key] = {
            "type": "str",
            "group": "mail_template",
            "label": {
                "zh": f"{_spec['label']['zh']} · 正文（{_locale}）",
                "en": f"{_spec['label']['en']} · body ({_locale})",
            },
            "default": _spec["body"][_locale],
            "max": 20000,
            "hidden": True,
        }
    # 单语时代的旧键：只读兼容。默认值给空串，避免它们被当成有效内容；
    # 真实取值由 mail_template.resolve 在中文档缺省时兜底使用。
    _legacy_subject, _legacy_body = mail_template.legacy_settings_keys(_name)
    SCHEMA[_legacy_subject] = {
        "type": "str",
        "group": "mail_template",
        "label": {
            "zh": f"{_spec['label']['zh']} · 主题（旧键，仅读取）",
            "en": f"{_spec['label']['en']} · subject (legacy key, read only)",
        },
        "default": "",
        "max": 512,
        "hidden": True,
    }
    SCHEMA[_legacy_body] = {
        "type": "str",
        "group": "mail_template",
        "label": {
            "zh": f"{_spec['label']['zh']} · 正文（旧键，仅读取）",
            "en": f"{_spec['label']['en']} · body (legacy key, read only)",
        },
        "default": "",
        "max": 20000,
        "hidden": True,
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
        value = json.loads(raw)
    except json.JSONDecodeError:
        return SCHEMA[key]["default"]
    # json 型只接受对象：手工改成数组/字符串的行按「没存过」处理，
    # 否则调用方拿到 list 再 .get() 会炸
    if SCHEMA[key]["type"] == "json" and not isinstance(value, dict):
        return SCHEMA[key]["default"]
    return value


def _coerce(key: str, value: Any) -> Any:
    """按 schema 校验并归一化，非法值抛 ValueError（由 API 层转 400）。"""
    spec = SCHEMA[key]
    kind = spec["type"]
    label = label_of(spec["label"])
    if kind == "bool":
        if isinstance(value, bool):
            return value
        if isinstance(value, str) and value.lower() in ("true", "false", "1", "0"):
            return value.lower() in ("true", "1")
        raise LocalizedError("settings.must_be_bool", label=label)
    if kind == "int":
        try:
            number = int(value)
        except (TypeError, ValueError) as exc:
            raise LocalizedError("settings.must_be_int", label=label) from exc
        if not spec["min"] <= number <= spec["max"]:
            raise LocalizedError("settings.out_of_range", label=label, min=spec["min"], max=spec["max"])
        return number
    if kind == "json":
        # json 型只收对象。往返一次 json.dumps 同时挡住「不是 JSON 的类型」
        # （set / bytes / 自定义对象都会被 TypeError 拒掉）。
        if not isinstance(value, dict):
            raise LocalizedError("settings.must_be_object", label=label)
        try:
            return json.loads(json.dumps(value, ensure_ascii=False))
        except (TypeError, ValueError) as exc:
            raise LocalizedError("settings.must_be_object", label=label) from exc
    text = "" if value is None else str(value).strip()
    if "choices" in spec and text not in spec["choices"]:
        raise LocalizedError("settings.not_in_choices", label=label, choices=", ".join(spec["choices"]))
    if len(text) > spec.get("max", 4096):
        raise LocalizedError("settings.too_long", label=label, max=spec["max"])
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


def training_defaults_insert(submitted, params, actor_id):
    """Write the default snapshot only when the enqueue CTE inserted a row."""
    from sqlalchemy import literal

    key = TRAINING_LAST_PARAMS_KEY
    value = _encode(key, _coerce(key, params))
    stmt = pg_insert(SystemSetting).from_select(
        ["key", "value", "updated_by_id"],
        select(literal(key), literal(value), literal(actor_id)).select_from(submitted),
    )
    return stmt.on_conflict_do_update(
        index_elements=[SystemSetting.key],
        set_={"value": stmt.excluded.value, "updated_by_id": stmt.excluded.updated_by_id,
              "updated_at": func.clock_timestamp()},
        where=(
            SystemSetting.value.is_distinct_from(stmt.excluded.value)
            | SystemSetting.updated_by_id.is_distinct_from(stmt.excluded.updated_by_id)
        ),
    )


async def update(db, changes: dict[str, Any], actor_id: int | None) -> list[str]:
    """批量写入；返回实际变更的键。``None`` 表示「保持不变」（用于 secret 留空）。

    secret 语义：``None`` 不变、``""`` 清除、其它值覆盖。
    """
    touched: list[str] = []
    for key, value in changes.items():
        if key not in SCHEMA:
            raise LocalizedError("settings.unknown_key", name=key)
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


def public_schema(locale: str | None = None) -> list[dict[str, Any]]:
    """给前端渲染用的配置元信息（不含默认值中的敏感内容）。

    ``hidden`` 的项（旧版 SMTP 配置、邮件模板正文）不返回：
    前者只用于兼容读取，后者由 ``/admin/mail-templates`` 单独维护。
    """
    return [
        {
            "key": key,
            "group": spec["group"],
            "label": label_of(spec["label"], locale),
            "type": spec["type"],
            "choices": spec.get("choices"),
            "min": spec.get("min"),
            "max": spec.get("max"),
        }
        for key, spec in SCHEMA.items()
        if not spec.get("hidden")
    ]
