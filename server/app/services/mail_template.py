"""邮件模板（管理后台可编辑，中文 / 英文双语）。

CVAT 用 Django 的模板引擎（``templates/email/*.html``）渲染邮件，模板是磁盘文件，
改一次就得改代码。AIHUB 的目标是「管理员在后台就能改」，所以：

    * 模板正文存 ``system_settings``（键：``mail_tpl_<name>_<locale>_subject`` / ``_body``，
      ``<locale>`` ∈ ``zh`` / ``en``，见 docs/i18n-plan.md §4.9）；
    * 本模块声明每个模板的身份信息（名称、说明、可用变量）与两种语言的出厂默认值；
    * 渲染用最朴素的 ``{{var}}`` 占位替换 —— 不做任何逻辑/循环，
      因为邮件模板只需要插值，引入模板引擎反而是新的攻击面。

单语时代（i18n 改造前）的旧键 ``mail_tpl_<name>_subject`` / ``_body`` 仍会被读取，
作为中文档的兜底（见 :func:`resolve`）—— 已经改过模板的老站点升级后内容不会丢。

模板键与 CVAT 的对应关系：
    verify   ← email_confirmation（注册后验证邮箱）
    reset    ← password_reset（忘记密码）
    account  ← 管理员建号通知（CVAT 由 Django admin 发，本项目自己发）
    test     ← 后台「发送测试邮件」
    training_finished ← 训练成功后通知被指派人

英文文案的来源（AGENTS.md 规则）：上游有对应原文的逐字照抄，文件里用注释标明出处；
上游没有的（按钮、正文小标题、账号通知、测试邮件）按同一风格自撰。
"""

from __future__ import annotations

import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

_PLACEHOLDER = re.compile(r"{{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*}}")

# 支持的语言档，与前端 ui/src/i18n/index.ts 的 SUPPORTED_LANGUAGES 一致
LOCALES = ("zh", "en")
DEFAULT_LOCALE = "zh"

_COMMON_VARS = ["site_name", "site_short_name", "username", "email", "year"]

