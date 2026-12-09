"""任务 / 项目的备份导出与还原端点。

移植自 ``cvat/apps/engine/mixins.py::BackupMixin`` 与 ``views.py`` 里的对应 action：

===========================  ==================================================
上游 URL                    本文件端点
===========================  ==================================================
``POST /api/tasks/{id}/backup/export``      ``export_task_backup``
``GET  /api/tasks/{id}/backup/download``    ``download_task_backup``
``POST /api/projects/{id}/backup/export``   ``export_project_backup``
``GET  /api/projects/{id}/backup/download`` ``download_project_backup``
``POST /api/tasks/backup``                  ``import_task_backup``
``POST /api/projects/backup``               ``import_project_backup``
``PATCH/HEAD /api/tasks/backup/{file_id}``  ``append_*_backup_chunk``（tus）
===========================  ==================================================

上传协议与上游一致（``UploadMixin``）：
``Upload-Start`` → ``Upload-Length`` + TUS PATCH 分块 → ``Upload-Finish``。
前端 ``cvat-core`` 的 ``importBackup`` 就是「Upload-Start → tus 分块 → Upload-Finish」
三步，其中 tus 的创建响应必须带 ``Location``，分块响应必须带 ``Upload-Offset``。
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, Request, Response, status
from fastapi.responses import FileResponse

from app.api.deps import CurrentUser, DbSession
from app.core.config import settings
from app.core.i18n import api_error, api_error_from, translate
from app.models import Request as LongTask
from app.services import backup
from app.services.access import get_visible_project, get_visible_task

router = APIRouter(tags=["backup"])

# 分块上传的暂存目录：{data_root}/tmp/backups/user{id}/{file_id}.bin
TUS_ROOT = Path(settings.data_root) / "tmp" / "backups"

# 与上游 _base_tus_headers 的必需项对齐（同源部署用不到 CORS 那几条）
_TUS_HEADERS = {"Tus-Resumable": "1.0.0", "Tus-Version": "1.0.0", "Cache-Control": "no-store"}


def _safe_filename(name: str) -> str:
    """上传文件名只取 basename 并过滤 Windows 非法字符，避免路径穿越。"""
    name = Path(name.replace("\\", "/")).name
    name = re.sub(r'[<>:"|?*\x00-\x1f]', "_", name).strip()
    return name[:128]


def _tus_path(user_id: int, file_id: str) -> Path:
    return TUS_ROOT / f"user{user_id}" / f"{file_id}.bin"


def _tus_response(status_code: int, extra: dict[str, str] | None = None) -> Response:
    headers = dict(_TUS_HEADERS)
    if extra:
        headers.update(extra)
    return Response(status_code=status_code, headers=headers)


def _init_tus(user: CurrentUser, *, suffix: str) -> Response:
    """``UploadMixin.init_tus_upload``：建一个上传会话并返回 Location。"""
    file_id = uuid4().hex
    path = _tus_path(user.id, file_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")

    api_prefix = settings.api_prefix.rstrip("/")
    return _tus_response(
        status.HTTP_201_CREATED,
        {
            "Location": f"{api_prefix}/{suffix}/{file_id}",
            # 上游 should_result_file_be_replaced() 对备份上传返回 False，
            # 所以 Upload-Filename 回的是 file_id（不是原始文件名）
            "Upload-Filename": file_id,
        },
    )


async def _append_tus_chunk(
    file_id: str, request: Request, user: CurrentUser
) -> Response:
    """``UploadMixin.append_tus_chunk``：HEAD 查偏移，PATCH 追加分块。"""
    path = _tus_path(user.id, file_id)
    if not path.parent.is_dir():
        return _tus_response(status.HTTP_404_NOT_FOUND)

    offset = path.stat().st_size if path.is_file() else 0
    if request.method == "HEAD":
        return _tus_response(status.HTTP_200_OK, {"Upload-Offset": str(offset)})

    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()

    chunk_offset = int(request.headers.get("Upload-Offset") or 0)
    if chunk_offset != offset:
        # tus 要求偏移不一致时返回 409
        return _tus_response(status.HTTP_409_CONFLICT, {"Upload-Offset": str(offset)})

    body = await request.body()
    with path.open("ab") as handle:
        handle.write(body)

    return _tus_response(
        status.HTTP_204_NO_CONTENT, {"Upload-Offset": str(offset + len(body))}
    )


def _failed_request(
    db: DbSession,
    owner_id: int,
    *,
    action: str,
    target_type: str,
    target_id: int | None,
    message: str,
    started: datetime,
) -> None:
    """失败也落一条 request，前端请求页能看到原因，而不是静默 500。

    只接受 `owner_id` 而不是 ORM 的 `user` 实例：本函数的调用点都紧跟在
    ``await db.rollback()`` 之后，rollback 会把同一 AsyncSession 里的实例标成
    expired，此时再读 ``user.id`` 会触发同步 IO（MissingGreenlet），把本该
    400 的业务错误盖成 500。调用方在 rollback 之前取好 id 即可。
    """
    db.add(
        LongTask(
            owner_id=owner_id,
            action=action,
            target_type=target_type,
            target_id=target_id or 0,
            subresource="backup",
            status="failed",
            progress=0,
            message=message[:1000],
            started_at=started,
            ended_at=datetime.now(UTC),
        )
    )


# ---------------------------------------------------------------------------
# 导出
# ---------------------------------------------------------------------------


async def _export(
    db: DbSession,
    user: CurrentUser,
    *,
    target_type: str,
    target_id: int,
    filename: str | None,
    lightweight: bool,
) -> dict:
    started = datetime.now(UTC)
    # 先取 id：下面 catch 里会 rollback，之后 user 实例已 expired 不能再读属性
    owner_id = user.id
    try:
        if target_type == "task":
            task = await get_visible_task(target_id, db, user)
            result = await backup.export_task(db, task, lightweight=lightweight)
        else:
            project = await get_visible_project(target_id, db, user)
            result = await backup.export_project(db, project, lightweight=lightweight)
    except backup.BackupError as exc:
        _failed_request(
            db,
            owner_id,
            action="export",
            target_type=target_type,
            target_id=target_id,
            message=str(exc),
            started=started,
        )
        await db.commit()
        raise api_error_from(status.HTTP_400_BAD_REQUEST, exc) from exc

    # 前端在导出弹窗里让用户填备份文件名（默认 backup_task_{{id}}.zip），
    # 上游把它当下载时的文件名；本项目直接把产物命名成它，请求页下载即所见。
    if filename:
        safe = _safe_filename(filename)
        if safe and safe.lower() != result.zip_path.name.lower():
            target = result.zip_path.with_name(safe)
            if not target.suffix:
                target = target.with_suffix(".zip")
            result.zip_path.replace(target)
            result.zip_path = target

    rq = LongTask(
        owner_id=owner_id,
        action="export",
        target_type=target_type,
        target_id=target_id,
        subresource="backup",
        status="finished",
        progress=1,
        message=translate("backup.exported", frames=result.frames, shapes=result.shapes),
        output_path=str(result.zip_path),
        started_at=started,
        ended_at=datetime.now(UTC),
    )
    db.add(rq)
    await db.commit()
    await db.refresh(rq)

    return {"rq_id": str(rq.id)}


@router.post("/tasks/{task_id}/backup/export", status_code=status.HTTP_202_ACCEPTED)
async def export_task_backup(
    task_id: int,
    db: DbSession,
    user: CurrentUser,
    filename: str | None = None,
    lightweight: bool = True,
) -> dict:
    return await _export(
        db, user, target_type="task", target_id=task_id, filename=filename, lightweight=lightweight
    )


@router.post("/projects/{project_id}/backup/export", status_code=status.HTTP_202_ACCEPTED)
async def export_project_backup(
    project_id: int,
    db: DbSession,
    user: CurrentUser,
    filename: str | None = None,
    lightweight: bool = True,
) -> dict:
    return await _export(
        db,
        user,
        target_type="project",
        target_id=project_id,
        filename=filename,
        lightweight=lightweight,
    )


async def _download(db: DbSession, user: CurrentUser, *, rq_id: int, target_type: str, target_id: int):
    """``BackupMixin.download_backup``：按 rq_id 取回导出产物。"""
    rq = await db.get(LongTask, rq_id)
    if rq is None or (user.role != "superuser" and rq.owner_id != user.id):
        raise api_error(status.HTTP_404_NOT_FOUND, "request.not_found")
    if rq.target_type != target_type or rq.target_id != target_id or rq.subresource != "backup":
        raise api_error(status.HTTP_404_NOT_FOUND, "request.not_found")
    if not rq.output_path:
        raise api_error(status.HTTP_404_NOT_FOUND, "request.no_artifact")

    path = Path(rq.output_path)
    if not path.is_file():
        raise api_error(status.HTTP_404_NOT_FOUND, "request.artifact_missing")
    return FileResponse(path, filename=path.name, media_type="application/zip")


@router.get("/tasks/{task_id}/backup/download", include_in_schema=False)
async def download_task_backup(
    task_id: int, db: DbSession, user: CurrentUser, rq_id: int
) -> FileResponse:
    return await _download(db, user, rq_id=rq_id, target_type="task", target_id=task_id)


@router.get("/projects/{project_id}/backup/download", include_in_schema=False)
async def download_project_backup(
    project_id: int, db: DbSession, user: CurrentUser, rq_id: int
) -> FileResponse:
    return await _download(db, user, rq_id=rq_id, target_type="project", target_id=project_id)


# ---------------------------------------------------------------------------
# 导入（从备份创建）
# ---------------------------------------------------------------------------


async def _receive_archive(request: Request, user: CurrentUser) -> Path | None:
    """取回 Upload-Finish 阶段要解析的 zip：优先 tus 暂存，其次单请求直传。"""
    filename = request.query_params.get("filename") or ""
    if filename:
        path = _tus_path(user.id, _safe_filename(filename))
        if path.is_file() and path.stat().st_size:
            return path

    content_type = (request.headers.get("content-type") or "").lower()
    if "multipart/form-data" in content_type:
        form = await request.form()
        for _, value in form.multi_items():
            if hasattr(value, "read"):
                data = await value.read()
                if not data:
                    continue
                path = TUS_ROOT / f"user{user.id}" / f"{uuid4().hex}.bin"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
                return path
    return None


async def _import(
    db: DbSession, user: CurrentUser, request: Request, *, target_type: str
) -> dict:
    started = datetime.now(UTC)
    # 同上：异常分支会 rollback，id 必须先取
    owner_id = user.id
    archive = await _receive_archive(request, user)
    if archive is None:
        raise api_error(
            status.HTTP_400_BAD_REQUEST, "backup.no_file"
        )

    try:
        if target_type == "task":
            result = await backup.import_task(db, owner_id=owner_id, archive=archive)
        else:
            result = await backup.import_project(db, owner_id=owner_id, archive=archive)
    except backup.BackupError as exc:
        archive.unlink(missing_ok=True)
        await db.rollback()
        _failed_request(
            db,
            owner_id,
            action="import",
            target_type=target_type,
            target_id=None,
            message=str(exc),
            started=started,
        )
        await db.commit()
        raise api_error_from(status.HTTP_400_BAD_REQUEST, exc) from exc
    except Exception as exc:  # noqa: BLE001 包体损坏等未预期错误也要落痕
        archive.unlink(missing_ok=True)
        await db.rollback()
        _failed_request(
            db,
            owner_id,
            action="import",
            target_type=target_type,
            target_id=None,
            message=translate("backup.parse_failed", error=exc),
            started=started,
        )
        await db.commit()
        raise api_error(status.HTTP_400_BAD_REQUEST, "backup.parse_failed", error=exc) from exc

    message = translate("backup.restored", frames=result.frames, shapes=result.shapes)
    if result.skipped:
        message += translate("backup.restored_skipped", count=len(result.skipped))

    rq = LongTask(
        owner_id=owner_id,
        action="import",
        target_type=target_type,
        target_id=result.target_id,
        subresource="backup",
        status="finished",
        progress=1,
        message=message,
        started_at=started,
        ended_at=datetime.now(UTC),
    )
    db.add(rq)
    await db.commit()
    await db.refresh(rq)

    archive.unlink(missing_ok=True)

    return {
        "rq_id": str(rq.id),
        f"{target_type}_id": result.target_id,
        "name": result.name,
        "frames": result.frames,
        "shapes": result.shapes,
        "labels": result.labels,
        "skipped": result.skipped[:20],
    }


# 注意：这两条必须比 /tasks/{task_id} 更早注册（见 app/api/v1/router.py 的 include 顺序），
# 否则 "backup" 会被当成 task_id 解析成 422。带斜杠的变体是前端 tus 的 endpoint 形态。
@router.post("/tasks/backup", status_code=status.HTTP_202_ACCEPTED)
@router.post("/tasks/backup/", include_in_schema=False, status_code=status.HTTP_202_ACCEPTED)
async def import_task_backup(request: Request, db: DbSession, user: CurrentUser):
    headers = request.headers
    if headers.get("Upload-Length") is not None:
        return _init_tus(user, suffix="tasks/backup")
    if headers.get("Upload-Start") and not headers.get("Upload-Finish"):
        # 会话开始：清掉同一用户的旧暂存，避免上一次失败残留被误解析
        stale = TUS_ROOT / f"user{user.id}"
        if stale.is_dir():
            for item in stale.glob("*.bin"):
                item.unlink(missing_ok=True)
        return Response(status_code=status.HTTP_201_CREATED, headers=_TUS_HEADERS)
    return await _import(db, user, request, target_type="task")


@router.post("/projects/backup", status_code=status.HTTP_202_ACCEPTED)
@router.post("/projects/backup/", include_in_schema=False, status_code=status.HTTP_202_ACCEPTED)
async def import_project_backup(request: Request, db: DbSession, user: CurrentUser):
    headers = request.headers
    if headers.get("Upload-Length") is not None:
        return _init_tus(user, suffix="projects/backup")
    if headers.get("Upload-Start") and not headers.get("Upload-Finish"):
        stale = TUS_ROOT / f"user{user.id}"
        if stale.is_dir():
            for item in stale.glob("*.bin"):
                item.unlink(missing_ok=True)
        return Response(status_code=status.HTTP_201_CREATED, headers=_TUS_HEADERS)
    return await _import(db, user, request, target_type="project")


@router.head("/tasks/backup/{file_id}", include_in_schema=False)
@router.patch("/tasks/backup/{file_id}", include_in_schema=False)
async def append_task_backup_chunk(
    file_id: str, request: Request, user: CurrentUser
) -> Response:
    return await _append_tus_chunk(file_id, request, user)


@router.head("/projects/backup/{file_id}", include_in_schema=False)
@router.patch("/projects/backup/{file_id}", include_in_schema=False)
async def append_project_backup_chunk(
    file_id: str, request: Request, user: CurrentUser
) -> Response:
    return await _append_tus_chunk(file_id, request, user)
