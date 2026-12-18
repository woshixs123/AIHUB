"""管理后台接口（全部要求 superuser）。

CVAT 对应的东西是 Django admin（``cvat/urls.py: path("admin/", admin.site.urls)``），
里面有 User/Group、Organization、AccessToken、Webhook 以及 Task/Job/Project 等模型的
CRUD。AIHUB 没有 Django，且业务模型（任务/作业/项目/模型/训练）已经有各自的页面，
所以后台只保留「Django admin 里真正需要人手动改」的那部分：

    /admin/overview   系统信息 + 后台任务心跳（原 Django admin 首页的「站点信息」）
    /admin/tasks      后台任务心跳快照（概览页 5 秒轮询用，比 /overview 轻）
    /admin/settings   运行时配置（对应 Django settings 里的 EMAIL_*/ACCOUNT_* 等）
    /admin/branding   品牌资源状态（对应 LOGO_FILENAME，EXTRA：可替换）
    /admin/users      账号管理（对应 iam/admin.py 的 CustomUserAdmin）
    /admin/audit      操作审计（Django admin 的 LogEntry，但只记后台写操作）

所有写操作都落一条 audit_logs，和业务改动同一个事务。
"""

from __future__ import annotations

import asyncio
import platform
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Query, Request, status
from sqlalchemy import delete, func, or_, select

from app.api.deps import DbSession, SuperUser
from app.api.v1 import server as server_api
from app.core import request_ttl
from app.core.config import settings
from app.core.i18n import LocalizedError, api_error, api_error_from, label_of, translate
from app.core.password import validate_password
from app.core.security import hash_password
from app.models import (
    AuditLog,
    Job,
    Model,
    Project,
    SystemSetting,
    Task,
    TrainingRun,
    User,
)
from app.models import (
    Request as LongTask,
)
from app.schemas.admin import (
    AdminAuditOut,
    AdminBatchStatus,
    AdminMailTemplateIn,
    AdminMailTemplatePreviewIn,
    AdminPasswordReset,
    AdminSettingsIn,
    AdminTestMail,
    AdminUserCreate,
    AdminUserOut,
    AdminUserUpdate,
)
from app.schemas.common import Page
from app.services import audit, mail_template, mailer, system_settings, task_state

router = APIRouter(prefix="/admin", tags=["admin"])

VERSION = server_api.VERSION


# ---------------------------------------------------------------------------
# 通用
# ---------------------------------------------------------------------------


def _check_password(password: str, min_length: int) -> None:
    try:
        validate_password(password, min_length)
    except (ValueError, LocalizedError) as exc:
        raise api_error_from(status.HTTP_400_BAD_REQUEST, exc) from exc


_GPU_CACHE: dict[str, Any] = {"at": 0.0, "cards": []}
_GPU_TTL = 60.0


def _gpu_info() -> list[dict[str, str]]:
    """nvidia-smi 查显卡；没装 / 没卡 / 超时都按空列表处理。

    结果缓存 60s：``nvidia-smi`` 单次约 0.2s，而显卡信息在概览页只是展示，
    没必要每次刷新都 fork 一次子进程；调用方用 ``asyncio.to_thread`` 包裹，
    避免阻塞事件循环（原实现是同步调用，会卡住同进程的其它请求）。
    """
    now = datetime.now(UTC).timestamp()
    if now - _GPU_CACHE["at"] < _GPU_TTL:
        return _GPU_CACHE["cards"]  # type: ignore[return-value]

    try:
        completed = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.total,driver_version",
                "--format=csv,noheader",
            ],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        _GPU_CACHE["at"], _GPU_CACHE["cards"] = now, []
        return []
    if completed.returncode != 0:
        _GPU_CACHE["at"], _GPU_CACHE["cards"] = now, []
        return []
    cards: list[dict[str, str]] = []
    for line in completed.stdout.strip().splitlines():
        parts = [piece.strip() for piece in line.split(",")]
        if len(parts) >= 3:
            cards.append({"name": parts[0], "memory": parts[1], "driver": parts[2]})
    _GPU_CACHE["at"], _GPU_CACHE["cards"] = now, cards
    return cards


