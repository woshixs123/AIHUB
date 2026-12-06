"""认证路由：注册 / 登录 / 当前用户 / 邮箱验证。

与 CVAT 的对应关系（``cvat/apps/iam/urls.py``）：
    login            → LoginViewEx（dj-rest-auth）
    register         → RegisterViewEx（受 IAM_TYPE / ACCOUNT_EMAIL_VERIFICATION 影响）
    password/reset   → PasswordResetView（P1）
    account-confirm  → allauth 的邮箱确认（本项目做成 GET 即确认，同 ACCOUNT_CONFIRM_EMAIL_ON_GET）

差异点：CVAT 的注册开关与邮箱验证策略是 Django settings 常量，AIHUB 改由管理后台配置
（``app/services/system_settings.py``），所以这些判断改成每次请求读配置。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import HTMLResponse
from sqlalchemy import select

from app.api.deps import COOKIE_NAME, CurrentUser, DbSession
from app.core.config import settings
from app.core.password import validate_password
from app.core.security import (
    create_access_token,
    create_scoped_token,
    decode_scoped_token,
    hash_password,
    verify_password,
)
from app.models import User
from app.schemas.auth import LoginRequest, RegisterRequest, ResendVerificationRequest, Token
from app.schemas.user import UserOut
from app.services import mailer, system_settings

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["auth"])

# 验证链接有效期：24 小时（CVAT 的 allauth 默认 3 天，局域网场景短一点更安全）
EMAIL_TOKEN_MINUTES = 60 * 24


def _issue_token(response: Response, user: User) -> Token:
    """签发 JWT：body 里给前端 axios 用，同时写 cookie 供原生下载使用。"""
    token = create_access_token(user.id, user.role)
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=settings.jwt_expires_minutes * 60,
        httponly=True,
        samesite="lax",
        path="/",
    )
    return Token(access_token=token)


def _confirm_page(title: str, detail: str) -> str:
    """验证链接落地页（后端直接出 HTML，不依赖前端路由是否可达）。"""
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title>
<style>
 body{{margin:0;height:100vh;display:flex;align-items:center;justify-content:center;
   font-family:system-ui,-apple-system,"Segoe UI",sans-serif;background:#f0f2f5;color:#262626}}
 .card{{background:#fff;border-radius:12px;padding:40px 48px;box-shadow:0 2px 8px rgba(0,0,0,.06);
   text-align:center;max-width:420px}}
 h1{{font-size:20px;font-weight:500;margin:0 0 12px}}
 p{{margin:0;font-size:14px;color:#595959;line-height:1.6}}
</style></head>
<body><div class="card"><h1>{title}</h1><p>{detail}</p></div></body></html>"""


def _verification_link(request: Request, user: User) -> str:
    token = create_scoped_token(user.id, "email_verify", EMAIL_TOKEN_MINUTES)
    base = str(request.base_url).rstrip("/")
    return f"{base}{settings.api_prefix}/auth/email/confirm?token={token}"


@router.post(
    "/register",
    response_model=Token,
    status_code=status.HTTP_201_CREATED,
    # 环境变量关闭注册时仍从 OpenAPI 里摘掉该路由：前端 cvat-ui 靠 schema 判断是否显示
    # 「注册账号」入口（reducers/server-api-reducer.ts）。后台的运行时开关只能靠 403 生效，
    # 因为 OpenAPI 在进程启动时就固化了。
    include_in_schema=settings.allow_registration,
)
async def register(
    payload: RegisterRequest,
    request: Request,
    response: Response,
    db: DbSession,
) -> Token:
    cfg = await system_settings.load(db)
    if not cfg["allow_registration"]:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "管理员已关闭自助注册，请联系管理员开通账号",
        )

    try:
        validate_password(payload.password, cfg["password_min_length"])
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc

    exists = await db.scalar(select(User).where(User.username == payload.username))
    if exists is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "用户名已存在")

    verification = cfg["email_verification"]
    user = User(
        username=payload.username,
        email=payload.email,
        password_hash=hash_password(payload.password),
        role="user",  # 注册账号固定普通用户
        is_email_verified=verification != "mandatory",
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)

    token = _issue_token(response, user)
    if verification == "mandatory" and user.email:
        try:
            await mailer.send_verification(
                db, user.email, user.username, _verification_link(request, user)
            )
        except (mailer.MailNotConfigured, mailer.MailSendError) as exc:
            # SMTP 配置在保存时就校验过（强制验证必须配 SMTP），这里只是兜底：
            # 发不出去就别把账号锁死，直接放行并在日志里留痕。
            logger.warning("验证邮件发送失败，账号 %s 自动置为已验证：%s", user.username, exc)
            user.is_email_verified = True
            await db.commit()
    return token


@router.post("/login", response_model=Token)
async def login(payload: LoginRequest, response: Response, db: DbSession) -> Token:
    user = await db.scalar(select(User).where(User.username == payload.username))
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "用户名或密码错误")
    if not user.is_active:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "账号已禁用")

    cfg = await system_settings.load(db)
    if cfg["email_verification"] == "mandatory" and not user.is_email_verified:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "邮箱尚未验证，请先点击验证邮件里的链接（可在登录页重新发送）",
        )
    return _issue_token(response, user)


@router.get("/me", response_model=UserOut)
async def me(user: CurrentUser) -> User:
    return user


@router.get("/email/confirm", include_in_schema=False, response_class=HTMLResponse)
async def confirm_email(token: str, db: DbSession) -> HTMLResponse:
    """验证链接（对应 allauth 的 account_confirm_email，GET 即确认）。"""
    try:
        user_id = decode_scoped_token(token, "email_verify")
    except Exception:  # noqa: BLE001 过期 / 篡改都归为无效链接
        return HTMLResponse(
            _confirm_page("链接无效或已过期", "请回到 AIHUB 登录后用「重新发送验证邮件」再试一次。"),
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    user = await db.get(User, user_id)
    if user is None:
        return HTMLResponse(
            _confirm_page("账号不存在", "该链接对应的账号已被删除，请联系管理员。"),
            status_code=status.HTTP_404_NOT_FOUND,
        )

    if not user.is_email_verified:
        user.is_email_verified = True
        await db.commit()
    return HTMLResponse(
        _confirm_page("邮箱验证成功", f"{user.username}，你的邮箱已验证，现在可以回到 AIHUB 登录了。")
    )


@router.post("/email/resend", status_code=status.HTTP_202_ACCEPTED)
async def resend_verification(
    payload: ResendVerificationRequest,
    request: Request,
    db: DbSession,
) -> dict[str, str]:
    """重发验证邮件。

    刻意不用登录态鉴权：开启「强制验证」后未验证账号登录会被 403 拒绝，
    若这里还要 token，用户就永远拿不到新链接了。改成用户名 + 密码自证身份。
    """
    user = await db.scalar(select(User).where(User.username == payload.username))
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "用户名或密码错误")
    if user.is_email_verified:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "邮箱已经验证过了")
    if not user.email:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "该账号没有填写邮箱，请联系管理员")

    try:
        await mailer.send_verification(db, user.email, user.username, _verification_link(request, user))
    except mailer.MailNotConfigured as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    except mailer.MailSendError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"发信失败：{exc}") from exc
    return {"detail": f"验证邮件已重新发送到 {user.email}"}
