"""邮件发送（SMTP）。

CVAT 走 Django 的 ``EMAIL_BACKEND``（默认 None = 不发信），五个参数
（HOST/PORT/USER/PASSWORD/TLS）都要手填。AIHUB 的目标是**只填邮箱地址 + 授权码**：

    * 服务器 / 端口 / 加密方式按邮箱域名从 ``SMTP_PRESETS`` 推断
      （QQ、163、126、Gmail、Outlook 等常见邮箱都已内置）；
    * 自建服务器可以在后台「高级」里手动覆盖；
    * 登录账号默认等于邮箱地址（QQ/163/企业邮箱都是这个规则）。

正文统一走 ``services/mail_template``（后台可编辑），本模块只负责「取配置 → 渲染 → 投递」。
"""

from __future__ import annotations

import asyncio
import logging
import smtplib
from datetime import datetime
from email.message import EmailMessage
from email.utils import formataddr
from html import escape, unescape

from sqlalchemy import select

from app.core.i18n import LocalizedError, get_locale, translate
from app.db.base import async_session_factory
from app.models import User
from app.services import mail_template, system_settings

logger = logging.getLogger(__name__)


class MailNotConfigured(LocalizedError):
    """还没有配置邮箱地址 / 授权码。"""


class MailSendError(LocalizedError):
    """SMTP 连上了但发信失败（认证错、收件人被拒等）。"""


# 域名 → (服务器, 端口, 加密方式)
# 顺序有意义：先精确匹配域名，再按后缀匹配（如 exmail.qq.com 要先于 qq.com）。
SMTP_PRESETS: dict[str, tuple[str, int, str]] = {
    "qq.com": ("smtp.qq.com", 465, "ssl"),
    "foxmail.com": ("smtp.qq.com", 465, "ssl"),
    "vip.qq.com": ("smtp.qq.com", 465, "ssl"),
    "exmail.qq.com": ("smtp.exmail.qq.com", 465, "ssl"),
    "163.com": ("smtp.163.com", 465, "ssl"),
    "126.com": ("smtp.126.com", 465, "ssl"),
    "yeah.net": ("smtp.yeah.net", 465, "ssl"),
    "sina.com": ("smtp.sina.com.cn", 465, "ssl"),
    "sina.cn": ("smtp.sina.com.cn", 465, "ssl"),
    "sohu.com": ("smtp.sohu.com", 465, "ssl"),
    "139.com": ("smtp.139.com", 465, "ssl"),
    "189.cn": ("smtp.189.cn", 465, "ssl"),
    "aliyun.com": ("smtp.aliyun.com", 465, "ssl"),
    "gmail.com": ("smtp.gmail.com", 587, "starttls"),
    "outlook.com": ("smtp-mail.outlook.com", 587, "starttls"),
    "hotmail.com": ("smtp-mail.outlook.com", 587, "starttls"),
    "live.com": ("smtp-mail.outlook.com", 587, "starttls"),
    "msn.com": ("smtp-mail.outlook.com", 587, "starttls"),
    "office365.com": ("smtp.office365.com", 587, "starttls"),
    "icloud.com": ("smtp.mail.me.com", 587, "starttls"),
    "me.com": ("smtp.mail.me.com", 587, "starttls"),
    "yahoo.com": ("smtp.mail.yahoo.com", 465, "ssl"),
    "zoho.com": ("smtp.zoho.com", 465, "ssl"),
}


def infer_smtp(address: str) -> tuple[str, int, str]:
    """按邮箱域名推断服务器参数；未知域名按 ``smtp.<domain>:465 SSL`` 猜一个。

    猜错也不会静默失败：测试发信会立刻报连不上，管理员可以在「高级」里手动改。
    """
    domain = (address.rsplit("@", 1)[-1] if "@" in address else "").strip().lower()
    if not domain:
        return "", 0, ""
    if domain in SMTP_PRESETS:
        return SMTP_PRESETS[domain]
    # 逐级后缀匹配：mail.corp.example.com → corp.example.com → example.com
    parts = domain.split(".")
    for index in range(1, len(parts) - 1):
        suffix = ".".join(parts[index:])
        if suffix in SMTP_PRESETS:
            return SMTP_PRESETS[suffix]
    return f"smtp.{domain}", 465, "ssl"