TEMPLATES: dict[str, dict[str, Any]] = {
    "verify": {
        "label": {"zh": "邮箱验证", "en": "Email verification"},
        "description": {
            "zh": "用户注册后收到的验证邮件。开启「强制邮箱验证」时，点开其中的链接才能登录。",
            "en": "Verification email sent after signup. With mandatory email verification, "
                  "the link must be opened before signing in.",
        },
        "variables": [*_COMMON_VARS, "link", "expire_hours"],
        "subject": {
            "zh": "请验证你的 {{site_name}} 邮箱",
            # 上游 cvat/apps/iam/templates/account/email/email_confirmation_subject.txt
            "en": "Confirm your email address",
        },
        "body": {
            "zh": (
                "<div style=\"font-family:-apple-system,'Segoe UI',Roboto,Arial,sans-serif;"
                "max-width:560px;margin:0 auto;padding:24px;color:#111\">\n"
                "  <h2 style=\"margin:0 0 16px;font-size:20px\">验证你的邮箱</h2>\n"
                "  <p style=\"margin:0 0 12px\">{{username}}，你好：</p>\n"
                "  <p style=\"margin:0 0 20px\">请点击下面的按钮完成 {{site_name}} 的邮箱验证，"
                "链接 {{expire_hours}} 小时内有效。</p>\n"
                "  <p style=\"margin:0 0 20px\">\n"
                "    <a href=\"{{link}}\" style=\"display:inline-block;background:#0f766e;color:#fff;"
                "padding:10px 20px;border-radius:8px;text-decoration:none\">验证邮箱</a>\n"
                "  </p>\n"
                "  <p style=\"margin:0 0 8px;color:#666;font-size:13px\">"
                "如果按钮无法点击，请复制以下链接到浏览器打开：</p>\n"
                "  <p style=\"margin:0 0 20px;word-break:break-all;font-size:13px\">"
                "<a href=\"{{link}}\">{{link}}</a></p>\n"
                "  <p style=\"margin:0;color:#999;font-size:12px\">若不是你本人的操作，忽略这封邮件即可。</p>\n"
                "</div>"
            ),
            # 小标题/按钮/正文句子取自上游 email_confirmation_message.html：
            #   "Confirm Your Email Address" / "Thank you for signing up for ..." /
            #   "To complete registration and start annotating, ..." / "Confirm" /
            #   "If you didn't request this, please ignore this email."
            "en": (
                "<div style=\"font-family:-apple-system,'Segoe UI',Roboto,Arial,sans-serif;"
                "max-width:560px;margin:0 auto;padding:24px;color:#111\">\n"
                "  <h2 style=\"margin:0 0 16px;font-size:20px\">Confirm Your Email Address</h2>\n"
                "  <p style=\"margin:0 0 12px\">Hello {{username}},</p>\n"
                "  <p style=\"margin:0 0 12px\">Thank you for signing up for {{site_name}}!</p>\n"
                "  <p style=\"margin:0 0 20px\">To complete registration and start annotating, "
                "simply tap the button below and confirm your email address. "
                "This link expires in {{expire_hours}} hours.</p>\n"
                "  <p style=\"margin:0 0 20px\">\n"
                "    <a href=\"{{link}}\" style=\"display:inline-block;background:#0f766e;color:#fff;"
                "padding:10px 20px;border-radius:8px;text-decoration:none\">Confirm</a>\n"
                "  </p>\n"
                "  <p style=\"margin:0 0 8px;color:#666;font-size:13px\">"
                "If the button doesn't work, copy the following link into your browser:</p>\n"
                "  <p style=\"margin:0 0 20px;word-break:break-all;font-size:13px\">"
                "<a href=\"{{link}}\">{{link}}</a></p>\n"
                "  <p style=\"margin:0;color:#999;font-size:12px\">"
                "If you didn't request this, please ignore this email.</p>\n"
                "</div>"
            ),
        },
    },
    "reset": {
        "label": {"zh": "密码重置", "en": "Password reset"},
        "description": {
            "zh": "用户申请重置密码时收到的邮件，链接里带一次性令牌。",
            "en": "Email sent when a user requests a password reset; the link carries a one-time token.",
        },
        "variables": [*_COMMON_VARS, "link", "expire_hours"],
        "subject": {
            "zh": "重置你的 {{site_name}} 密码",
            # 上游 cvat/apps/iam/templates/authentication/password_reset_key_subject.txt
            "en": "Password Reset E-mail",
        },
        "body": {
            "zh": (
                "<div style=\"font-family:-apple-system,'Segoe UI',Roboto,Arial,sans-serif;"
                "max-width:560px;margin:0 auto;padding:24px;color:#111\">\n"
                "  <h2 style=\"margin:0 0 16px;font-size:20px\">重置密码</h2>\n"
                "  <p style=\"margin:0 0 12px\">{{username}}，你好：</p>\n"
                "  <p style=\"margin:0 0 20px\">我们收到了重置 {{site_name}} 密码的请求，"
                "请点击下面的按钮设置新密码（{{expire_hours}} 小时内有效）。</p>\n"
                "  <p style=\"margin:0 0 20px\">\n"
                "    <a href=\"{{link}}\" style=\"display:inline-block;background:#0f766e;color:#fff;"
                "padding:10px 20px;border-radius:8px;text-decoration:none\">设置新密码</a>\n"
                "  </p>\n"
                "  <p style=\"margin:0 0 20px;word-break:break-all;font-size:13px\">"
                "<a href=\"{{link}}\">{{link}}</a></p>\n"
                "  <p style=\"margin:0;color:#999;font-size:12px\">若你没有申请重置密码，请忽略这封邮件，"
                "你的密码不会发生变化。</p>\n"
                "</div>"
            ),
            # 正文句子取自上游 password_reset_key_message.html：
            #   "You're receiving this email because you requested a password reset for your user
            #    account at {{ site_name }}." / "Please go to the following page and choose a new
            #    password:" / "Your username, in case you've forgotten:" / "The {{ site_name }} team"
            "en": (
                "<div style=\"font-family:-apple-system,'Segoe UI',Roboto,Arial,sans-serif;"
                "max-width:560px;margin:0 auto;padding:24px;color:#111\">\n"
                "  <h2 style=\"margin:0 0 16px;font-size:20px\">Reset Your Password</h2>\n"
                "  <p style=\"margin:0 0 12px\">Hello {{username}},</p>\n"
                "  <p style=\"margin:0 0 20px\">You're receiving this email because you requested "
                "a password reset for your user account at {{site_name}}. "
                "This link expires in {{expire_hours}} hours.</p>\n"
                "  <p style=\"margin:0 0 20px\">\n"
                "    <a href=\"{{link}}\" style=\"display:inline-block;background:#0f766e;color:#fff;"
                "padding:10px 20px;border-radius:8px;text-decoration:none\">Choose a new password</a>\n"
                "  </p>\n"
                "  <p style=\"margin:0 0 20px;word-break:break-all;font-size:13px\">"
                "<a href=\"{{link}}\">{{link}}</a></p>\n"
                "  <p style=\"margin:0;color:#999;font-size:12px\">If you didn't request a password "
                "reset, please ignore this email and your password will stay the same.</p>\n"
                "</div>"
            ),
        },
    },
    "account": {
        "label": {"zh": "账号创建通知", "en": "Account created notification"},
        "description": {
            "zh": "管理员在后台新建账号并勾选「通知用户」时发送，正文里会带上初始密码。",
            "en": "Sent when an administrator creates an account and notifies the user; "
                  "the body contains the initial password.",
        },
        "variables": [*_COMMON_VARS, "password", "link"],
        "subject": {
            "zh": "你的 {{site_name}} 账号已创建",
            # 上游无对应（CVAT 由 Django admin 建号，不发通知邮件）
            "en": "Your {{site_name}} account has been created",
        },
        "body": {
            "zh": (
                "<div style=\"font-family:-apple-system,'Segoe UI',Roboto,Arial,sans-serif;"
                "max-width:560px;margin:0 auto;padding:24px;color:#111\">\n"
                "  <h2 style=\"margin:0 0 16px;font-size:20px\">账号已创建</h2>\n"
                "  <p style=\"margin:0 0 12px\">{{username}}，你好：</p>\n"
                "  <p style=\"margin:0 0 16px\">管理员为你开通了 {{site_name}} 账号，登录信息如下：</p>\n"
                "  <table style=\"margin:0 0 20px;border-collapse:collapse;font-size:14px\">\n"
                "    <tr><td style=\"padding:6px 16px 6px 0;color:#666\">用户名</td>"
                "<td style=\"padding:6px 0\"><b>{{username}}</b></td></tr>\n"
                "    <tr><td style=\"padding:6px 16px 6px 0;color:#666\">初始密码</td>"
                "<td style=\"padding:6px 0\"><b>{{password}}</b></td></tr>\n"
                "  </table>\n"
                "  <p style=\"margin:0 0 20px\">\n"
                "    <a href=\"{{link}}\" style=\"display:inline-block;background:#0f766e;color:#fff;"
                "padding:10px 20px;border-radius:8px;text-decoration:none\">登录 {{site_name}}</a>\n"
                "  </p>\n"
                "  <p style=\"margin:0;color:#999;font-size:12px\">首次登录后请尽快修改密码。</p>\n"
                "</div>"
            ),
            # 上游无对应（同上）
            "en": (
                "<div style=\"font-family:-apple-system,'Segoe UI',Roboto,Arial,sans-serif;"
                "max-width:560px;margin:0 auto;padding:24px;color:#111\">\n"
                "  <h2 style=\"margin:0 0 16px;font-size:20px\">Your account has been created</h2>\n"
                "  <p style=\"margin:0 0 12px\">Hello {{username}},</p>\n"
                "  <p style=\"margin:0 0 16px\">An administrator created an account for you on "
                "{{site_name}}. Your sign-in details are below:</p>\n"
                "  <table style=\"margin:0 0 20px;border-collapse:collapse;font-size:14px\">\n"
                "    <tr><td style=\"padding:6px 16px 6px 0;color:#666\">Username</td>"
                "<td style=\"padding:6px 0\"><b>{{username}}</b></td></tr>\n"
                "    <tr><td style=\"padding:6px 16px 6px 0;color:#666\">Initial password</td>"
                "<td style=\"padding:6px 0\"><b>{{password}}</b></td></tr>\n"
                "  </table>\n"
                "  <p style=\"margin:0 0 20px\">\n"
                "    <a href=\"{{link}}\" style=\"display:inline-block;background:#0f766e;color:#fff;"
                "padding:10px 20px;border-radius:8px;text-decoration:none\">Sign in to {{site_name}}</a>\n"
                "  </p>\n"
                "  <p style=\"margin:0;color:#999;font-size:12px\">"
                "Please change your password after the first sign-in.</p>\n"
                "</div>"
            ),
        },
    },
    "test": {
        "label": {"zh": "测试邮件", "en": "Test email"},
        "description": {
            "zh": "后台「发送测试邮件」按钮使用的内容，用来确认邮箱配置可用。",
            "en": "Content used by the \"Send test email\" button to confirm the mailbox configuration works.",
        },
        "variables": [*_COMMON_VARS, "sent_at"],
        "subject": {
            "zh": "{{site_name}} 测试邮件",
            # 上游无对应（测试发信是后台自建功能）
            "en": "{{site_name}} test email",
        },
        "body": {
            "zh": (
                "<div style=\"font-family:-apple-system,'Segoe UI',Roboto,Arial,sans-serif;"
                "max-width:560px;margin:0 auto;padding:24px;color:#111\">\n"
                "  <h2 style=\"margin:0 0 16px;font-size:20px\">测试邮件</h2>\n"
                "  <p style=\"margin:0 0 12px\">这是一封来自 <b>{{site_name}}</b> 的测试邮件。</p>\n"
                "  <p style=\"margin:0 0 20px\">能收到它，说明系统邮箱配置正确，"
                "验证邮件与密码重置邮件都可以正常发出。</p>\n"
                "  <p style=\"margin:0;color:#999;font-size:12px\">发送时间：{{sent_at}}</p>\n"
                "</div>"
            ),
            # 上游无对应（同上）
            "en": (
                "<div style=\"font-family:-apple-system,'Segoe UI',Roboto,Arial,sans-serif;"
                "max-width:560px;margin:0 auto;padding:24px;color:#111\">\n"
                "  <h2 style=\"margin:0 0 16px;font-size:20px\">Test email</h2>\n"
                "  <p style=\"margin:0 0 12px\">This is a test email from <b>{{site_name}}</b>.</p>\n"
                "  <p style=\"margin:0 0 20px\">If you received it, the system mailbox is configured "
                "correctly and verification and password reset emails will be delivered.</p>\n"
                "  <p style=\"margin:0;color:#999;font-size:12px\">Sent at: {{sent_at}}</p>\n"
                "</div>"
            ),
        },
    },
    "training_finished": {
        "label": {"zh": "训练完成通知", "en": "Training completed"},
        "description": {
            "zh": "训练成功后发送给被指派人，包括提前停止的成功训练。",
            "en": "Sent to the assignee on successful completion, including early stopping.",
        },
        "variables": [*_COMMON_VARS, "training_name", "epoch", "epochs", "duration"],
        "subject": {
            "zh": "【{{site_short_name}}】{{training_name}} 已完成",
            "en": "[{{site_short_name}}] {{training_name}} completed",
        },
        "body": {
            "zh": (
                '<div style="font-family:sans-serif;line-height:1.7">'
                "<p>您好，{{username}}：</p>"
                "<p>您负责的训练任务「{{training_name}}」已完成。</p>"
                "<p>实际训练轮数：{{epoch}} / {{epochs}}<br>训练耗时：{{duration}}</p></div>"
            ),
            "en": (
                '<div style="font-family:sans-serif;line-height:1.7">'
                "<p>Hello {{username}},</p>"
                "<p>Your assigned training “{{training_name}}” has completed.</p>"
                "<p>Epochs: {{epoch}} / {{epochs}}<br>Duration: {{duration}}</p></div>"
            ),
        },
    },
}


