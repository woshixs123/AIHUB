"""CVAT 契约兼容端点（server / schema / 用户协议 / 组织 / 长任务 / lambda）。

前端 cvat-ui 的启动链路严格按 CVAT 的 OpenAPI 约定请求下列端点，缺任何一个都会
停在「无法连接到服务器」或初始化卡住：

    server/health → auth/me → user-agreements → schema
    → server/about → organizations → server/annotation/formats
    → requests → lambda/functions → invitations → server/plugins

实现依据：cvat-src（cvat-ai/cvat @ e13066f）的
cvat/apps/engine/views.py:ServerViewSet、cvat/apps/iam/urls.py、
cvat/apps/organizations/urls.py、cvat/apps/lambda_manager/urls.py。
只做 AIHUB 需要的子集：组织/邀请/共识等按空分页桩返回，不做多租户。
"""

from __future__ import annotations

from datetime import UTC, datetime
from hashlib import sha1
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, File, Query, Request, Response, UploadFile, status
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy import func, select
from starlette.concurrency import run_in_threadpool

from app.api.deps import CurrentUser, DbSession, SuperUser
from app.core import request_ttl
from app.core.config import settings
from app.core.i18n import api_error, translate
from app.models import Request as LongTask
from app.models import User
from app.schemas.server import AboutOut, PluginsOut
from app.services import audit, changelog, system_settings, yolo
from app.services import share as share_service
from app.services.workers import lock
from app.services.yolo import FORMAT_EXT

router = APIRouter(tags=["cvat-compat"])

# 对外暴露的是 AIHUB 自己的版本号（关于弹窗「服务器版本」、后台概览都读它）。
# 上游 CVAT 的版本只在注释里标注对照基线（2.84.1-alpha @ e13066f），不对外显示 ——
# 之前这里写 2.64.0 是为了对齐移植基线，但界面上会误导成「这是 CVAT 2.64.0」。
VERSION = "0.1.0beta"


def _page(results: list[Any], total: int | None = None) -> dict[str, Any]:
    """DRF 分页结构；数据量小，一次返回全部，next 恒为 None。"""
    return {
        "count": len(results) if total is None else total,
        "next": None,
        "previous": None,
        "results": results,
    }


# ---------------------------------------------------------------------------
# server
# ---------------------------------------------------------------------------


@router.get("/server/health/", include_in_schema=False)
@router.get("/server/health", include_in_schema=False)
async def health() -> dict[str, str]:
    """对齐 health_check 插件；前端只判断 2xx，不解析内容。"""
    return {"status": "ok"}


@router.get("/server/about", response_model=AboutOut)
async def about(request: Request, db: DbSession) -> AboutOut:
    # 对应 CVAT ServerViewSet: request.build_absolute_uri(storages["staticfiles"].url(LOGO_FILENAME))
    # 即 http://<host>/static/logo.svg，前端 <img src> 直接加载（见 main.py 的 /static 挂载）。
    # 有管理后台上传的覆盖文件时改用 /branding/...，见本文件「品牌资源」段。
    #
    # 站点名称在 CVAT 里是硬编码（views.py::about），这里改为读运行时配置，后台改完立刻生效。
    # 副标题/描述则相反：它们是给人读的散文，配置单值无法随界面语言切换，
    # 所以改成按请求语言取固定译文（与前端 locales/zh.json 同一份文案）。
    # 字段本身保留 —— AboutOut 是上游契约，前端启动链路会读。
    cfg = await system_settings.load(db)
    return AboutOut(
        name=cfg["site_name"],
        description=translate("site.description"),
        version=VERSION,
        logo_url=_branding_url(request, "logo"),
        subtitle=translate("site.subtitle"),
    )


def _license_file() -> Path | None:
    """在仓库根（开发态）或镜像内 /app/license（生产）找到许可证原文。

    从本文件逐级向上找 `license/LICENSE.md`：开发态命中仓库根，
    容器里 `COPY license/ /app/license/` 命中 `/app`，两边同一份文件，
    避免把许可全文再抄一遍到前端常量里。
    """
    for base in Path(__file__).resolve().parents:
        candidate = base / "license" / "LICENSE.md"
        if candidate.is_file():
            return candidate
    return None