def resolve_config(cfg: dict) -> dict:
    """把配置归一化成一份可直接投递的参数（含旧版 smtp_* 的兼容回退）。"""
    address = (cfg.get("mail_address") or "").strip()
    auth_code = cfg.get("mail_auth_code") or ""

    # 兼容：2026-12 之前后台存的是 smtp_* 六项。老数据没有 mail_address 时按旧值工作，
    # 管理员在界面上重填一次「邮箱 + 授权码」后即可丢弃旧配置。
    if not address:
        address = (cfg.get("smtp_from_email") or "").strip()
    if not auth_code:
        auth_code = cfg.get("smtp_password") or ""

    host, port, security = infer_smtp(address) if address else ("", 0, "")
    # 高级覆盖优先
    if cfg.get("mail_host"):
        host = cfg["mail_host"]
    if int(cfg.get("mail_port") or 0) > 0:
        port = int(cfg["mail_port"])
    if cfg.get("mail_security"):
        security = cfg["mail_security"]

    username = (cfg.get("smtp_username") or "").strip() or address
    from_name = (cfg.get("mail_from_name") or cfg.get("smtp_from_name") or "AIHUB").strip()

    return {
        "address": address,
        "host": host,
        "port": port,
        "security": security,
        "username": username,
        "password": auth_code,
        "from_email": address,
        "from_name": from_name,
        "configured": bool(address and auth_code and host and port),
    }


async def config_state(db) -> dict:
    """后台展示用：只报告是否配置完整，绝不回传授权码。"""
    cfg = await system_settings.load(db)
    resolved = resolve_config(cfg)
    return {
        "configured": resolved["configured"],
        "address": resolved["address"],
        "host": resolved["host"],
        "port": resolved["port"],
        "security": resolved["security"],
        "username": resolved["username"],
        "from_email": resolved["from_email"],
        "from_name": resolved["from_name"],
        "password_set": bool(resolved["password"]),
        "email_verification": cfg["email_verification"],
    }


def _send_sync(resolved: dict, to: str, subject: str, html: str, text: str) -> None:
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = formataddr((resolved["from_name"] or "AIHUB", resolved["from_email"]))
    message["To"] = to
    message.set_content(text or translate("mail.plain_text_hint"))
    message.add_alternative(html, subtype="html")

    host, port = resolved["host"], int(resolved["port"])
    security = resolved["security"]
    username, password = resolved["username"], resolved["password"]

    try:
        if security == "ssl":
            client = smtplib.SMTP_SSL(host, port, timeout=20)
        else:
            client = smtplib.SMTP(host, port, timeout=20)
        with client:
            if security == "starttls":
                client.ehlo()
                client.starttls()
                client.ehlo()
            if username and password:
                client.login(username, password)
            client.send_message(message)
    except smtplib.SMTPAuthenticationError as exc:
        raise MailSendError("mail.auth_code_invalid") from exc
    except smtplib.SMTPException as exc:
        raise MailSendError(str(exc)) from exc
    except OSError as exc:
        raise MailSendError("mail.connect_failed", host=host, port=port, error=exc) from exc


async def _deliver(resolved: dict, to: str, subject: str, html: str, text: str = "") -> None:
    if not resolved["configured"]:
        raise MailNotConfigured("mail.not_configured")
    # smtplib 是同步阻塞的，丢到线程池避免卡住事件循环（单次最长 20s）
    await asyncio.to_thread(_send_sync, resolved, to, subject, html, text)


def _base_variables(cfg: dict) -> dict:
    site_name = cfg.get("site_name") or "Artificial Intelligence Hub"
    return {
        "site_name": site_name,
        "site_short_name": cfg.get("site_short_name") or "AIHUB",
        "year": datetime.now().year,
    }


def _template_parts(cfg: dict, name: str, locale: str = mail_template.DEFAULT_LOCALE) -> tuple[str, str]:
    return mail_template.resolve(cfg, name, locale)


