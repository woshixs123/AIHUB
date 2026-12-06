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
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import FileResponse
from sqlalchemy import select

from app.api.deps import CurrentUser, DbSession
from app.core import request_ttl
from app.core.config import settings
from app.models import Request as LongTask
from app.models import User
from app.schemas.server import AboutOut, PluginsOut
from app.services import share as share_service
from app.services.yolo import FORMAT_EXT, FORMAT_NAME

router = APIRouter(tags=["cvat-compat"])

# 前端 header 直接把它塞进 <img src>，用 data URI 免去静态文件依赖
_LOGO_SVG = (
    "%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E"
    "%3Crect width='32' height='32' rx='7' fill='%231E63D8'/%3E"
    "%3Cpath d='M9 25L16 7L23 25H19.6L16 14.4L12.4 25H9Z' fill='%23fff'/%3E%3C/svg%3E"
)
LOGO_URL = f"data:image/svg+xml,{_LOGO_SVG}"

VERSION = "2.64.0"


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
async def about() -> AboutOut:
    return AboutOut(
        name="AIHUB",
        description=(
            "AIHUB 是面向 YOLO 的图片标注与训练一体化平台，标注工作台移植自 CVAT"
            "（MIT License），新增数据集导出、模型训练与自动标注闭环。"
        ),
        version=VERSION,
        logo_url=LOGO_URL,
        subtitle="图片标注 · YOLO 训练 · 自动标注",
    )


@router.get("/server/annotation/formats")
async def annotation_formats() -> dict[str, list]:
    """数据集导入导出格式：只保留 YOLO（AIHUB 专注 YOLO 检测/分割）。

    字段对齐 SerializedAnnotationImporter：name 是给用户看的格式名（也是接口
    format 参数的值），ext 是文件扩展名（导入时按它校验上传文件）。
    """
    yolo = {
        "name": FORMAT_NAME,
        "ext": FORMAT_EXT,
        "version": "1.1",
        "enabled": True,
        "dimension": "2d",
        "display_name": "YOLO",
        "description": "YOLO 检测数据集（labels/*.txt + data.yaml）",
    }
    return {"importers": [yolo], "exporters": [yolo]}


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
    raise HTTPException(status.HTTP_404_NOT_FOUND, "组织不存在")


@router.get("/invitations")
async def invitations() -> dict[str, Any]:
    return _page([])


@router.post("/invitations/{key}/accept", status_code=status.HTTP_204_NO_CONTENT)
async def accept_invitation(key: str) -> None:
    raise HTTPException(status.HTTP_404_NOT_FOUND, "邀请不存在")


@router.post("/invitations/{key}/decline", status_code=status.HTTP_204_NO_CONTENT)
async def decline_invitation(key: str) -> None:
    raise HTTPException(status.HTTP_404_NOT_FOUND, "邀请不存在")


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
async def list_requests(db: DbSession, user: CurrentUser) -> dict[str, Any]:
    stmt = select(LongTask)
    if user.role != "superuser":
        stmt = stmt.where(LongTask.owner_id == user.id)

    rows = list(await db.scalars(stmt.order_by(LongTask.id.desc())))

    # 对齐 CVAT：job 过了 TTL 就被 Redis 删掉，列表里查不到。
    # 这里在读取时按同一份 expiry_date 规则过滤（行本身由后台清理任务删除）。
    now = datetime.now(UTC)
    rows = [
        r for r in rows if not request_ttl.is_expired(r.action, r.status, r.ended_at, now)
    ]

    owner_ids = {r.owner_id for r in rows if r.owner_id}
    owners: dict[int, User] = {}
    if owner_ids:
        found = await db.scalars(select(User).where(User.id.in_(owner_ids)))
        owners = {u.id: u for u in found}

    return _page([_request_to_json(r, owners.get(r.owner_id)) for r in rows], len(rows))


@router.get("/requests/{request_id}")
async def get_request(request_id: int, db: DbSession, user: CurrentUser) -> dict[str, Any]:
    item = await db.get(LongTask, request_id)
    if item is None or (user.role != "superuser" and item.owner_id != user.id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "请求不存在")
    if request_ttl.is_expired(item.action, item.status, item.ended_at):
        # CVAT 里过期 job 已从 Redis 删除，fetch 不到 → 404
        raise HTTPException(status.HTTP_404_NOT_FOUND, "请求已过期")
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
        raise HTTPException(status.HTTP_404_NOT_FOUND, "请求不存在")
    if request_ttl.is_expired(item.action, item.status, item.ended_at):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "请求已过期，产物已清理")
    if not item.output_path:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "该请求没有可下载的产物")

    path = Path(item.output_path)
    if not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "产物文件已不存在，请重新导出")
    return FileResponse(path, filename=path.name, media_type="application/zip")


@router.post("/requests/{request_id}/cancel", status_code=status.HTTP_204_NO_CONTENT)
async def cancel_request(request_id: int, db: DbSession, user: CurrentUser) -> None:
    item = await db.get(LongTask, request_id)
    if item is None or (user.role != "superuser" and item.owner_id != user.id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "请求不存在")
    if item.status in ("queued", "started"):
        item.status = "failed"
        item.message = f"{item.message}\n已取消".strip()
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