@router.get("/server/license/", include_in_schema=False)
@router.get("/server/license", include_in_schema=False)
async def license_text() -> Response:
    """许可证全文（关于弹窗「MIT 许可证」链接的落点）。

    用 text/plain 而不是 FileResponse：md 的 media type 会让浏览器直接下载，
    这里希望新标签页里能读，所以按纯文本返回原文。
    """
    path = _license_file()
    if path is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "license.missing")

    def documents():
        files = [path, path.parent / "ACKNOWLEDGEMENTS.md", path.parent / "THIRD_PARTY_NOTICES.md"]
        files.extend(sorted((path.parent / "licenses").glob("*.txt")))
        for document in files:
            if document.is_file():
                if document != path:
                    yield f"\n\n{'=' * 72}\n{document.name}\n\n".encode()
                with document.open("rb") as stream:
                    while chunk := stream.read(65536):
                        yield chunk

    return StreamingResponse(documents(), media_type="text/plain")


@router.get("/server/changelog", include_in_schema=False)
def changelog_page(
    request: Request, page: int = Query(1, ge=1), page_size: int = Query(10, ge=1, le=10)
) -> Response:
    path = next(
        (
            parent / "changelog" / "CHANGELOG.md"
            for parent in Path(__file__).resolve().parents
            if (parent / "changelog" / "CHANGELOG.md").is_file()
        ),
        None,
    )
    if path is None:
        raise api_error(404, "changelog.missing")
    return changelog.read_page(path, request, page, page_size)


@router.get("/server/changelog/reports/{name}", include_in_schema=False)
def changelog_report(name: str) -> Response:
    if name in {"0.0.10beta-validation.md", "0.0.11beta-validation.md"}:
        for parent in Path(__file__).resolve().parents:
            report = parent / "changelog" / name
            if report.is_file():
                return FileResponse(report, media_type="text/plain")
    raise api_error(404, "changelog.missing")


# ---------------------------------------------------------------------------
# 品牌资源（logo / favicon）
#
# CVAT 的现状：logo 是 STATIC_ROOT 下的固定文件（LOGO_FILENAME），about 返回它的绝对地址；
# 站点图标是前端构建产物里的 favicon.ico，没有运行时替换的概念。
#
# AIHUB 需要「管理后台可替换」的入口（后台页面尚未实现，先把接口留出来），
# 在不改动 about 契约的前提下做两点兼容适配：
#   1. 覆盖文件写 data/branding/，打包默认值仍在 app/static/，解析顺序「覆盖 → 默认」，
#      删除覆盖即恢复出厂；
#   2. 静态 URL 追加 ?v=<内容 sha1 前 8 位>，等价 CVAT 生产环境
#      ManifestStaticFilesStorage 给静态文件名加内容哈希的做法 —— 换图后 URL 变，
#      浏览器不会继续用旧缓存。
# ---------------------------------------------------------------------------

BRANDING_SUFFIXES: dict[str, tuple[str, ...]] = {
    "logo": (".svg", ".png"),
    "favicon": (".svg", ".png", ".ico"),
}
_BRANDING_MEDIA = {
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
}
MAX_BRANDING_BYTES = 2 * 1024 * 1024


def _branding_override(kind: str) -> Path | None:
    """管理后台上传的覆盖文件（同一种资源只留一个后缀）。"""
    root = Path(settings.branding_root)
    for suffix in BRANDING_SUFFIXES[kind]:
        path = root / f"{kind}{suffix}"
        if path.is_file():
            return path
    return None


def _resolved_branding(kind: str) -> tuple[Path, str]:
    """返回 (文件路径, 挂载点)。覆盖优先，否则回落 app/static 里的打包默认值。"""
    override = _branding_override(kind)
    if override is not None:
        return override, "branding"
    filename = settings.logo_filename if kind == "logo" else settings.favicon_filename
    return Path(settings.static_root) / filename, "static"


