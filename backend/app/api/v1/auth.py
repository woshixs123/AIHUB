"""认证路由：注册 / 登录 / 当前用户 / 邮箱验证。

与 CVAT 的对应关系（``cvat/apps/iam/urls.py``）：
    login            → LoginViewEx（dj-rest-auth）
    register         → RegisterViewEx（受 IAM_TYPE / ACCOUNT_EMAIL_VERIFICATION 影响）
    password/change  → PasswordChangeView（dj-rest-auth，序列化器 PasswordChangeSerializerEx）
    password/reset   → PasswordResetView（同上，PasswordResetSerializerEx）
    password/reset/confirm → PasswordResetConfirmView（同上，PasswordResetConfirmSerializerEx）
    rules            → RulesView（返回 OPA bundle，本项目用空 tar 占位）
    account-confirm  → allauth 的邮箱确认（本项目做成 GET 即确认，同 ACCOUNT_CONFIRM_EMAIL_ON_GET）

差异点：CVAT 的注册开关与邮箱验证策略是 Django settings 常量，AIHUB 改由管理后台配置
（``app/services/system_settings.py``），所以这些判断改成每次请求读配置。
"""

from __future__ import annotations

import hashlib
import logging

from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy import select

from app.api.deps import COOKIE_NAME, CurrentUser, DbSession
from app.core.config import settings
from app.core.password import validate_password
from app.core.security import (
    create_access_token,
    create_scoped_token,
    decode_scoped_token,
    decode_token,
    hash_password,
    verify_password,
)
from app.models import User
from app.schemas.auth import (
    ChangePasswordRequest,
    LoginRequest,
    PasswordResetRequest,
    RegisterRequest,
    ResendVerificationRequest,
    ResetPasswordConfirmRequest,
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


# 密码重置链接有效期：与 mailer.send_password_reset 的 expire_hours 默认值（2 小时）一致，
# 邮件模板里的「{{expire_hours}} 小时内有效」用的也是这个值。
# （上游 PASSWORD_RESET_TIMEOUT 是 Django 默认的 3 天 259200 秒，局域网场景收紧。）
PASSWORD_RESET_MINUTES = 60 * 2


def _password_fingerprint(user: User) -> str:
    """密码哈希的短指纹，让重置链接「用过即废」。

    上游 ``default_token_generator`` 把 password 与 last_login 一起算进 token，
    所以改完密码旧链接立刻失效。这里把指纹塞进 scoped JWT 的自定义声明：
    改密 → 哈希变 → 指纹对不上 → 旧链接作废。
    """
    return hashlib.sha256(user.password_hash.encode("utf-8")).hexdigest()[:16]


def _password_reset_link(request: Request, user: User) -> str:
    """拼重置链接，形态对齐上游：``{前端页}?uid=..&token=..``。

    allauth 的邮件模板拼的是 ``{domain}/reset/{uid}/{token}``，而前端
    ``reset-password-confirm-form.tsx:24-28`` 是从 URL 的 query 里取 ``uid``、``token``
    再随表单回传，所以这里直接把两者放 query，省掉一次前端跳转。
    """
    token = create_scoped_token(
        user.id,
        "password_reset",
        PASSWORD_RESET_MINUTES,
        extra={"pfp": _password_fingerprint(user)},
    )
    base = str(request.base_url).rstrip("/")
    return f"{base}/auth/password/reset/confirm?uid={user.id}&token={token}"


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


@router.post("/password/reset")
async def request_password_reset(
    payload: PasswordResetRequest, request: Request, db: DbSession
) -> dict[str, str]:
    """申请重置密码（对应 CVAT ``iam/urls.py:57`` 的 ``password/reset`` →
    dj-rest-auth ``PasswordResetView``，序列化器 ``PasswordResetSerializerEx``）。

    上游行为照搬，三条都不能改：
      1. **不论邮箱是否存在都返回 200 与同一句话**，否则就成了账号枚举接口；
      2. 只有「邮箱存在 + 账号未禁用」才真发信；
      3. detail 原文 ``Password reset e-mail has been sent.``（前端不看 body，纯兼容）。

    唯一的适配是错误码：SMTP 压根没配时返回 400 说清楚。配置是全局的，
    和「这个邮箱存不存在」无关，所以不构成信息泄露；真发信失败则只记日志、仍回 200，
    否则「发信失败」这个信号本身就暴露了邮箱已注册。
    """
    user = await db.scalar(select(User).where(User.email == payload.email))
    if user is not None and user.is_active and user.email:
        try:
            await mailer.send_password_reset(
                db,
                user.email,
                user.username,
                _password_reset_link(request, user),
                expire_hours=PASSWORD_RESET_MINUTES // 60,
            )
        except mailer.MailNotConfigured as exc:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
        except mailer.MailSendError as exc:
            logger.warning("密码重置邮件发送失败（%s）：%s", user.email, exc)
    return {"detail": "Password reset e-mail has been sent."}


@router.post("/password/reset/confirm", response_model=None)
async def confirm_password_reset(
    payload: ResetPasswordConfirmRequest, db: DbSession
) -> dict[str, str] | JSONResponse:
    """用邮件里的链接设置新密码（对应 ``password/reset/confirm`` →
    dj-rest-auth ``PasswordResetConfirmView``，序列化器 ``PasswordResetConfirmSerializerEx``）。

    校验顺序与上游一致，错误体也用上游的「字段名 → 消息数组」形状
    （``{"token": [...]}`` / ``{"new_password2": [...]}``），因为前端
    ``cvat-core`` 的 ``generateError`` 对非 detail 对象会拼成 ``**字段**: 消息``：
      1. token 是否有效（scope、过期、指纹都得对上，见 ``_password_fingerprint``）
      2. uid 与 token 里的用户是否同一人
      3. 两次新密码是否一致
      4. 密码强度（本项目策略，同改密端点）
    """
    try:
        claims = decode_token(payload.token)
        if claims.get("scope") != "password_reset":
            raise ValueError("令牌用途不匹配")
        user_id = int(claims["sub"])
        fingerprint = str(claims.get("pfp") or "")
    except Exception:  # noqa: BLE001 过期 / 篡改 / 用途不符一律按无效链接处理
        return JSONResponse(
            {"token": ["链接无效或已过期，请重新申请"]},
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    user = await db.get(User, user_id)
    if user is None or not user.is_active or str(user.id) != str(payload.uid):
        return JSONResponse(
            {"uid": ["链接无效或已过期，请重新申请"]},
            status_code=status.HTTP_400_BAD_REQUEST,
        )
    if fingerprint != _password_fingerprint(user):
        # 密码已经被改过（或用过这条链接），上游的 token 在这种情况下同样失效
        return JSONResponse(
            {"token": ["链接已失效，请重新申请"]},
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    if payload.new_password1 != payload.new_password2:
        return JSONResponse(
            {"new_password2": ["两次输入的新密码不一致"]},
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    cfg = await system_settings.load(db)
    try:
        validate_password(payload.new_password1, cfg["password_min_length"])
    except ValueError as exc:
        return JSONResponse(
            {"new_password1": [str(exc)]},
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    user.password_hash = hash_password(payload.new_password1)
    await db.commit()
    return {"detail": "Password has been reset with the new password."}


@router.get("/rules")
async def auth_rules() -> Response:
    """对应 CVAT ``iam/views.py:108-115`` 的 ``RulesView``。

    上游把 OPA bundle 以 ``application/x-tar`` 吐给客户端，供前端在本地做权限判断
    （``@_etag(lambda request: get_opa_bundle()[1])`` 还带了 ETag）。

    本项目没有 OPA：权限判断全部写在后端各端点的依赖里（见 ``app/api/deps.py`` 的角色校验）。
    前端也不消费这个端点——在 aihub-core / aihub-ui 里 grep ``auth/rules`` 是零引用。
    为了让「路径存在」这条契约成立（外部脚本、老客户端探活都会打它），
    返回一个**合法的空 tar**（1024 个零字节 = 两个结束块，任何 tar 阅读器解析为空归档），
    而不是 404 或错误结构。
    """
    return Response(content=b"\x00" * 1024, media_type="application/x-tar")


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