def render_mail(
    cfg: dict,
    name: str,
    variables: dict,
    locale: str | None = None,
) -> tuple[str, str]:
    """渲染模板，返回 (主题, HTML)。主题里的换行会被压掉，避免被邮件客户端截断。

    ``locale`` 决定用哪一份语言档（docs/i18n-plan.md §4.9）；缺该档内容时
    ``mail_template.resolve`` 内部会回落中文。
    """
    # 调用点不传 locale 时按当前请求语言（X-Locale → Accept-Language → zh）
    locale = locale or get_locale()
    subject_tpl, body_tpl = _template_parts(cfg, name, locale)
    merged = {**_base_variables(cfg), **variables}
    subject = " ".join(mail_template.render(subject_tpl, merged).splitlines()).strip()
    if name == "training_finished":
        merged = {key: escape(str(value)) for key, value in merged.items()}
    html = mail_template.render(body_tpl, merged)
    return subject, html


def plain_text(html: str) -> str:
    """给 HTML 邮件配一段纯文本兜底（去掉标签，保留换行）。"""
    import re

    text = re.sub(r"<br\s*/?>", "\n", html)
    text = re.sub(r"</(p|div|h\d|tr)>", "\n", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _training_duration(seconds: int | None, locale: str) -> str:
    if seconds is None:
        return "—"
    hours, rest = divmod(max(0, seconds), 3600)
    minutes, seconds = divmod(rest, 60)
    labels = ("h", "min", "s") if locale == "en" else ("小时", "分", "秒")
    parts = [
        f"{value} {label}" for value, label in zip((hours, minutes, seconds), labels, strict=True)
        if value
    ]
    return " ".join(parts) or f"0 {labels[-1]}"


async def send_training_finished(
    *, assignee_id: int, name: str, epoch: int | None, epochs: int | None,
    seconds: int | None, locale: str,
) -> None:
    # Release the connection before SMTP. Never look up the run after retention may have removed it.
    async with async_session_factory() as db:
        recipient = (await db.execute(
            select(User.username, User.email).where(User.id == assignee_id, User.is_active.is_(True))
        )).first()
        if not recipient or not (to := (recipient.email or "").strip()):
            return
        cfg = await system_settings.load(db)
    resolved = resolve_config(cfg)
    if not resolved["configured"]:
        return
    subject, html = render_mail(cfg, "training_finished", {
        "username": recipient.username,
        "email": to,
        "training_name": name,
        "epoch": epoch if epoch is not None else "—",
        "epochs": epochs if epochs is not None else "—",
        "duration": _training_duration(seconds, locale),
    }, locale)
    await _deliver(resolved, to, subject, html, unescape(plain_text(html)))


async def send_test(db, to: str, locale: str | None = None) -> None:
    """后台「发送测试邮件」按钮。"""
    cfg = await system_settings.load(db)
    resolved = resolve_config(cfg)
    subject, html = render_mail(
        cfg, "test", {"sent_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}, locale,
    )
    await _deliver(resolved, to, subject, html, plain_text(html))


async def send_verification(
    db, to: str, username: str, link: str, expire_hours: int = 24,
    locale: str | None = None,
) -> None:
    """注册后的邮箱验证邮件（对应 CVAT 的 email_confirmation）。"""
    cfg = await system_settings.load(db)
    resolved = resolve_config(cfg)
    subject, html = render_mail(cfg, "verify", {
        "username": username,
        "email": to,
        "link": link,
        "expire_hours": expire_hours,
    }, locale)
    await _deliver(resolved, to, subject, html, plain_text(html))


async def send_password_reset(
    db, to: str, username: str, link: str, expire_hours: int = 2,
    locale: str | None = None,
) -> None:
    """密码重置邮件（P1 的忘记密码流程会用到）。"""
    cfg = await system_settings.load(db)
    resolved = resolve_config(cfg)
    subject, html = render_mail(cfg, "reset", {
        "username": username,
        "email": to,
        "link": link,
        "expire_hours": expire_hours,
    }, locale)
    await _deliver(resolved, to, subject, html, plain_text(html))


async def send_account_created(
    db, to: str, username: str, password: str, link: str,
    locale: str | None = None,
) -> None:
    """管理员建号后的通知邮件。"""
    cfg = await system_settings.load(db)
    resolved = resolve_config(cfg)
    subject, html = render_mail(cfg, "account", {
        "username": username,
        "email": to,
        "password": password,
        "link": link,
    }, locale)
    await _deliver(resolved, to, subject, html, plain_text(html))