async def _counts(db) -> dict[str, int]:
    """一次查询概览计数。每次提交的训练对应一份数据快照，终态会回收临时导出。"""
    pairs = (
        ("users", User),
        ("projects", Project),
        ("tasks", Task),
        ("jobs", Job),
        ("models", Model),
        ("trainings", TrainingRun),
        ("requests", LongTask),
    )
    columns = []
    for name, model in pairs:
        count = select(func.count()).select_from(model)
        if model is LongTask:
            count = count.where(~request_ttl.expired_condition(datetime.now(UTC)))
        columns.append(count.scalar_subquery().label(name))
    row = (await db.execute(select(*columns))).mappings().one()
    counts = {name: int((row or {}).get(name) or 0) for name, _ in pairs}
    # datasets 表还包含独立导出和未回收的临时记录，训练的帧数和类别快照保存在 run.config。
    counts["datasets"] = counts["trainings"]
    return counts


async def _db_version(db) -> str:
    try:
        raw = str(await db.scalar(select(func.version())))
    except Exception:  # noqa: BLE001 取不到版本不该让整页 500
        return translate("common.unknown")
    return raw.split(",")[0]


# ---------------------------------------------------------------------------
# 概览
# ---------------------------------------------------------------------------

_TASK_NAMES = ("training_watch", "request_cleanup", "export_cache_cleanup", "storage_reclaim", "image_scan", "image_cleanup", "upload_cleanup")


def _background_tasks() -> dict[str, dict]:
    """三个常驻/定时任务的心跳快照。

    抽出来给 ``/overview`` 和 ``/tasks`` 共用：前端概览页每 5 秒轮询的只有这一块，
    没必要连带重查 8 个表的 count 和磁盘用量（``/overview`` 每次都查，比较贵）。
    """
    tasks = task_state.snapshot()
    # 三个循环即使一次都没跑过也要列出来，否则重启后页面上会"少一项"
    for name in _TASK_NAMES:
        tasks.setdefault(name, {})
    # 导出缓存清理是 cron 语义（0 点 / 12 点），把时刻告诉前端，避免误解成"没在跑"
    tasks["export_cache_cleanup"]["schedule"] = translate("admin.cache_cleanup_schedule")
    return tasks


@router.get("/tasks")
async def background_tasks(_: SuperUser) -> dict[str, Any]:
    """后台任务心跳（概览页轮询用，只返回轻量快照）。"""
    return {"tasks": _background_tasks()}


@router.get("/overview")
async def overview(request: Request, db: DbSession, _: SuperUser) -> dict[str, Any]:
    """系统信息 + 后台任务心跳。对应 Django admin 首页的站点信息与 cron 状态。"""
    cfg = await system_settings.load(db)
    data_root = Path(settings.data_root).resolve()
    usage = shutil.disk_usage(str(data_root if data_root.exists() else Path.cwd()))

    tasks = _background_tasks()

    return {
        "version": VERSION,
        "app_name": cfg["site_name"],
        "python": f"{platform.python_version()} ({sys.executable})",
        "platform": platform.platform(),
        "database": await _db_version(db),
        "disk": {
            "total": usage.total,
            "used": usage.used,
            "free": usage.free,
            "data_root": str(data_root),
        },
        "gpu": await asyncio.to_thread(_gpu_info),
        "counts": await _counts(db),
        "tasks": tasks,
        "mail": await mailer.config_state(db),
        "account": {
            "allow_registration": cfg["allow_registration"],
            "email_verification": cfg["email_verification"],
            "password_min_length": cfg["password_min_length"],
        },
    }


# ---------------------------------------------------------------------------
# 运行时配置
# ---------------------------------------------------------------------------


@router.get("/settings")
async def get_settings(db: DbSession, _: SuperUser) -> dict[str, Any]:
    cfg = await system_settings.load(db)
    secrets = {key for key, spec in system_settings.SCHEMA.items() if spec["type"] == "secret"}
    values = {key: ("" if key in secrets else value) for key, value in cfg.items()}
    resolved = mailer.resolve_config(cfg)
    return {
        "values": values,
        # 授权码不回显，只告诉前端「有没有配过」，用于显示"已配置"占位
        "secret_set": {key: bool(cfg[key]) for key in secrets},
        "schema": system_settings.public_schema(),
        # 邮箱域名推断出的实际服务器，前端只读展示（改邮箱地址会跟着变）
        "mail_resolved": {
            "host": resolved["host"],
            "port": resolved["port"],
            "security": resolved["security"],
            "username": resolved["username"],
        },
    }


