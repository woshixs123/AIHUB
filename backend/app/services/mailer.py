"""邮件发送（SMTP）。

CVAT 走 Django 的 EMAIL_BACKEND（默认 None = 不发信，``cvat.settings.email_settings``
里换成 console backend 用于测试）。AIHUB 没有 Django，改成读管理后台里配置的
SMTP 参数，用标准库 smtplib 在后台线程发送（异步不阻塞事件循环）。

只服务后台需求里明确的三件事：测试发信、邮箱验证、（P1 的）密码重置。
"""

from __future__ import annotations

import asyncio
import logging
import smtplib
from datetime import datetime
from email.message import EmailMessage
from email.utils import formataddr

from app.services import system_settings

logger = logging.getLogger(__name__)


class MailNotConfigured(RuntimeError):
    """SMTP 还没配全。"""


class MailSendError(RuntimeError):
    """SMTP 连上了但发信失败（认证错、收件人被拒等）。"""


async def config_state(db) -> dict:
    """后台展示用：只报告是否配置完整，绝不回传密码。"""
    cfg = await system_settings.load(db)
    has_host = bool(cfg["smtp_host"])
    has_from = bool(cfg["smtp_from_email"])
    return {
        "configured": has_host and has_from,
        "host": cfg["smtp_host"],
        "port": cfg["smtp_port"],
        "security": cfg["smtp_security"],
        "username": cfg["smtp_username"],
        "from_email": cfg["smtp_from_email"],
        "from_name": cfg["smtp_from_name"],
        "password_set": bool(cfg["smtp_password"]),
        "email_verification": cfg["email_verification"],
    }


async def _send(cfg: dict, to: str, subject: str, html: str, text: str) -> None:
    if not cfg["smtp_host"] or not cfg["smtp_from_email"]:
        raise MailNotConfigured("还没有配置 SMTP 服务器或发件人地址")

    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = formataddr((cfg["smtp_from_name"] or "AIHUB", cfg["smtp_from_email"]))
    message["To"] = to
    message.set_content(text or "请用支持 HTML 的邮件客户端查看。")
    message.add_alternative(html, subtype="html")

    host, port = cfg["smtp_host"], int(cfg["smtp_port"])
    security = cfg["smtp_security"]
    username, password = cfg["smtp_username"], cfg["smtp_password"]

    def _blocking() -> None:
        try:
            if security == "ssl":
                client = smtplib.SMTP_SSL(host, port, timeout=15)
            else:
                client = smtplib.SMTP(host, port, timeout=15)
            with client:
                if security == "starttls":
                    client.ehlo()
                    client.starttls()
                    client.ehlo()
                if username and password:
                    client.login(username, password)
                client.send_message(message)
        except smtplib.SMTPException as exc:  # 认证失败 / 收件人被拒 / 连接被断
            raise MailSendError(str(exc)) from exc

    # smtplib 是同步阻塞的，丢到线程池避免卡住事件循环（单次最长 15s）
    await asyncio.to_thread(_blocking)


async def send_mail(db, to: str, subject: str, html: str, text: str = "") -> None:
    cfg = await system_settings.load(db)
    await _send(cfg, to, subject, html, text)


async def send_test(db, to: str) -> None:
    """后台「发送测试邮件」按钮。"""
    cfg = await system_settings.load(db)
    site = cfg["site_short_name"] or "AIHUB"
    await _send(
        cfg,
        to,
        f"{site} 测试邮件",
        (
            f"<p>这是一封来自 <b>{site}</b> 的测试邮件。</p>"
            f"<p>能收到它，说明 SMTP 配置正确，验证邮件与密码重置邮件都可以正常发出。</p>"
            f"<p style='color:#666'>发送时间：{datetime.now():%Y-%m-%d %H:%M:%S}</p>"
        ),
        "这是一封测试邮件。能收到它，说明 SMTP 配置正确。",
    )


async def send_verification(db, to: str, username: str, link: str) -> None:
    """注册后的邮箱验证邮件（对应 CVAT 的 email_confirmation）。"""
    cfg = await system_settings.load(db)
    site = cfg["site_short_name"] or "AIHUB"
    await _send(
        cfg,
        to,
        f"请验证你的 {site} 邮箱",
        (
            f"<p>{username}，你好：</p>"
            f"<p>请点击下面的链接完成邮箱验证（24 小时内有效）：</p>"
            f"<p><a href='{link}'>{link}</a></p>"
            f"<p style='color:#666'>如果这不是你本人的操作，忽略这封邮件即可。</p>"
        ),
        f"请在浏览器打开以下链接完成邮箱验证（24 小时内有效）：{link}",
    )
