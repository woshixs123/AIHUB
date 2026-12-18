"""认证路由：注册 / 登录 / 当前用户 / 邮箱验证。

与 CVAT 的对应关系（``cvat/apps/iam/urls.py``）：
    login            → LoginViewEx（dj-rest-auth）
    logout           → LogoutView（dj-rest-auth 删 session；本项目改成清 cookie）
    register         → RegisterViewEx（受 IAM_TYPE / ACCOUNT_EMAIL_VERIFICATION 影响）
    password/change  → PasswordChangeView（dj-rest-auth，序列化器 PasswordChangeSerializerEx）
    password/reset   → PasswordResetView（同上，PasswordResetSerializerEx）
    password/reset/confirm → PasswordResetConfirmView（同上，PasswordResetConfirmSerializerEx）
    account-confirm  → allauth 的邮箱确认（本项目做成 GET 即确认，同 ACCOUNT_CONFIRM_EMAIL_ON_GET）

**刻意不移植** ``GET /rules``（上游 ``iam/views.py:108`` 的 RulesView）：它唯一的用途是把
OPA 权限 bundle（``application/x-tar``）交给客户端做前端授权判断。AIHUB 没有 OPA，
权限全在后端依赖里（``app/api/deps.py``），上游前端自己也不消费这个端点
（cvat-core / cvat-ui 里 grep ``auth/rules`` 零引用），所以整条路径直接不注册，
而不是回一个空 bundle 假装有。

差异点：CVAT 的注册开关与邮箱验证策略是 Django settings 常量，AIHUB 改由管理后台配置
（``app/services/system_settings.py``），所以这些判断改成每次请求读配置。
"""

from __future__ import annotations

import hashlib
import logging

from fastapi import APIRouter, Request, Response, status
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy import func, select

from app.api.deps import COOKIE_NAME, CurrentUser, DbSession
from app.core.config import settings
from app.core.i18n import LocalizedError, api_error, api_error_from, translate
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
    RegisterOut,
    RegisterRequest,
    ResendVerificationRequest,
    ResetPasswordConfirmRequest,
    Token,
)
from app.schemas.user import UserOut
from app.services import mailer, rate_limit, system_settings

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["auth"])

# 验证链接有效期：24 小时（CVAT 的 allauth 默认 3 天，局域网场景短一点更安全）
EMAIL_TOKEN_MINUTES = 60 * 24


def _cookie_attrs() -> dict:
    """登录下发与登出清除**共用**的 cookie 属性。

    为什么必须共用：浏览器按 (name, domain, path) 匹配旧 cookie，属性对不上时
    ``delete_cookie`` 会静默失败，表现就是"点了退出、刷新一下又是登录态"。
    ``secure`` 跟着 ``settings.cookie_secure`` 走，不在两处各写死一次 ——
    内网 http 部署必须为 False，上了 https 由环境变量打开。
    """
    return {
        "path": "/",
        "httponly": True,
        "samesite": "lax",
        "secure": settings.cookie_secure,
    }


def _issue_token(response: Response, user: User) -> Token:
    """签发 JWT：body 里给前端 axios 用，同时写 cookie 供原生下载使用。"""
    token = create_access_token(user.id, user.role)
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=settings.jwt_expires_minutes * 60,
        **_cookie_attrs(),
    )
    return Token(access_token=token)


# 邮箱确认后的落地点（对齐 CVAT settings/base.py:324-326 的两个重定向常量）：
#   ACCOUNT_EMAIL_CONFIRMATION_ANONYMOUS_REDIRECT_URL = "/auth/email-confirmation"
#   INCORRECT_EMAIL_CONFIRMATION_URL = "/auth/incorrect-email-confirmation"
# 用相对地址，前端与后端同源（开发期经 Vite 代理、生产由后端托管）时都成立。
EMAIL_CONFIRMATION_URL = "/auth/email-confirmation"
INCORRECT_EMAIL_CONFIRMATION_URL = "/auth/incorrect-email-confirmation"


def _mail_base(request: Request) -> str:
    """邮件里链接的站点根地址：取**请求 Host**（经前置 nginx 转发后的可信 Host）。

    这里与上游的取法不同，是有意的选择，两边都写清楚：

      上游密码重置**不取 Host**：``PasswordResetSerializerEx.get_email_options``
      （iam/serializers.py:131-138）返回 ``{"domain_override": settings.UI_HOST + UI_PORT}``，
      而 ``UI_HOST``/``UI_PORT`` 只在 settings/development.py:22-24 定义（默认 localhost:3000），
      生产配置没有它们 → ``domain_override=None`` → ``ResetPasswordFormEx.save``
      （iam/forms.py:31-37）退到 ``get_current_site(request)``，因 ``SITE_ID = 1``
      （settings/base.py:155）查的是 ``django_site`` 表第 1 行（出厂值 example.com，
      全仓没有任何代码去改它）。

      上游敢在验证邮件里直接 ``request.build_absolute_uri``（allauth 默认的
      ``get_email_confirmation_url``），是因为**边缘层已经把 Host 锁死了**：
      traefik 路由规则 ``Host(${CVAT_HOST:-localhost})``（docker-compose.yml:109-112、260）
      只放行部署地址；``USE_X_FORWARDED_HOST = True``（base.py:688）让 Django 信任
      ``X-Forwarded-Host``；``ALLOWED_HOSTS: '*'``（docker-compose.yml:98）说明
      Django 自己不设防，防在边缘。

    AIHUB 采用同一思路：链接跟随 Host，但**在 nginx 上禁掉回环地址**
    （见 deploy/nginx/conf.d/aihub.conf 的 $host 判断，对应上游 traefik 的 Host 规则）。
    所以只要访问者用的是局域网地址，链接就一定是那个局域网地址，
    不会再出现 127.0.0.1 / localhost 这种只有本机能点的链接。
    """
    return str(request.base_url).rstrip("/")