@router.put("/settings")
async def update_settings(
    payload: AdminSettingsIn,
    request: Request,
    db: DbSession,
    admin: SuperUser,
) -> dict[str, Any]:
    # 组合校验：开了「强制邮箱验证」却发不出邮件，会把新注册的账号全部锁死
    preview = await system_settings.load(db)
    preview.update({key: value for key, value in payload.values.items() if value is not None})
    if preview.get("email_verification") == "mandatory" and not mailer.resolve_config(preview)["configured"]:
        raise api_error(
            status.HTTP_400_BAD_REQUEST,
            "admin.mail_verification_precondition",
        )

    try:
        touched = await system_settings.update(db, payload.values, admin.id)
    except (ValueError, LocalizedError) as exc:
        raise api_error_from(status.HTTP_400_BAD_REQUEST, exc) from exc

    if touched:
        # 只记键名，不记值（里面有 SMTP 密码）
        audit.record(
            db,
            actor=admin,
            action="setting.update",
            target_type="settings",
            target_id=",".join(touched)[:64],
            summary=translate("audit.settings_updated", keys=", ".join(touched)),
            request=request,
        )
    await db.commit()
    return await get_settings(db, admin)


@router.post("/settings/test-mail")
async def test_mail(
    payload: AdminTestMail,
    request: Request,
    db: DbSession,
    admin: SuperUser,
) -> dict[str, str]:
    try:
        await mailer.send_test(db, payload.to, payload.locale)
    except mailer.MailNotConfigured as exc:
        raise api_error_from(status.HTTP_400_BAD_REQUEST, exc) from exc
    except mailer.MailSendError as exc:
        raise api_error(status.HTTP_502_BAD_GATEWAY, "auth.mail_failed", error=exc) from exc

    audit.record(
        db,
        actor=admin,
        action="mail.test",
        target_type="settings",
        target_id="smtp",
        summary=translate("audit.test_mail", to=payload.to),
        request=request,
    )
    await db.commit()
    return {"detail": translate("mail.test_sent", to=payload.to)}


# ---------------------------------------------------------------------------
# 邮件模板
#
# CVAT 的邮件模板是 Django 模板文件（templates/email/*.html），改文案要改代码重新部署。
# 这里落进 system_settings，管理员在后台改完即生效；变量只做 {{var}} 插值，不做逻辑。
# ---------------------------------------------------------------------------


def _template_payload(name: str, cfg: dict[str, Any]) -> dict[str, Any]:
    spec = mail_template.TEMPLATES[name]
    # 每个语言档各自给出当前生效值与出厂默认值，前端按语言页签编辑（§4.9）
    locales: dict[str, Any] = {}
    for locale in mail_template.LOCALES:
        subject, body = mail_template.resolve(cfg, name, locale)
        locales[locale] = {
            "subject": subject,
            "body": body,
            "default_subject": mail_template.default(name, "subject", locale),
            "default_body": mail_template.default(name, "body", locale),
        }
    return {
        "key": name,
        "label": spec["label"],
        "description": spec["description"],
        "variables": spec["variables"],
        "locales": locales,
    }


def _require_template(name: str) -> None:
    if name not in mail_template.TEMPLATES:
        raise api_error(status.HTTP_404_NOT_FOUND, "mail.template_unknown", name=name)


@router.get("/mail-templates")
async def list_mail_templates(db: DbSession, _: SuperUser) -> dict[str, Any]:
    cfg = await system_settings.load(db)
    return {"templates": [_template_payload(name, cfg) for name in mail_template.TEMPLATES]}


@router.put("/mail-templates/{name}")
async def save_mail_template(
    name: str,
    payload: AdminMailTemplateIn,
    request: Request,
    db: DbSession,
    admin: SuperUser,
) -> dict[str, str]:
    _require_template(name)
    subject_key, body_key = mail_template.settings_keys(name, payload.locale)
    try:
        await system_settings.update(
            db,
            {
                subject_key: payload.subject,
                body_key: payload.body,
            },
            admin.id,
        )
    except (ValueError, LocalizedError) as exc:
        raise api_error_from(status.HTTP_400_BAD_REQUEST, exc) from exc

    audit.record(
        db,
        actor=admin,
        action="mail_template.update",
        target_type="mail_template",
        target_id=name,
        summary=translate(
            "audit.mail_template_updated",
            label=label_of(mail_template.TEMPLATES[name]["label"]),
            lang=payload.locale,
        ),
        request=request,
    )
    await db.commit()
    return {"detail": translate("common.saved")}