def _branding_url(request: Request, kind: str) -> str:
    """绝对地址 + 内容哈希，对应 build_absolute_uri(staticfiles.url(...)) 的语义。"""
    path, mount = _resolved_branding(kind)
    digest = sha1(path.read_bytes()).hexdigest()[:8] if path.is_file() else "missing"
    base = str(request.base_url).rstrip("/")
    return f"{base}/{mount}/{path.name}?v={digest}"


async def _store_branding(kind: str, file: UploadFile) -> None:
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in BRANDING_SUFFIXES[kind]:
        raise api_error(
            status.HTTP_400_BAD_REQUEST,
            "branding.suffix",
            kind=kind,
            allowed=", ".join(BRANDING_SUFFIXES[kind]),
            suffix=suffix or translate("common.no_suffix"),
        )
    data = await file.read()
    if not data:
        raise api_error(status.HTTP_400_BAD_REQUEST, "branding.empty", kind=kind)
    if len(data) > MAX_BRANDING_BYTES:
        raise api_error(status.HTTP_400_BAD_REQUEST, "branding.too_large", kind=kind)
    if suffix == ".svg" and b"<svg" not in data.lower():
        raise api_error(status.HTTP_400_BAD_REQUEST, "branding.invalid_svg")

    root = Path(settings.branding_root)
    root.mkdir(parents=True, exist_ok=True)
    name = f"{kind}{suffix}"
    (root / name).write_bytes(data)
    # 换格式时清掉旧文件，避免 logo.svg 与 logo.png 同时存在、命中顺序不确定
    for old in root.glob(f"{kind}.*"):
        if old.name != name:
            old.unlink(missing_ok=True)


def _clear_branding(kind: str) -> None:
    root = Path(settings.branding_root)
    for old in root.glob(f"{kind}.*"):
        old.unlink(missing_ok=True)


@router.get("/server/favicon", include_in_schema=False)
async def favicon() -> FileResponse:
    """站点图标（浏览器标签页）。

    CVAT 由前端构建产物的 favicon.ico 提供，换图要重新构建；这里改成后端解析，
    管理后台上传后立即生效。index.html 里写的是固定路径，所以加 no-store，
    避免浏览器把旧图标缓存几天。
    """
    path, _ = _resolved_branding("favicon")
    if not path.is_file():
        raise api_error(status.HTTP_404_NOT_FOUND, "branding.favicon_not_found")
    return FileResponse(
        path,
        media_type=_BRANDING_MEDIA.get(path.suffix.lower(), "application/octet-stream"),
        headers={"Cache-Control": "no-store"},
    )


@router.put("/server/logo")
async def set_logo(
    request: Request,
    admin: SuperUser,
    db: DbSession,
    file: Annotated[UploadFile, File()],
) -> dict[str, str]:
    """管理后台替换站点 logo（仅 superuser）。返回替换后的绝对地址。"""
    await _store_branding("logo", file)
    audit.record(
        db,
        actor=admin,
        action="branding.update",
        target_type="branding",
        target_id="logo",
        summary=translate(
            "audit.branding_replaced",
            kind=translate("branding.kind.logo"),
            filename=file.filename,
        ),
        request=request,
    )
    await db.commit()
    return {"logo_url": _branding_url(request, "logo")}


@router.delete("/server/logo", status_code=status.HTTP_204_NO_CONTENT)
async def reset_logo(request: Request, admin: SuperUser, db: DbSession) -> None:
    """删除覆盖，恢复 app/static 里的出厂 logo。"""
    _clear_branding("logo")
    audit.record(
        db,
        actor=admin,
        action="branding.reset",
        target_type="branding",
        target_id="logo",
        summary=translate("audit.branding_reset", kind=translate("branding.kind.logo")),
        request=request,
    )
    await db.commit()


@router.put("/server/favicon")
async def set_favicon(
    request: Request,
    admin: SuperUser,
    db: DbSession,
    file: Annotated[UploadFile, File()],
) -> dict[str, str]:
    """管理后台替换站点图标（仅 superuser）。"""
    await _store_branding("favicon", file)
    audit.record(
        db,
        actor=admin,
        action="branding.update",
        target_type="branding",
        target_id="favicon",
        summary=translate(
            "audit.branding_replaced",
            kind=translate("branding.kind.favicon"),
            filename=file.filename,
        ),
        request=request,
    )
    await db.commit()
    return {"favicon_url": _branding_url(request, "favicon")}