def settings_keys(name: str, locale: str = DEFAULT_LOCALE) -> tuple[str, str]:
    """模板某个语言档在 system_settings 里的两个键。"""
    return f"mail_tpl_{name}_{locale}_subject", f"mail_tpl_{name}_{locale}_body"


def legacy_settings_keys(name: str) -> tuple[str, str]:
    """单语时代的旧键（i18n 改造前只有一份中文）。

    只读兼容：新写入一律走 :func:`settings_keys`，旧行留着不影响新键优先级。
    """
    return f"mail_tpl_{name}_subject", f"mail_tpl_{name}_body"


def default(name: str, field: str, locale: str) -> str:
    """出厂默认值（``field`` ∈ subject / body）；未知语言回落中文。"""
    values = TEMPLATES[name][field]
    return values.get(locale) or values[DEFAULT_LOCALE]


def resolve(cfg: dict[str, Any], name: str, locale: str = DEFAULT_LOCALE) -> tuple[str, str]:
    """取某个语言档的 (主题, 正文)。

    优先级：该语言档的入库值 → 单语时代的旧键（仅中文）→ 该语言档出厂默认 → 中文出厂默认。
    英文档取不到时回落中文并打日志（docs/i18n-plan.md §4.9）。
    """
    loc = locale if locale in LOCALES else DEFAULT_LOCALE
    subject_key, body_key = settings_keys(name, loc)
    legacy_subject, legacy_body = legacy_settings_keys(name)

    def pick(value: Any, legacy: Any) -> str:
        for candidate in (value, legacy):
            if candidate:
                return str(candidate)
        return ""

    subject = pick(
        cfg.get(subject_key),
        cfg.get(legacy_subject) if loc == DEFAULT_LOCALE else None,
    ) or default(name, "subject", loc)
    body = pick(
        cfg.get(body_key),
        cfg.get(legacy_body) if loc == DEFAULT_LOCALE else None,
    ) or default(name, "body", loc)
    # 只有「该语言档连出厂默认都没有」才算真正的回落中文，需要留痕；
    # 没有自定义内容（用出厂默认）是常态，不打日志。
    if loc != DEFAULT_LOCALE and (
        not TEMPLATES[name]["subject"].get(loc) or not TEMPLATES[name]["body"].get(loc)
    ):
        logger.warning("邮件模板 %s 缺 %s 出厂内容，回落中文发送", name, loc)
    return subject, body


def render(template: str, variables: dict[str, Any]) -> str:
    """把 ``{{var}}`` 替换成实际值；未提供的变量保持原样（便于发现漏配）。"""

    def replace(match: re.Match[str]) -> str:
        key = match.group(1)
        value = variables.get(key)
        return match.group(0) if value is None else str(value)

    return _PLACEHOLDER.sub(replace, template)


def sample_variables(name: str, site_name: str, site_short_name: str) -> dict[str, Any]:
    """后台预览用的示例数据。"""
    from datetime import datetime

    return {
        "site_name": site_name,
        "site_short_name": site_short_name,
        "username": "zhangsan",
        "training_name": "YOLO11s",
        "epoch": 288,
        "epochs": 600,
        "duration": "01:27:00",
        "email": "zhangsan@example.com",
        "link": "https://aihub.example.com/auth/verify?token=sample-token",
        "password": "Abc12345",
        "expire_hours": 24,
        "sent_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "year": datetime.now().year,
    }