@router.delete("/mail-templates/{name}")
async def reset_mail_template(
    name: str,
    request: Request,
    db: DbSession,
    admin: SuperUser,
    locale: str | None = None,
) -> dict[str, str]:
    """恢复出厂模板。带 ``locale`` 只重置该语言档，不带则中英两份都重置。"""
    _require_template(name)
    targets = [locale] if locale in mail_template.LOCALES else list(mail_template.LOCALES)
    keys: list[str] = []
    for item in targets:
        subject_key, body_key = mail_template.settings_keys(name, item)
        keys.extend([subject_key, body_key])
    # 删除行而不是写入默认值：以后调整出厂模板时，恢复过默认的站点会自动跟着更新
    await db.execute(
        delete(SystemSetting).where(SystemSetting.key.in_(keys)),
    )
    audit.record(
        db,
        actor=admin,
        action="mail_template.reset",
        target_type="mail_template",
        target_id=name,
        summary=translate(
            "audit.mail_template_reset",
            label=label_of(mail_template.TEMPLATES[name]["label"]),
            locales="/".join(targets),
        ),
        request=request,
    )
    await db.commit()
    return {"detail": translate("common.default_restored")}


@router.post("/mail-templates/{name}/preview")
async def preview_mail_template(
    name: str,
    payload: AdminMailTemplatePreviewIn,
    db: DbSession,
    _: SuperUser,
) -> dict[str, str]:
    _require_template(name)
    cfg = await system_settings.load(db)
    # 用草稿覆盖当前值，便于前端「边改边看」
    if payload.subject is not None:
        cfg[mail_template.settings_keys(name, payload.locale)[0]] = payload.subject
    if payload.body is not None:
        cfg[mail_template.settings_keys(name, payload.locale)[1]] = payload.body

    subject, html = mailer.render_mail(
        cfg,
        name,
        mail_template.sample_variables(
            name,
            cfg.get("site_name") or "Artificial Intelligence Hub",
            cfg.get("site_short_name") or "AIHUB",
        ),
        payload.locale,
    )
    return {"subject": subject, "html": html}


# ---------------------------------------------------------------------------
# 品牌资源
# ---------------------------------------------------------------------------


@router.get("/branding")
async def branding_state(request: Request, _: SuperUser) -> dict[str, Any]:
    """当前用的是自定义图还是出厂图。上传/恢复走 /api/server/logo|favicon。"""
    return {
        "logo_url": server_api._branding_url(request, "logo"),  # noqa: SLF001 同项目内部复用
        "favicon_url": server_api._branding_url(request, "favicon"),  # noqa: SLF001
        "logo_custom": server_api._branding_override("logo") is not None,  # noqa: SLF001
        "favicon_custom": server_api._branding_override("favicon") is not None,  # noqa: SLF001
    }


# ---------------------------------------------------------------------------
# 账号管理
# ---------------------------------------------------------------------------


async def _related_counts(db) -> tuple[dict[int, int], dict[int, int]]:
    """一次查两张表，避免逐用户 count 造成 N+1。"""
    projects = dict(
        (await db.execute(select(Project.owner_id, func.count()).group_by(Project.owner_id))).all()
    )
    tasks = dict(
        (await db.execute(select(Task.owner_id, func.count()).group_by(Task.owner_id))).all()
    )
    return (
        {k: v for k, v in projects.items() if k is not None},
        {k: v for k, v in tasks.items() if k is not None},
    )


@router.get("/users", response_model=Page[AdminUserOut])
async def list_users(
    db: DbSession,
    _: SuperUser,
    search: str = "",
    role: str = "",
    active: str = "",
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
) -> Page[AdminUserOut]:
    stmt = select(User).order_by(User.id)
    if search:
        pattern = f"%{search.strip()}%"
        stmt = stmt.where(or_(User.username.ilike(pattern), User.email.ilike(pattern)))
    if role in ("user", "superuser"):
        stmt = stmt.where(User.role == role)
    if active in ("true", "false"):
        stmt = stmt.where(User.is_active.is_(active == "true"))

    users = list(await db.scalars(stmt))
    total = len(users)
    window = users[(page - 1) * page_size : page * page_size]

    project_counts, task_counts = await _related_counts(db)
    results = [
        AdminUserOut(
            id=user.id,
            username=user.username,
            email=user.email,
            role=user.role,
            is_active=user.is_active,
            is_email_verified=user.is_email_verified,
            created_at=user.created_at,
            project_count=project_counts.get(user.id, 0),
            task_count=task_counts.get(user.id, 0),
        )
        for user in window
    ]
    return Page[AdminUserOut](count=total, results=results)