def _verification_link(request: Request, user: User) -> str:
    token = create_scoped_token(user.id, "email_verify", EMAIL_TOKEN_MINUTES)
    base = _mail_base(request)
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
    """拼重置链接，链接形态与上游**逐字一致**，只有域名取法不同（见 ``_mail_base``）。

    上游 ``cvat/apps/iam/templates/authentication/password_reset_key_message.html``
    的链接是::

        {{ protocol }}://{{ domain }}/auth/password/reset/confirm?uid={{ uid }}&token={{ token }}

    即 uid / token 走 **query**（不是 path），落点就是前端路由
    ``cvat-app.tsx:659`` 的 ``/auth/password/reset/confirm``，
    表单 ``reset-password-confirm-form.tsx`` 也从 query 里取这两个值。
    """
    token = create_scoped_token(
        user.id,
        "password_reset",
        PASSWORD_RESET_MINUTES,
        extra={"pfp": _password_fingerprint(user)},
    )
    base = _mail_base(request)
    return f"{base}/auth/password/reset/confirm?uid={user.id}&token={token}"


@router.post(
    "/register",
    response_model=RegisterOut,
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
) -> RegisterOut:
    cfg = await system_settings.load(db)
    if not cfg["allow_registration"]:
        raise api_error(
            status.HTTP_403_FORBIDDEN,
            "auth.registration_disabled",
        )

    try:
        validate_password(payload.password, cfg["password_min_length"])
    except (ValueError, LocalizedError) as exc:
        raise api_error_from(status.HTTP_400_BAD_REQUEST, exc) from exc

    exists = await db.scalar(select(User).where(User.username == payload.username))
    if exists is not None:
        raise api_error(status.HTTP_409_CONFLICT, "auth.username_taken")

    verification = cfg["email_verification"]
    user = User(
        username=payload.username,
        email=payload.email,
        password_hash=hash_password(payload.password),
        role="user",  # 注册账号固定普通用户
        is_email_verified=verification != "mandatory",
        last_name=payload.last_name.strip(),
        first_name=payload.first_name.strip(),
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
    return RegisterOut(
        access_token=token.access_token,
        token_type=token.token_type,
        username=user.username,
        email=user.email or "",
        first_name=user.first_name,
        last_name=user.last_name,
        # 以库里的最终状态为准：自动置为已验证时这里是 False
        email_verification_required=not user.is_email_verified,
    )


@router.post("/login", response_model=Token)
async def login(
    payload: LoginRequest, request: Request, response: Response, db: DbSession
) -> Token:
    # 上游 ACCOUNT_LOGIN_METHODS = {"username", "email"}，两种凭据都能登录。
    # 邮箱按不区分大小写匹配（Django 的 User 用 EmailField + 唯一约束，比较也忽略大小写）。
    if payload.username and payload.username.strip():
        user = await db.scalar(select(User).where(User.username == payload.username.strip()))
    else:
        email = (payload.email or "").strip().lower()
        user = await db.scalar(select(User).where(func.lower(User.email) == email))
    # 失败一律同一个错误、同一个状态码：不区分「账号不存在」与「密码错误」，避免枚举账号。
    if user is None or not verify_password(payload.password, user.password_hash):
        raise api_error(status.HTTP_401_UNAUTHORIZED, "auth.bad_credentials")
    if not user.is_active:
        raise api_error(status.HTTP_403_FORBIDDEN, "auth.account_disabled")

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
        raise api_error(
            status.HTTP_400_BAD_REQUEST,
            "auth.email_unverified",
        )
    return _issue_token(response, user)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(response: Response, request: Request) -> Response:
    """登出：清除登录时下发的 ``aihub_token`` cookie。

    与上游的关系：CVAT 走 dj-rest-auth 的 ``/auth/logout``（删 session）。
    本项目是 JWT，服务端没有会话可销毁，能清的就是那枚 cookie；body 里的 Bearer
    token 由前端自己从 localStorage 删除（``server-proxy.logout``）。

    **幂等**：未登录、根本没带 cookie、token 已过期，统统返回 204。
    前端把 204 当作"登出成功"的信号；这里回 401 会让登出流程卡在中间状态
    （token 过期时恰恰是最常见的登出场景）。

    不校验 Authorization：即使 Bearer 已失效也要能清 cookie。

    已知限制：JWT 本身不可撤销，登出只是让**浏览器**忘掉它；已经泄露/备份出去的
    token 在 ``jwt_expires_minutes``（默认 7 天）到期前仍然可用。内网部署接受该取舍，
    见 README「尚未实现」表里「登出立即失效（JWT 撤销）」一行。
    """
    from app.services.streams import disconnect_cookie

    if token := request.cookies.get(COOKIE_NAME):
        await disconnect_cookie(token)
    response.delete_cookie(COOKIE_NAME, **_cookie_attrs())
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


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
        raise api_error(
            status.HTTP_400_BAD_REQUEST, "auth.current_password_incorrect"
        )

    if payload.new_password1 != payload.new_password2:
        # PasswordChangeSerializer.validate
        raise api_error(status.HTTP_400_BAD_REQUEST, "auth.password_mismatch")

    cfg = await system_settings.load(db)
    try:
        validate_password(payload.new_password1, cfg["password_min_length"])
    except (ValueError, LocalizedError) as exc:
        raise api_error_from(status.HTTP_400_BAD_REQUEST, exc) from exc

    user.password_hash = hash_password(payload.new_password1)
    await db.commit()
    return {"detail": translate("auth.password_saved")}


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
            raise api_error_from(status.HTTP_400_BAD_REQUEST, exc) from exc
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
            raise ValueError("unexpected token scope")
        user_id = int(claims["sub"])
        fingerprint = str(claims.get("pfp") or "")
    except Exception:  # noqa: BLE001 过期 / 篡改 / 用途不符一律按无效链接处理
        return JSONResponse(
            {"token": [translate("auth.reset_link_invalid")]},
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    user = await db.get(User, user_id)
    if user is None or not user.is_active or str(user.id) != str(payload.uid):
        return JSONResponse(
            {"uid": [translate("auth.reset_link_invalid")]},
            status_code=status.HTTP_400_BAD_REQUEST,
        )
    if fingerprint != _password_fingerprint(user):
        # 密码已经被改过（或用过这条链接），上游的 token 在这种情况下同样失效
        return JSONResponse(
            {"token": [translate("auth.reset_link_used")]},
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    if payload.new_password1 != payload.new_password2:
        return JSONResponse(
            {"new_password2": [translate("auth.password_mismatch")]},
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    cfg = await system_settings.load(db)
    try:
        validate_password(payload.new_password1, cfg["password_min_length"])
    except (ValueError, LocalizedError) as exc:
        return JSONResponse(
            {"new_password1": [translate(exc.key, **exc.params) if isinstance(exc, LocalizedError) else str(exc)]},
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    user.password_hash = hash_password(payload.new_password1)
    await db.commit()
    return {"detail": "Password has been reset with the new password."}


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


# 重发验证邮件的限流参数（见 services/rate_limit.py 的进程内计数）
RESEND_WINDOW_SECONDS = 60
RESEND_EMAIL_LIMIT = 1  # 同一邮箱每分钟 1 次
RESEND_IP_LIMIT = 5  # 同一 IP 每分钟 5 次


def _client_ip(request: Request) -> str:
    """取客户端 IP。经 nginx 转发时 ``X-Forwarded-For`` 由前置代理追加（不是客户端可控），
    取第一段；直连（开发期 Vite 代理）时退回 socket 地址。"""
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


@router.post("/email/resend", status_code=status.HTTP_204_NO_CONTENT)
async def resend_verification(
    payload: ResendVerificationRequest,
    request: Request,
    db: DbSession,
) -> Response:
    """重发验证邮件（免登录，统一 204）。

    为什么统一响应：这个接口不需要任何凭据，如果「邮箱不存在 / 已验证 / 刚发过」
    各回一种状态，就等于把注册用户表开放给任何人枚举。所以除了限流（429）之外
    一律 204，耗时也尽量对齐（先限流、再查库、只在确实需要时发信）。

    已存在且已验证的账号不发信 —— 用户其实不需要这封邮件；但响应与未注册一样。
    发信失败只记日志，同样不回错误，避免通过 5xx 反推邮箱存在。
    """
    email = payload.email.strip().lower()
    ip = _client_ip(request)

    if rate_limit.hit("auth.resend.email", email, RESEND_EMAIL_LIMIT, RESEND_WINDOW_SECONDS):
        raise api_error(status.HTTP_429_TOO_MANY_REQUESTS, "auth.rate_limited")
    if rate_limit.hit("auth.resend.ip", ip, RESEND_IP_LIMIT, RESEND_WINDOW_SECONDS):
        raise api_error(status.HTTP_429_TOO_MANY_REQUESTS, "auth.rate_limited")

    user = await db.scalar(select(User).where(func.lower(User.email) == email))
    if user is not None and user.is_active and user.email and not user.is_email_verified:
        try:
            await mailer.send_verification(
                db, user.email, user.username, _verification_link(request, user)
            )
        except Exception:  # noqa: BLE001 不向匿名调用方泄露发信失败
            logger.warning("重发验证邮件失败（%s）", user.email, exc_info=True)

    return Response(status_code=status.HTTP_204_NO_CONTENT)
