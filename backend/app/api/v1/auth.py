"""认证路由：注册 / 登录 / 当前用户 / 邮箱验证。

与 CVAT 的对应关系（``cvat/apps/iam/urls.py``）：
    login            → LoginViewEx（dj-rest-auth）
    register         → RegisterViewEx（受 IAM_TYPE / ACCOUNT_EMAIL_VERIFICATION 影响）
    password/change  → PasswordChangeView（dj-rest-auth，序列化器 PasswordChangeSerializerEx）
    password/reset   → PasswordResetView（尚未实现）
    account-confirm  → allauth 的邮箱确认（本项目做成 GET 即确认，同 ACCOUNT_CONFIRM_EMAIL_ON_GET）

差异点：CVAT 的注册开关与邮箱验证策略是 Django settings 常量，AIHUB 改由管理后台配置
（``app/services/system_settings.py``），所以这些判断改成每次请求读配置。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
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
from app.schemas.auth import (
    ChangePasswordRequest,
    LoginRequest,
    RegisterRequest,
    ResendVerificationRequest,
    Token,
)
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


# 邮箱确认后的落地点（对齐 CVAT settings/base.py:324-326 的两个重定向常量）：
#   ACCOUNT_EMAIL_CONFIRMATION_ANONYMOUS_REDIRECT_URL = "/auth/email-confirmation"
#   INCORRECT_EMAIL_CONFIRMATION_URL = "/auth/incorrect-email-confirmation"
# 用相对地址，前端与后端同源（开发期经 Vite 代理、生产由后端托管）时都成立。
EMAIL_CONFIRMATION_URL = "/auth/email-confirmation"
INCORRECT_EMAIL_CONFIRMATION_URL = "/auth/incorrect-email-confirmation"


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
async def login(
    payload: LoginRequest, request: Request, response: Response, db: DbSession
) -> Token:
    user = await db.scalar(select(User).where(User.username == payload.username))
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "用户名或密码错误")
    if not user.is_active:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "账号已禁用")

    cfg = await system_settings.load(db)
    if cfg["email_verification"] == "mandatory" and not user.is_email_verified:
        # 移植 TokenObtainPairViewEx.post（cvat/apps/iam/views.py:44-67）：
        # 账号密码正确但邮箱未验证时，**先补发一封验证邮件**，再返回 400，body 是
        # "Unverified email"。前端 reducers/auth-reducer 与 actions/auth-actions:147
        # 就是靠这条消息里的 "Unverified email" 判断要不要把登录页跳到
        # /auth/email-verification-sent，所以这句原文必须保留在消息里。
        try:
            await mailer.send_verification(
                db, user.email, user.username, _verification_link(request, user)
            )
        except (mailer.MailNotConfigured, mailer.MailSendError) as exc:
            logger.warning("未验证账号登录时补发验证邮件失败：%s", exc)
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Unverified email（邮箱尚未验证，已重新发送验证邮件，请查收）",
        )
    return _issue_token(response, user)


@router.post("/password/change")
async def change_password(
    payload: ChangePasswordRequest, user: CurrentUser, db: DbSession
) -> dict[str, str]:
    """修改密码（对应 CVAT ``iam/urls.py`` 的 ``password/change`` → dj-rest-auth 的
    ``PasswordChangeView``，序列化器是 ``PasswordChangeSerializerEx``）。

    校验顺序与上游一致，不要调整：
      1. 旧密码是否正确  2. 两次新密码是否一致  3. 密码强度校验器
    上游成功时返回 ``{"detail": "New password has been saved."}``，
    前端 ``changePasswordAsync`` 只看是否抛错，body 不参与逻辑。

    另外这个端点存在与否，决定了前端「安全」页要不要显示修改密码卡片：
    ``server-api-reducer`` 用 ``schema.paths`` 里有没有 ``/api/auth/password/change``
    做能力探测（isPasswordChangeEnabled），所以路由必须落在 openapi 里。
    """
    if not verify_password(payload.old_password, user.password_hash):
        # PasswordChangeSerializer.validate_old_password
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "当前密码不正确，请重新输入"
        )

    if payload.new_password1 != payload.new_password2:
        # PasswordChangeSerializer.validate
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "两次输入的新密码不一致")

    cfg = await system_settings.load(db)
    try:
        validate_password(payload.new_password1, cfg["password_min_length"])
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc

    user.password_hash = hash_password(payload.new_password1)
    await db.commit()
    return {"detail": "新密码已保存"}


@router.get("/me", response_model=UserOut)
async def me(user: CurrentUser) -> User:
    return user


@router.get("/email/confirm", include_in_schema=False)
async def confirm_email(token: str, db: DbSession) -> RedirectResponse:
    """验证链接（对应 allauth 的 ``ConfirmEmailViewEx``：``CONFIRM_EMAIL_ON_GET`` 时 GET 即确认）。

    上游是「确认成功 → 302 到 /auth/email-confirmation；链接无效 → 302 到
    /auth/incorrect-email-confirmation」，由前端两个静态页渲染结果，
    这里保持一致（此前是后端直出 HTML，属于兼容适配，现已按上游改回）。
    """
    try:
        user_id = decode_scoped_token(token, "email_verify")
    except Exception:  # noqa: BLE001 过期 / 篡改都归为无效链接
        return RedirectResponse(INCORRECT_EMAIL_CONFIRMATION_URL, status_code=status.HTTP_302_FOUND)

    user = await db.get(User, user_id)
    if user is None:
        return RedirectResponse(INCORRECT_EMAIL_CONFIRMATION_URL, status_code=status.HTTP_302_FOUND)

    if not user.is_email_verified:
        user.is_email_verified = True
        await db.commit()
    return RedirectResponse(EMAIL_CONFIRMATION_URL, status_code=status.HTTP_302_FOUND)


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
