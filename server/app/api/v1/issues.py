"""问题单与评论（对齐 CVAT 的 Issue / Comment）。

场景：标注/复核时在某一帧上标出"这里有问题"，通过评论来回沟通，最后 resolved 关闭。
与质量校验（quality report）不同，问题单是**人工沟通**，不依赖任何模型计算。

CVAT 的实现（cvat/apps/engine/views.py: IssueViewSet / CommentViewSet）：
  - 列表用 `job_id` / `task_id` / `frame_id` / `resolved` 过滤，默认按 `-id` 排序
  - 创建时 `owner` 取当前用户；`position` 是画布上的多边形（帧坐标）
  - 只有 PATCH（partial）没有 PUT

本模块按同一份契约实现 CRUD，权限沿用 access.py 的作业可见性判定。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, status
from sqlalchemy import select

from app.api.deps import CurrentUser, DbSession
from app.core.i18n import api_error
from app.models import Comment, Issue, Job, Project, Task, User
from app.services.access import is_job_visible, require_job

router = APIRouter(tags=["issues"])


def _page(results: list[Any], total: int | None = None) -> dict[str, Any]:
    return {
        "count": len(results) if total is None else total,
        "next": None,
        "previous": None,
        "results": results,
    }


def _user_json(user: User | None) -> dict[str, Any] | None:
    if user is None:
        return None
    # cvat-core 的 User 构造会读这几个字段，缺 first/last_name 只是显示为空
    return {
        "id": user.id,
        "username": user.username,
        "first_name": "",
        "last_name": "",
        "email": user.email or "",
    }


def _issue_json(issue: Issue, owner: User | None) -> dict[str, Any]:
    return {
        "id": issue.id,
        "frame": issue.frame,
        "position": list(issue.position or []),
        "job": issue.job_id,
        "owner": _user_json(owner),
        # AIHUB 不做指派人（模型里没有 assignee_id），字段留 null 保持契约完整
        "assignee": None,
        "resolved": bool(issue.resolved),
        "created_date": issue.created_at.isoformat() if issue.created_at else None,
        "updated_date": issue.updated_at.isoformat() if issue.updated_at else None,
        # 前端会把 /comments?job_id= 的结果合并进来覆盖这个字段，这里给空数组即可
        "comments": [],
    }


def _comment_json(comment: Comment, owner: User | None) -> dict[str, Any]:
    return {
        "id": comment.id,
        "issue": comment.issue_id,
        "owner": _user_json(owner),
        "message": comment.message,
        "created_date": comment.created_at.isoformat() if comment.created_at else None,
        "updated_date": comment.updated_at.isoformat() if comment.updated_at else None,
    }


async def _visible_job_ids(db: DbSession, user: User) -> list[int] | None:
    """普通用户可见的作业 id 集合；superuser 返回 None 表示不过滤。

    与 access.is_job_visible 的三层兜底保持一致：作业负责人/审核人 →
    任务负责人/被分配人 → 项目负责人/被分配人。
    """
    if user.role == "superuser":
        return None
    stmt = (
        select(Job.id)
        .join(Task, Task.id == Job.task_id)
        .outerjoin(Project, Project.id == Task.project_id)
        .where(
            (Job.assignee_id == user.id)
            | (Job.reviewer_id == user.id)
            | (Task.owner_id == user.id)
            | (Task.assignee_id == user.id)
            | (Project.owner_id == user.id)
            | (Project.assignee_id == user.id)
        )
    )
    return list(await db.scalars(stmt))


async def _owners(db: DbSession, ids: set[int]) -> dict[int, User]:
    if not ids:
        return {}
    rows = await db.scalars(select(User).where(User.id.in_(ids)))
    return {u.id: u for u in rows}


# ---------------------------------------------------------------------------
# issues
# ---------------------------------------------------------------------------


@router.get("/issues")
async def list_issues(
    db: DbSession,
    user: CurrentUser,
    job_id: int | None = None,
    task_id: int | None = None,
    frame_id: int | None = None,
    resolved: bool | None = None,
    id: int | None = None,  # noqa: A002 与 CVAT 的 filter 字段同名
) -> dict[str, Any]:
    allowed = await _visible_job_ids(db, user)

    stmt = select(Issue)
    if job_id is not None:
        await require_job(await db.get(Job, job_id), user, db)
        stmt = stmt.where(Issue.job_id == job_id)
    elif task_id is not None:
        job_ids = list(await db.scalars(select(Job.id).where(Job.task_id == task_id)))
        stmt = stmt.where(Issue.job_id.in_(job_ids or [-1]))
    elif allowed is not None:
        stmt = stmt.where(Issue.job_id.in_(allowed or [-1]))

    if frame_id is not None:
        stmt = stmt.where(Issue.frame == frame_id)
    if resolved is not None:
        stmt = stmt.where(Issue.resolved.is_(resolved))
    if id is not None:
        stmt = stmt.where(Issue.id == id)

    rows = list(await db.scalars(stmt.order_by(Issue.id.desc())))
    owners = await _owners(db, {r.owner_id for r in rows if r.owner_id})
    return _page([_issue_json(r, owners.get(r.owner_id)) for r in rows])


@router.post("/issues", status_code=status.HTTP_201_CREATED)
async def create_issue(payload: dict, db: DbSession, user: CurrentUser) -> dict[str, Any]:
    job_id = payload.get("job")
    frame = payload.get("frame")
    if not isinstance(job_id, int) or not isinstance(frame, int):
        raise api_error(status.HTTP_400_BAD_REQUEST, "issue.target_required")

    await require_job(await db.get(Job, job_id), user, db)

    position = payload.get("position") or []
    if not isinstance(position, list) or len(position) < 4 or len(position) % 2:
        raise api_error(status.HTTP_400_BAD_REQUEST, "issue.position_even")

    issue = Issue(
        job_id=job_id,
        frame=frame,
        position=[float(value) for value in position],
        owner_id=user.id,
        resolved=False,
    )
    db.add(issue)
    await db.flush()

    # 对齐 CVAT IssueWriteSerializer.create：message 与问题单同一请求提交，
    # 后端在同一事务里建成第一条评论。前端 Issue 对象只暴露 comments 数组，
    # 首次提交的正文就靠这条评论承载（缺了它 review-reducer 读 comments[0] 会炸）。
    message = payload.get("message")
    if isinstance(message, str) and message.strip():
        db.add(Comment(issue_id=issue.id, owner_id=user.id, message=message.strip()))

    await db.commit()
    await db.refresh(issue)

    comments = list(await db.scalars(
        select(Comment).where(Comment.issue_id == issue.id).order_by(Comment.id)
    ))
    result = _issue_json(issue, user)
    result["comments"] = [_comment_json(comment, user) for comment in comments]
    return result


@router.patch("/issues/{issue_id}")
async def update_issue(
    issue_id: int, payload: dict, db: DbSession, user: CurrentUser
) -> dict[str, Any]:
    issue = await db.get(Issue, issue_id)
    if issue is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "issue.not_found")
    await require_job(await db.get(Job, issue.job_id), user, db)

    if "resolved" in payload:
        issue.resolved = bool(payload["resolved"])
    if "position" in payload and payload["position"]:
        issue.position = [float(value) for value in payload["position"]]

    await db.commit()
    await db.refresh(issue)
    owner = await db.get(User, issue.owner_id) if issue.owner_id else None
    return _issue_json(issue, owner)


@router.delete("/issues/{issue_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_issue(issue_id: int, db: DbSession, user: CurrentUser) -> None:
    issue = await db.get(Issue, issue_id)
    if issue is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "issue.not_found")
    await require_job(await db.get(Job, issue.job_id), user, db)
    await db.delete(issue)
    await db.commit()


# ---------------------------------------------------------------------------
# comments
# ---------------------------------------------------------------------------


@router.get("/issues/{issue_id}/comments")
async def list_issue_comments(issue_id: int, db: DbSession, user: CurrentUser) -> dict[str, Any]:
    """兼容入口：等价 `/comments?issue_id=`（CVAT 用它做嵌套读取）。"""
    issue = await db.get(Issue, issue_id)
    if issue is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "issue.not_found")
    await require_job(await db.get(Job, issue.job_id), user, db)

    rows = list(await db.scalars(
        select(Comment).where(Comment.issue_id == issue_id).order_by(Comment.id)
    ))
    owners = await _owners(db, {r.owner_id for r in rows if r.owner_id})
    return _page([_comment_json(r, owners.get(r.owner_id)) for r in rows])


@router.get("/comments")
async def list_comments(
    db: DbSession,
    user: CurrentUser,
    issue_id: int | None = None,
    job_id: int | None = None,
    id: int | None = None,  # noqa: A002
) -> dict[str, Any]:
    allowed = await _visible_job_ids(db, user)

    stmt = select(Comment).join(Issue, Issue.id == Comment.issue_id)
    if job_id is not None:
        await require_job(await db.get(Job, job_id), user, db)
        stmt = stmt.where(Issue.job_id == job_id)
    elif issue_id is not None:
        issue = await db.get(Issue, issue_id)
        if issue is None:
            raise api_error(status.HTTP_404_NOT_FOUND, "issue.not_found")
        await require_job(await db.get(Job, issue.job_id), user, db)
        stmt = stmt.where(Comment.issue_id == issue_id)
    elif allowed is not None:
        stmt = stmt.where(Issue.job_id.in_(allowed or [-1]))

    if id is not None:
        stmt = stmt.where(Comment.id == id)

    rows = list(await db.scalars(stmt.order_by(Comment.id)))
    owners = await _owners(db, {r.owner_id for r in rows if r.owner_id})
    return _page([_comment_json(r, owners.get(r.owner_id)) for r in rows])


@router.post("/comments", status_code=status.HTTP_201_CREATED)
async def create_comment(payload: dict, db: DbSession, user: CurrentUser) -> dict[str, Any]:
    issue_id = payload.get("issue")
    if not isinstance(issue_id, int):
        raise api_error(status.HTTP_400_BAD_REQUEST, "issue.required")

    issue = await db.get(Issue, issue_id)
    if issue is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "issue.not_found")
    job = await db.get(Job, issue.job_id)
    if job is None or not await is_job_visible(job, user, db):
        raise api_error(status.HTTP_404_NOT_FOUND, "issue.not_found")

    comment = Comment(
        issue_id=issue_id,
        owner_id=user.id,
        message=str(payload.get("message") or ""),
    )
    db.add(comment)
    await db.commit()
    await db.refresh(comment)
    return _comment_json(comment, user)


@router.patch("/comments/{comment_id}")
async def update_comment(
    comment_id: int, payload: dict, db: DbSession, user: CurrentUser
) -> dict[str, Any]:
    comment = await db.get(Comment, comment_id)
    if comment is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "comment.not_found")
    issue = await db.get(Issue, comment.issue_id)
    if issue is not None:
        await require_job(await db.get(Job, issue.job_id), user, db)

    if "message" in payload:
        comment.message = str(payload["message"])
    await db.commit()
    await db.refresh(comment)
    owner = await db.get(User, comment.owner_id) if comment.owner_id else None
    return _comment_json(comment, owner)


@router.delete("/comments/{comment_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_comment(comment_id: int, db: DbSession, user: CurrentUser) -> None:
    comment = await db.get(Comment, comment_id)
    if comment is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "comment.not_found")
    issue = await db.get(Issue, comment.issue_id)
    if issue is not None:
        await require_job(await db.get(Job, issue.job_id), user, db)
    await db.delete(comment)
    await db.commit()