@router.delete("/server/favicon", status_code=status.HTTP_204_NO_CONTENT)
async def reset_favicon(request: Request, admin: SuperUser, db: DbSession) -> None:
    """删除覆盖，恢复 app/static 里的出厂图标。"""
    _clear_branding("favicon")
    audit.record(
        db,
        actor=admin,
        action="branding.reset",
        target_type="branding",
        target_id="favicon",
        summary=translate("audit.branding_reset", kind=translate("branding.kind.favicon")),
        request=request,
    )
    await db.commit()


@router.get("/server/annotation/formats")
async def annotation_formats() -> dict[str, list]:
    """数据集导入导出格式：只保留 YOLO 家族（AIHUB 专注 YOLO 检测/分割/旋转框）。

    字段对齐 SerializedAnnotationImporter：name 是给用户看的格式名（也是接口
    format 参数的值），ext 是文件扩展名（导入时按它校验上传文件）。

    导出列三种（见 services/yolo.py::FORMATS）。**刻意不列**上游的
    Detection Track / Pose / Classification：我们没有 track、没有骨架标签、
    也没有图级分类目录，导出来的是语义错的标签。
    导入与导出共享格式清单，四点分割与旋转框由用户选择的格式区分。
    """
    exporters = [
        {
            "name": item.name,
            "ext": FORMAT_EXT,
            "version": "1.0",
            "enabled": True,
            "dimension": "2d",
            "display_name": item.display_name,
            "description": translate(item.description_key),
        }
        for item in yolo.FORMATS
    ]
    return {"importers": exporters, "exporters": exporters}


@router.get("/server/plugins", response_model=PluginsOut)
async def plugins() -> PluginsOut:
    # MODELS 控制「模型」入口与自动标注面板，接上推理服务（P5）后再打开
    return PluginsOut(ANALYTICS=False, MODELS=False)


@router.get("/server/share")
async def share(directory: str = "/", search: str = "") -> list:
    """共享目录浏览（对齐 CVAT ServerViewSet.share）。

    建任务页的「共享目录」页签靠它渲染文件树；目录由 SHARE_ROOT 指定，
    路径越界 / 目录不存在一律返回空列表（前端表现为空目录，不报错）。
    """
    return share_service.list_entries(directory, search)


@router.get("/schema/", include_in_schema=False)
async def api_schema(request: Request) -> dict[str, Any]:
    """drf-spectacular 的 api/schema/ 等价物；前端只需 paths 来判断能力。"""
    return request.app.openapi()


# ---------------------------------------------------------------------------
# 用户协议 / 组织 / 邀请（AIHUB 不做多租户，全部空桩）
# ---------------------------------------------------------------------------


@router.get("/user-agreements", include_in_schema=False)
async def user_agreements() -> list:
    return []


@router.get("/organizations")
async def organizations() -> dict[str, Any]:
    return _page([])


@router.get("/organizations/{org_id}")
async def organization_detail(org_id: int) -> dict[str, Any]:
    raise api_error(status.HTTP_404_NOT_FOUND, "organization.not_found")


@router.get("/invitations")
async def invitations() -> dict[str, Any]:
    return _page([])


@router.post("/invitations/{key}/accept", status_code=status.HTTP_204_NO_CONTENT)
async def accept_invitation(key: str) -> None:
    raise api_error(status.HTTP_404_NOT_FOUND, "invitation.not_found")


@router.post("/invitations/{key}/decline", status_code=status.HTTP_204_NO_CONTENT)
async def decline_invitation(key: str) -> None:
    raise api_error(status.HTTP_404_NOT_FOUND, "invitation.not_found")


@router.get("/consensus/merges")
async def consensus_merges() -> dict[str, Any]:
    return _page([])


# ---------------------------------------------------------------------------
# 长任务（requests）：真实读库，供导入/导出/训练/自动标注轮询进度
# ---------------------------------------------------------------------------


