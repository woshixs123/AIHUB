"""问题单与评论（对齐 CVAT 的 Issue / Comment）。

场景：标注/复核时在某一帧上标出"这里有问题"，通过评论来回沟通，最后 resolved 关闭。
与质量校验（quality report）不同，问题单是**人工沟通**，不依赖任何模型计算。

CVAT 的实现（cvat/apps/engine/views.py: IssueViewSet / CommentViewSet）：
  - 列表用 `job_id` / `task_id` / `frame_id` / `resolved` 过滤，默认按 `-id` 排序
  - 创建时 `owner` 取当前用户；`position` 是画布上的多边形（帧坐标）
  - 评论只有 create / list：上游 UI（issue-dialog.tsx / issues-list.tsx）没有
    「编辑 / 删除某条回复」的入口，`cvat-core` 的 Comment 类也没有 save/delete
    （只有 message setter）。因此 PATCH / DELETE `/comments/{id}` 以及
    `GET /issues/{id}/comments`（与 `/comments?issue_id=` 重复）都已删除，
    详见 decisions.md 阶段 6。
  - 只有 PATCH（partial）没有 PUT

本模块按同一份契约实现 CRUD，权限沿用 access.py 的作业可见性判定。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, status
from sqlalchemy import or_, select

from app.api.deps import CurrentUser, DbSession
from app.core.i18n import api_error
from app.models import Comment, Issue, Job, Project, Task, User
from app.schemas.issue import CommentCreate, IssueCreate, IssueUpdate
from app.services.access import get_visible_task, is_job_visible, require_job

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
    # cvat-core 的 User 构造会读这几个字段。姓名不能写死空串：上游透传
    # first_name / last_name，外部脚本（以及将来任何按姓名展示的地方）拿到空串
    # 只会以为「这个人没填姓名」。
    return {
        "id": user.id,
        "username": user.username,
        "first_name": user.first_name or "",
        "last_name": user.last_name or "",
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


async def _issue_visible(issue: Issue, user: User, db: DbSession) -> bool:
    """问题单本身的可见性：本人提出的永远可见，其余看作业。

    为什么单独一层而不是直接 require_job：人被从作业上撤下来（换负责人）之后，
    他之前提的问题仍然要能看到并继续回复——否则提出问题的人被调走，问题就成了
    没人能处理的孤儿。上游 base_filter 里 owner 也是单独的一项
    （cvat/apps/engine/rules/issues.rego）。
    """
    if user.role == "superuser" or issue.owner_id == user.id:
        return True
    job = await db.get(Job, issue.job_id)
    return job is not None and await is_job_visible(job, user, db)


async def _require_issue_admin(issue: Issue, user: User, db: DbSession) -> None:
    """删除问题单的权限：创建者 / 任务负责人 / 超管，其余 403。

    上游 DELETE 要 ``is_issue_admin``：``is_task_staff``（项目负责人、项目被分配人、
    任务负责人、任务被分配人）或 ``is_issue_owner``（engine/rules/issues.rego）。
    这里按需求收窄到「任务负责人」，不含项目负责人——差异与理由写在
    .workbuddy/tmp/decisions.md「阶段 14」。

    为什么是 403 而不是 404：调用方先过 _issue_visible，看不到的 issue 已经在
    上一步按 404 处理了；能走到这里说明它对你可见，只是没有删除权限。
    """
    if user.role == "superuser" or issue.owner_id == user.id:
        return
    job = await db.get(Job, issue.job_id)
    task = await db.get(Task, job.task_id) if job is not None else None
    if task is not None and user.id in (task.owner_id, task.assignee_id):
        return
    raise api_error(status.HTTP_403_FORBIDDEN, "issue.delete_forbidden")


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
        # 与 job_id 分支同一套判定：任务不可见直接 404。
        # 只按 task_id 过滤是不够的——那样任意登录用户传一个 task_id 就能读到别人
        # 任务下的整份问题单（含 position / 提出人 / 时间）。上游 IssueViewSet 对
        # list 统一走 IssuePermission.create_scope_list().filter()
        # （cvat/apps/engine/views.py:3025-3032），不会因为过滤参数而放宽。
        await get_visible_task(task_id, db, user)
        job_ids = list(await db.scalars(select(Job.id).where(Job.task_id == task_id)))
        stmt = stmt.where(Issue.job_id.in_(job_ids or [-1]))
    elif allowed is not None:
        # 「作业可见」之外，本人创建的问题单始终可见：人被从作业上撤下来之后，
        # 之前提过的问题不该凭空消失（上游 base_filter 的第一项就是 owner）。
        stmt = stmt.where(or_(Issue.job_id.in_(allowed or [-1]), Issue.owner_id == user.id))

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
async def create_issue(payload: IssueCreate, db: DbSession, user: CurrentUser) -> dict[str, Any]:
    job_id = payload.job
    frame = payload.frame
    if job_id is None or frame is None:
        raise api_error(status.HTTP_400_BAD_REQUEST, "issue.target_required")

    await require_job(await db.get(Job, job_id), user, db)

    position = payload.position
    if len(position) < 4 or len(position) % 2:
        raise api_error(status.HTTP_400_BAD_REQUEST, "issue.position_even")

    # 对齐上游 IssueWriteSerializer：message 是必填的 CharField，DRF 会先 trim 再判空，
    # 空串与纯空白都是 400。原先这里「有就建、没有就不建」，等于允许一条没有问题内容的
    # 问题单，前端读 comments[0] 时会拿到空对象。
    message = payload.message.strip()
    if not message:
        raise api_error(status.HTTP_400_BAD_REQUEST, "issue.message_empty")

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
    db.add(Comment(issue_id=issue.id, owner_id=user.id, message=message))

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
    issue_id: int, payload: IssueUpdate, db: DbSession, user: CurrentUser
) -> dict[str, Any]:
    issue = await db.get(Issue, issue_id)
    # 与删除不同：更新（解决 / 重开 / 挪位置）沿用上游 is_issue_staff 的口径，
    # 本人提出的与作业内成员都能操作，不额外收紧。
    if issue is None or not await _issue_visible(issue, user, db):
        raise api_error(status.HTTP_404_NOT_FOUND, "issue.not_found")

    changes = payload.model_dump(exclude_unset=True)
    if "resolved" in changes:
        issue.resolved = bool(changes["resolved"])
    if changes.get("position"):
        position = changes["position"]
        if len(position) < 4 or len(position) % 2:
            raise api_error(status.HTTP_400_BAD_REQUEST, "issue.position_even")
        issue.position = position

    await db.commit()
    await db.refresh(issue)
    owner = await db.get(User, issue.owner_id) if issue.owner_id else None
    return _issue_json(issue, owner)


@router.delete("/issues/{issue_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_issue(issue_id: int, db: DbSession, user: CurrentUser) -> None:
    issue = await db.get(Issue, issue_id)
    if issue is None or not await _issue_visible(issue, user, db):
        raise api_error(status.HTTP_404_NOT_FOUND, "issue.not_found")
    await _require_issue_admin(issue, user, db)
    await db.delete(issue)
    await db.commit()


# ---------------------------------------------------------------------------
# comments
# ---------------------------------------------------------------------------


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
        if issue is None or not await _issue_visible(issue, user, db):
            raise api_error(status.HTTP_404_NOT_FOUND, "issue.not_found")
        stmt = stmt.where(Comment.issue_id == issue_id)
    elif allowed is not None:
        # 与问题单列表同一口径：自己提过的问题，其回复也要一直看得到。
        stmt = stmt.where(or_(Issue.job_id.in_(allowed or [-1]), Issue.owner_id == user.id))

    if id is not None:
        stmt = stmt.where(Comment.id == id)

    rows = list(await db.scalars(stmt.order_by(Comment.id)))
    owners = await _owners(db, {r.owner_id for r in rows if r.owner_id})
    return _page([_comment_json(r, owners.get(r.owner_id)) for r in rows])


@router.post("/comments", status_code=status.HTTP_201_CREATED)
async def create_comment(payload: CommentCreate, db: DbSession, user: CurrentUser) -> dict[str, Any]:
    issue_id = payload.issue
    if issue_id is None:
        raise api_error(status.HTTP_400_BAD_REQUEST, "issue.required")

    issue = await db.get(Issue, issue_id)
    if issue is None or not await _issue_visible(issue, user, db):
        raise api_error(status.HTTP_404_NOT_FOUND, "issue.not_found")

    message = payload.message.strip()
    if not message:
        raise api_error(status.HTTP_400_BAD_REQUEST, "issue.message_empty")

    comment = Comment(
        issue_id=issue_id,
        owner_id=user.id,
        message=message,
    )
    db.add(comment)
    await db.commit()
    await db.refresh(comment)
    return _comment_json(comment, user)