@router.post("/users", response_model=AdminUserOut, status_code=status.HTTP_201_CREATED)
async def create_user(
    payload: AdminUserCreate,
    request: Request,
    db: DbSession,
    admin: SuperUser,
) -> AdminUserOut:
    cfg = await system_settings.load(db)
    _check_password(payload.password, cfg["password_min_length"])

    if await db.scalar(select(User).where(User.username == payload.username)):
        raise api_error(status.HTTP_409_CONFLICT, "auth.username_taken")
    if payload.email and await db.scalar(select(User).where(User.email == payload.email)):
        raise api_error(status.HTTP_409_CONFLICT, "user.email_taken")

    user = User(
        username=payload.username,
        email=payload.email or None,
        password_hash=hash_password(payload.password),
        role=payload.role,
        # 管理员代建的账号视为可信：不强制对方再走一遍邮箱验证
        is_email_verified=True,
    )
    db.add(user)
    await db.flush()

    audit.record(
        db,
        actor=admin,
        action="user.create",
        target_type="user",
        target_id=user.id,
        summary=translate("audit.user_created", username=user.username, role=payload.role),
        request=request,
    )
    await db.commit()
    await db.refresh(user)
    return AdminUserOut(
        id=user.id,
        username=user.username,
        email=user.email,
        role=user.role,
        is_active=user.is_active,
        is_email_verified=user.is_email_verified,
        created_at=user.created_at,
    )


@router.patch("/users/{user_id}", response_model=AdminUserOut)
async def update_user(
    user_id: int,
    payload: AdminUserUpdate,
    request: Request,
    db: DbSession,
    admin: SuperUser,
) -> AdminUserOut:
    user = await db.get(User, user_id)
    if user is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "user.not_found")

    changes: list[str] = []
    fields = payload.model_fields_set

    if "email" in fields:
        email = (payload.email or "").strip() or None
        if email and email != user.email:
            if await db.scalar(select(User).where(User.email == email, User.id != user.id)):
                raise api_error(status.HTTP_409_CONFLICT, "user.email_taken")
        user.email = email
        changes.append(translate("audit.change_email", value=email or translate("common.empty")))

    if payload.role is not None and payload.role != user.role:
        if user.id == admin.id:
            raise api_error(status.HTTP_400_BAD_REQUEST, "admin.cannot_change_own_role")
        # 只在「把仍是启用状态的最后一个超管」降权时拦截；
        # 已经停用的超管不构成登录入口，因而不占这个名额。
        if user.role == "superuser" and user.is_active and await _superuser_count(db) <= 1:
            raise api_error(status.HTTP_400_BAD_REQUEST, "admin.last_admin")
        user.role = payload.role
        changes.append(translate("audit.change_role", value=payload.role))

    if payload.is_active is not None and payload.is_active != user.is_active:
        if user.id == admin.id:
            raise api_error(status.HTTP_400_BAD_REQUEST, "admin.cannot_disable_self")
        user.is_active = payload.is_active
        changes.append(translate("audit.change_enabled" if payload.is_active else "audit.change_disabled"))

    if payload.is_email_verified is not None and payload.is_email_verified != user.is_email_verified:
        user.is_email_verified = payload.is_email_verified
        changes.append(
            translate("audit.change_email_verified" if payload.is_email_verified else "audit.change_email_unverified")
        )

    if changes:
        audit.record(
            db,
            actor=admin,
            action="user.update",
            target_type="user",
            target_id=user.id,
            summary=translate(
                "audit.user_changes",
                username=user.username,
                changes=translate("common.item_separator").join(changes),
            ),
            request=request,
        )
    await db.commit()
    await db.refresh(user)

    project_counts, task_counts = await _related_counts(db)
    return AdminUserOut(
        id=user.id,
        username=user.username,
        email=user.email,
        role=user.role,
        is_active=user.is_active,
        is_email_verified=user.is_email_verified,
        created_at=user.created_at,
        project_count=project_counts.get(user.id, 0),
        task_count=task_counts.get(user.id, 0),
    )