def _request_to_json(item: LongTask, owner: User | None) -> dict[str, Any]:
    """把扁平的 requests 行映射成前端 SerializedRequest（含嵌套 operation）。

    注意 `owner` 不能省：cvat-core 的 Request 构造里会 `new User(initialData.owner)`，
    owner 为 undefined 时 `'id' in undefined` 会直接抛 TypeError。
    """
    target_key = f"{item.target_type}_id"
    # CVAT 在序列化时现算 expiry_date（ended_at + job 的 result_ttl / failure_ttl）
    expiry_date = request_ttl.get_expiry_date(item.action, item.status, item.ended_at)
    return {
        "id": str(item.id),
        "message": item.message or "",
        "status": item.status,
        "cancel_requested": bool(item.cancel_requested_at),
        "operation": {
            "target": item.target_type,
            "type": item.action,
            "format": item.subresource,
            target_key: item.target_id,
            "job_id": item.target_id if item.target_type == "job" else None,
            "task_id": item.target_id if item.target_type == "task" else None,
            "project_id": item.target_id if item.target_type == "project" else None,
            "function_id": None,
            "lightweight": None,
        },
        "owner": {
            "id": owner.id if owner else None,
            "username": owner.username if owner else "",
            "first_name": "",
            "last_name": "",
            "email": owner.email if owner else "",
        },
        "progress": item.progress,
        # cvat-core 的 Request 读的是 result_url（见 aihub-core/src/request.ts），
        # 不是 url。这里必须用 result_url，否则请求页的「下载」按钮不会出现。
        # CVAT 的 RequestSerializer.to_representation 只给 export 请求下发 result_url。
        "result_url": (
            f"{settings.api_prefix}/requests/{item.id}/download"
            if item.action == request_ttl.EXPORT and item.output_path
            else None
        ),
        "result_id": None,
        "created_date": item.created_at.isoformat(),
        "started_date": item.started_at.isoformat() if item.started_at else None,
        "finished_date": item.ended_at.isoformat() if item.ended_at else None,
        "expiry_date": expiry_date.isoformat() if expiry_date else None,
    }


@router.get("/requests")
async def list_requests(db: DbSession, user: CurrentUser, page:int=1,page_size:int|None=None,action:str|None=None,status:str|None=None,target_type:str|None=None,active_only:bool=False) -> dict[str, Any]:
    stmt = select(LongTask).where(~request_ttl.expired_condition(datetime.now(UTC)))
    if user.role != "superuser":
        stmt = stmt.where(LongTask.owner_id == user.id)

    if active_only:
        stmt=stmt.where(LongTask.status.in_(("queued","started")))
    for column,value in ((LongTask.action,action),(LongTask.status,status),(LongTask.target_type,target_type)):
        if value:
            stmt=stmt.where(column==value)
    total=None
    if page_size is not None:
        size=max(1,min(page_size,1000))
        total=await db.scalar(select(func.count()).select_from(stmt.subquery()))
        stmt=stmt.offset(max(0,page-1)*size).limit(size)
    rows = list(await db.scalars(stmt.order_by(LongTask.id.desc())))

    owner_ids = {r.owner_id for r in rows if r.owner_id}
    owners: dict[int, User] = {}
    if owner_ids:
        found = await db.scalars(select(User).where(User.id.in_(owner_ids)))
        owners = {u.id: u for u in found}

    return _page([_request_to_json(r, owners.get(r.owner_id)) for r in rows], total if total is not None else len(rows))


@router.get("/requests/{request_id}")
async def get_request(request_id: int, db: DbSession, user: CurrentUser) -> dict[str, Any]:
    item = await db.get(LongTask, request_id)
    if item is None or (user.role != "superuser" and item.owner_id != user.id):
        raise api_error(status.HTTP_404_NOT_FOUND, "request.not_found")
    if request_ttl.is_expired(item.action, item.status, item.ended_at):
        # CVAT 里过期 job 已从 Redis 删除，fetch 不到 → 404
        raise api_error(status.HTTP_404_NOT_FOUND, "request.expired")
    owner = await db.get(User, item.owner_id) if item.owner_id else None
    return _request_to_json(item, owner)


