"""邮件模板（管理后台可编辑）。

CVAT 用 Django 的模板引擎（``templates/email/*.html``）渲染邮件，模板是磁盘文件，
改一次就得改代码。AIHUB 的目标是「管理员在后台就能改」，所以：

    * 模板正文存 ``system_settings``（键：``mail_tpl_<name>_subject`` / ``_body``）；
    * 本模块声明每个模板的身份信息（名称、说明、可用变量）与出厂默认值；
    * 渲染用最朴素的 ``{{var}}`` 占位替换 —— 不做任何逻辑/循环，
      因为邮件模板只需要插值，引入模板引擎反而是新的攻击面。

模板键与 CVAT 的对应关系：
    verify   ← email_confirmation（注册后验证邮箱）
    reset    ← password_reset（忘记密码）
    account  ← 管理员建号通知（CVAT 由 Django admin 发，本项目自己发）
    test     ← 后台「发送测试邮件」
"""

from __future__ import annotations

import re
from typing import Any

_PLACEHOLDER = re.compile(r"{{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*}}")

_COMMON_VARS = ["site_name", "site_short_name", "username", "email", "year"]

TEMPLATES: dict[str, dict[str, Any]] = {
    "verify": {
        "label": "邮箱验证",
        "description": "用户注册后收到的验证邮件。开启「强制邮箱验证」时，点开其中的链接才能登录。",
        "variables": [*_COMMON_VARS, "link", "expire_hours"],
        "subject": "请验证你的 {{site_name}} 邮箱",
        "body": (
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
    },
    "reset": {
        "label": "密码重置",
        "description": "用户申请重置密码时收到的邮件，链接里带一次性令牌。",
        "variables": [*_COMMON_VARS, "link", "expire_hours"],
        "subject": "重置你的 {{site_name}} 密码",
        "body": (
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
    },
    "account": {
        "label": "账号创建通知",
        "description": "管理员在后台新建账号并勾选「通知用户」时发送，正文里会带上初始密码。",
        "variables": [*_COMMON_VARS, "password", "link"],
        "subject": "你的 {{site_name}} 账号已创建",
        "body": (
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
    },
    "test": {
        "label": "测试邮件",
        "description": "后台「发送测试邮件」按钮使用的内容，用来确认邮箱配置可用。",
        "variables": [*_COMMON_VARS, "sent_at"],
        "subject": "{{site_name}} 测试邮件",
        "body": (
            "<div style=\"font-family:-apple-system,'Segoe UI',Roboto,Arial,sans-serif;"
            "max-width:560px;margin:0 auto;padding:24px;color:#111\">\n"
            "  <h2 style=\"margin:0 0 16px;font-size:20px\">测试邮件</h2>\n"
            "  <p style=\"margin:0 0 12px\">这是一封来自 <b>{{site_name}}</b> 的测试邮件。</p>\n"
            "  <p style=\"margin:0 0 20px\">能收到它，说明系统邮箱配置正确，"
            "验证邮件与密码重置邮件都可以正常发出。</p>\n"
            "  <p style=\"margin:0;color:#999;font-size:12px\">发送时间：{{sent_at}}</p>\n"
            "</div>"
        ),
    },
}


def settings_keys(name: str) -> tuple[str, str]:
    """模板在 system_settings 里的两个键。"""
    return f"mail_tpl_{name}_subject", f"mail_tpl_{name}_body"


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
        "email": "zhangsan@example.com",
        "link": "https://aihub.example.com/auth/verify?token=sample-token",
        "password": "Abc12345",
        "expire_hours": 24,
        "sent_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "year": datetime.now().year,
    }