async def _superuser_count(db) -> int:
    return int(
        await db.scalar(
            select(func.count()).select_from(User).where(User.role == "superuser", User.is_active.is_(True))
        )
        or 0
    )


@router.post("/users/{user_id}/password", status_code=status.HTTP_204_NO_CONTENT)
async def reset_password(
    user_id: int,
    payload: AdminPasswordReset,
    request: Request,
    db: DbSession,
    admin: SuperUser,
) -> None:
    cfg = await system_settings.load(db)
    _check_password(payload.password, cfg["password_min_length"])

    user = await db.get(User, user_id)
    if user is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "user.not_found")

    user.password_hash = hash_password(payload.password)
    audit.record(
        db,
        actor=admin,
        action="user.password",
        target_type="user",
        target_id=user.id,
        summary=translate("audit.password_reset", username=user.username),
        request=request,
    )
    await db.commit()


@router.post("/users/batch-status")
async def batch_status(
    payload: AdminBatchStatus,
    request: Request,
    db: DbSession,
    admin: SuperUser,
) -> dict[str, Any]:
    if not payload.ids:
        return {"updated": 0}

    users = list(await db.scalars(select(User).where(User.id.in_(payload.ids))))
    skipped: list[str] = []
    updated: list[str] = []
    # 未提交前 DB 里的计数不会变，所以本地维护一份，保证「至少留一个启用的超管」
    active_supers = await _superuser_count(db)
    for user in users:
        if user.id == admin.id:
            skipped.append(user.username)
            continue
        if not payload.is_active and user.role == "superuser" and user.is_active:
            if active_supers <= 1:
                skipped.append(user.username)
                continue
            active_supers -= 1
        user.is_active = payload.is_active
        updated.append(user.username)

    if updated:
        audit.record(
            db,
            actor=admin,
            action="user.batch_status",
            target_type="user",
            target_id=",".join(str(i) for i in payload.ids)[:64],
            summary=translate(
                "audit.users_batch_status",
                action=translate("common.enabled" if payload.is_active else "common.disabled"),
                users=", ".join(updated),
            ),
            request=request,
        )
    await db.commit()
    return {"updated": len(updated), "skipped": skipped}


@router.delete("/users/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_user(
    user_id: int,
    request: Request,
    db: DbSession,
    admin: SuperUser,
) -> None:
    user = await db.get(User, user_id)
    if user is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "user.not_found")
    if user.id == admin.id:
        raise api_error(status.HTTP_400_BAD_REQUEST, "admin.cannot_delete_self")
    if user.role == "superuser" and user.is_active and await _superuser_count(db) <= 1:
        raise api_error(status.HTTP_400_BAD_REQUEST, "admin.last_admin")

    # 外键是 ondelete="SET NULL"（project.py:38），删人不会连带删任务，
    # 但对方名下的项目/任务会变成"无主"。这里把数量写进审计，事后可追溯。
    project_counts, task_counts = await _related_counts(db)
    audit.record(
        db,
        actor=admin,
        action="user.delete",
        target_type="user",
        target_id=user.id,
        summary=translate(
            "audit.user_deleted",
            username=user.username,
            projects=project_counts.get(user.id, 0),
            tasks=task_counts.get(user.id, 0),
        ),
        request=request,
    )
    await db.delete(user)
    await db.commit()


# ---------------------------------------------------------------------------
# 审计日志
# ---------------------------------------------------------------------------


@router.get("/audit", response_model=Page[AdminAuditOut])
async def audit_logs(
    db: DbSession,
    _: SuperUser,
    search: str = "",
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=30, ge=1, le=200),
) -> Page[AdminAuditOut]:
    stmt = select(AuditLog).order_by(AuditLog.id.desc())
    if search:
        pattern = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                AuditLog.actor_username.ilike(pattern),
                AuditLog.action.ilike(pattern),
                AuditLog.summary.ilike(pattern),
            )
        )
    total = int(
        await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    )
    rows = list(await db.scalars(stmt.offset((page - 1) * page_size).limit(page_size)))
    return Page[AdminAuditOut](
        count=total,
        results=[
            AdminAuditOut(
                id=row.id,
                actor_username=row.actor_username,
                action=row.action,
                target_type=row.target_type,
                target_id=row.target_id,
                summary=row.summary,
                ip=row.ip,
                created_at=row.created_at,
            )
            for row in rows
        ],
    )