@router.get("/requests/{request_id}/download", include_in_schema=False)
async def download_request_result(
    request_id: int, db: DbSession, user: CurrentUser
) -> FileResponse:
    """下载导出产物（数据集 zip）。

    requests 页的下载按钮是原生 `<a href>`，不带 Authorization 头，
    所以这里同时接受 cookie / ?token= 两种凭据（见 deps.get_current_user）。
    """
    item = await db.get(LongTask, request_id)
    if item is None or (user.role != "superuser" and item.owner_id != user.id):
        raise api_error(status.HTTP_404_NOT_FOUND, "request.not_found")
    if request_ttl.is_expired(item.action, item.status, item.ended_at):
        raise api_error(status.HTTP_404_NOT_FOUND, "request.expired_cleaned")
    if not item.output_path:
        raise api_error(status.HTTP_404_NOT_FOUND, "request.no_artifact")

    path = Path(item.output_path)
    if not await lock(db,f"zip:{path.name}",shared=True) or not await run_in_threadpool(path.is_file):
        raise api_error(status.HTTP_404_NOT_FOUND, "request.artifact_missing")
    return FileResponse(path, filename=item.download_name or path.name, media_type="application/zip")


@router.post("/requests/{request_id}/cancel", status_code=status.HTTP_204_NO_CONTENT)
async def cancel_request(request_id: int, db: DbSession, user: CurrentUser) -> None:
    item = await db.get(LongTask, request_id)
    if item is None or (user.role != "superuser" and item.owner_id != user.id):
        raise api_error(status.HTTP_404_NOT_FOUND, "request.not_found")
    if item.action == "autoannotate":
        from app.services import inference

        return await inference.cancel(db, user, request_id)
    if request_ttl.is_expired(item.action, item.status, item.ended_at):
        raise api_error(status.HTTP_404_NOT_FOUND, "request.expired")
    if item.status == "queued":
        await db.delete(item)
        await db.commit()
    elif item.status == "started":
        item.status = "failed"
        item.ended_at = datetime.now(UTC)
        item.message = f"{item.message}\n{translate('request.cancelled')}".strip()
        await db.commit()


# ---------------------------------------------------------------------------
# lambda（CVAT 的 Nuclio 函数接口）：AIHUB 用内置推理服务替代，先返回空
#
# 两个必须精确匹配的细节（都与 cvat-core 的实现耦合）：
#   1. cvat-core 的 getLambdaFunctions() 先发 HEAD 做可用性探测，只接受 200/404；
#      HEAD 未注册时 FastAPI 返回 405，探测失败会抛 "Method Not Allowed"
#      并打断模型页初始化，所以这里显式补一个 HEAD。
#   2. lambda.requests() 返回值会直接 .filter()，因此必须是数组，不能是分页对象。
# ---------------------------------------------------------------------------


@router.get("/lambda/functions")
async def lambda_functions() -> list:
    return []


@router.head("/lambda/functions", include_in_schema=False)
async def lambda_functions_probe() -> Response:
    return Response(status_code=status.HTTP_200_OK)


@router.get("/lambda/requests")
async def lambda_requests() -> list:
    return []


# ---------------------------------------------------------------------------
# validation layout（GT 池）：AIHUB 不做质量校验工作流（见 issues.py 的说明）。
# 返回 {} 时 cvat-core 会得到 null（见 Job.validationLayout 实现），行为与「未配置」一致。
# ---------------------------------------------------------------------------


@router.get("/jobs/{job_id}/validation_layout")
async def job_validation_layout(job_id: int) -> dict[str, Any]:
    return {}


@router.get("/tasks/{task_id}/validation_layout")
async def task_validation_layout(task_id: int) -> dict[str, Any]:
    return {}


# ---------------------------------------------------------------------------
# 事件上报 / API token：前端会调，收下即可
# ---------------------------------------------------------------------------


@router.post("/events", status_code=status.HTTP_201_CREATED)
async def collect_events(payload: dict | None = None) -> dict[str, Any]:
    return {"status": "ok"}


@router.get("/auth/access_tokens")
async def list_access_tokens() -> dict[str, Any]:
    return _page([])
