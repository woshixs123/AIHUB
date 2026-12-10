"""问题跟踪器（issues / comments）的权限与校验契约测试。

本文件随修复逐项追加用例，当前覆盖（对应 `.workbuddy/tmp/final-report-3.md`）：

1. 列表接口的可见性：``?task_id=`` / ``?job_id=`` / 无参三条路径都不能读到
   别人不可见任务下的问题单，PAT 与 JWT 同等适用。

认证**不**覆盖 ``get_current_user``：JWT 用 ``create_access_token`` 现签，PAT 直接
往库里放一条（与 ``tests/test_tokens.py`` 同一套做法），否则测不到真实认证分支。
数据库连接与回滚见 ``conftest.py``。
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1 import issues as issues_api
from app.core.security import create_access_token
from app.db.base import get_db
from app.models import AccessToken, Comment, Issue, Job, Project, Task, User
from app.services import access_tokens


@dataclass
class Harness:
    client: httpx.AsyncClient
    session: AsyncSession
    alice: User  # 与数据无任何关系的普通用户
    bob: User  # 项目 / 任务负责人，问题单的提出者
    carol: User  # 只被指派为作业负责人（不是任务负责人）
    admin: User  # 超级管理员
    project: Project
    task: Task
    job: Job
    issue: Issue
    comment: Comment

    def auth(self, user: User) -> dict[str, str]:
        """现签一条 JWT（与 /api/auth/login 用的是同一个签发函数）。"""
        return {"Authorization": f"Bearer {create_access_token(user.id, user.role)}"}

    async def make_pat(self, user: User) -> str:
        """给用户放一条只读 PAT，返回明文。"""
        raw, prefix, hashed = access_tokens.generate_token()
        self.session.add(
            AccessToken(
                name=f"pat-{uuid.uuid4().hex[:6]}",
                prefix=prefix,
                hashed_key=hashed,
                read_only=True,
                owner_id=user.id,
            )
        )
        await self.session.commit()
        return raw


@pytest.fixture
async def harness(db_session: AsyncSession) -> AsyncIterator[Harness]:
    session = db_session
    alice = User(username=f"iss-alice-{uuid.uuid4().hex[:8]}", password_hash="x", role="user")
    bob = User(username=f"iss-bob-{uuid.uuid4().hex[:8]}", password_hash="x", role="user")
    carol = User(username=f"iss-carol-{uuid.uuid4().hex[:8]}", password_hash="x", role="user")
    admin = User(username=f"iss-admin-{uuid.uuid4().hex[:8]}", password_hash="x", role="superuser")
    session.add_all([alice, bob, carol, admin])
    await session.commit()

    project = Project(name="p-issues", owner_id=bob.id)
    session.add(project)
    await session.commit()
    task = Task(name="t-issues", project_id=project.id, owner_id=bob.id)
    session.add(task)
    await session.commit()
    job = Job(task_id=task.id, start_frame=0, stop_frame=9, assignee_id=carol.id)
    session.add(job)
    await session.commit()
    issue = Issue(
        job_id=job.id,
        frame=3,
        position=[10.0, 10.0, 20.0, 10.0, 20.0, 20.0, 10.0, 20.0],
        owner_id=bob.id,
        resolved=False,
    )
    session.add(issue)
    await session.flush()
    comment = Comment(issue_id=issue.id, owner_id=bob.id, message="这里框偏了")
    session.add(comment)
    await session.commit()

    app = FastAPI()
    app.include_router(issues_api.router)

    async def _db() -> AsyncIterator[AsyncSession]:
        yield session

    app.dependency_overrides[get_db] = _db

    harness = Harness(
        client=httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test"),
        session=session,
        alice=alice,
        bob=bob,
        carol=carol,
        admin=admin,
        project=project,
        task=task,
        job=job,
        issue=issue,
        comment=comment,
    )
    try:
        yield harness
    finally:
        await harness.client.aclose()


# --------------------------------------------------------------------------- #
# 1. 列表可见性：三条路径 + PAT
# --------------------------------------------------------------------------- #


async def test_task_id_filter_rejects_foreign_task(harness: Harness):
    """修复前这里返回 200 + 别人的问题单（只按 task_id 过滤，没有可见性判定）。"""
    response = await harness.client.get(
        f"/issues?task_id={harness.task.id}", headers=harness.auth(harness.alice)
    )
    assert response.status_code == 404, response.text
    assert "results" not in response.json()


async def test_job_id_filter_rejects_foreign_job(harness: Harness):
    response = await harness.client.get(
        f"/issues?job_id={harness.job.id}", headers=harness.auth(harness.alice)
    )
    assert response.status_code == 404, response.text


async def test_unfiltered_list_hides_foreign_issues(harness: Harness):
    response = await harness.client.get("/issues", headers=harness.auth(harness.alice))
    assert response.status_code == 200, response.text
    assert response.json()["results"] == []


async def test_owner_still_sees_own_issues(harness: Harness):
    """修权限不能把正常路径一起挡掉。"""
    for query in ("", f"?task_id={harness.task.id}", f"?job_id={harness.job.id}"):
        response = await harness.client.get(f"/issues{query}", headers=harness.auth(harness.bob))
        assert response.status_code == 200, response.text
        assert [item["id"] for item in response.json()["results"]] == [harness.issue.id]


async def test_pat_has_the_same_task_id_restriction(harness: Harness):
    """只读 PAT 走的是另一条认证分支，必须同样挡住。"""
    raw = await harness.make_pat(harness.alice)
    response = await harness.client.get(
        f"/issues?task_id={harness.task.id}", headers={"Authorization": f"Bearer {raw}"}
    )
    assert response.status_code == 404, response.text


async def test_pat_owner_still_lists_own_issues(harness: Harness):
    raw = await harness.make_pat(harness.bob)
    response = await harness.client.get(
        f"/issues?task_id={harness.task.id}", headers={"Authorization": f"Bearer {raw}"}
    )
    assert response.status_code == 200, response.text
    assert [item["id"] for item in response.json()["results"]] == [harness.issue.id]


async def test_comments_task_scope_is_not_loosened(harness: Harness):
    """评论列表本来就校验 job/issue，回归一次防止被同批改动带偏。"""
    response = await harness.client.get(
        f"/comments?job_id={harness.job.id}", headers=harness.auth(harness.alice)
    )
    assert response.status_code == 404, response.text


# --------------------------------------------------------------------------- #
# 2. 问题创建者始终可见（人被从作业上撤下来之后）
# --------------------------------------------------------------------------- #


async def _reassign(harness: Harness, new_owner: User) -> None:
    """把 bob 从项目 / 任务 / 作业上全部换成别人。"""
    harness.project.owner_id = new_owner.id
    harness.task.owner_id = new_owner.id
    harness.job.assignee_id = new_owner.id
    await harness.session.commit()


async def test_issue_owner_keeps_listing_after_reassignment(harness: Harness):
    await _reassign(harness, harness.alice)
    response = await harness.client.get("/issues", headers=harness.auth(harness.bob))
    assert response.status_code == 200, response.text
    assert [item["id"] for item in response.json()["results"]] == [harness.issue.id]


async def test_issue_owner_keeps_comments_after_reassignment(harness: Harness):
    await _reassign(harness, harness.alice)

    unfiltered = await harness.client.get("/comments", headers=harness.auth(harness.bob))
    assert unfiltered.status_code == 200, unfiltered.text
    assert [item["id"] for item in unfiltered.json()["results"]] == [harness.comment.id]

    by_issue = await harness.client.get(
        f"/comments?issue_id={harness.issue.id}", headers=harness.auth(harness.bob)
    )
    assert by_issue.status_code == 200, by_issue.text
    assert [item["id"] for item in by_issue.json()["results"]] == [harness.comment.id]


async def test_issue_owner_can_still_reply_after_reassignment(harness: Harness):
    await _reassign(harness, harness.alice)
    response = await harness.client.post(
        "/comments",
        json={"issue": harness.issue.id, "message": "补充一下：右下角也多框了一格"},
        headers=harness.auth(harness.bob),
    )
    assert response.status_code == 201, response.text


async def test_explicit_job_filter_still_404_for_detached_owner(harness: Harness):
    """无参列表放宽到「本人提出的」，但显式按 job 查仍然 404——那个作业确实不可见。"""
    await _reassign(harness, harness.alice)
    response = await harness.client.get(
        f"/issues?job_id={harness.job.id}", headers=harness.auth(harness.bob)
    )
    assert response.status_code == 404, response.text


# --------------------------------------------------------------------------- #
# 3. 空评论：空串 / 纯空白都拒绝，正常内容 trim 后入库
# --------------------------------------------------------------------------- #

BLANK_MESSAGES = ["", "   ", "\n\t ", "　"]  # 最后一个是全角空格


@pytest.mark.parametrize("message", BLANK_MESSAGES)
async def test_create_comment_rejects_blank(harness: Harness, message: str):
    response = await harness.client.post(
        "/comments",
        json={"issue": harness.issue.id, "message": message},
        headers=harness.auth(harness.bob),
    )
    assert response.status_code == 400, response.text
    assert "空白" in response.json()["detail"]


@pytest.mark.parametrize("message", BLANK_MESSAGES)
async def test_create_issue_rejects_blank_first_comment(harness: Harness, message: str):
    response = await harness.client.post(
        "/issues",
        json={
            "job": harness.job.id,
            "frame": 1,
            "position": [0.0, 0.0, 10.0, 0.0, 10.0, 10.0, 0.0, 10.0],
            "message": message,
        },
        headers=harness.auth(harness.bob),
    )
    assert response.status_code == 400, response.text
    assert "空白" in response.json()["detail"]


async def test_create_issue_requires_message(harness: Harness):
    """上游 message 是必填 CharField，不传也是 400（原先会被静默接受）。"""
    response = await harness.client.post(
        "/issues",
        json={
            "job": harness.job.id,
            "frame": 1,
            "position": [0.0, 0.0, 10.0, 0.0, 10.0, 10.0, 0.0, 10.0],
        },
        headers=harness.auth(harness.bob),
    )
    assert response.status_code == 400, response.text


async def test_message_is_trimmed_before_storing(harness: Harness):
    response = await harness.client.post(
        "/issues",
        json={
            "job": harness.job.id,
            "frame": 1,
            "position": [0.0, 0.0, 10.0, 0.0, 10.0, 10.0, 0.0, 10.0],
            "message": "  右下角多框了一格  ",
        },
        headers=harness.auth(harness.bob),
    )
    assert response.status_code == 201, response.text
    assert response.json()["comments"][0]["message"] == "右下角多框了一格"


# --------------------------------------------------------------------------- #
# 4. 删除权限：创建者 / 任务负责人 / 超管；普通标注员删别人的 403
# --------------------------------------------------------------------------- #


async def test_issue_author_can_delete(harness: Harness):
    response = await harness.client.delete(
        f"/issues/{harness.issue.id}", headers=harness.auth(harness.bob)
    )
    assert response.status_code == 204, response.text


async def test_task_owner_can_delete(harness: Harness):
    """任务负责人（不是提出者）可以删。"""
    harness.task.assignee_id = harness.alice.id
    await harness.session.commit()
    response = await harness.client.delete(
        f"/issues/{harness.issue.id}", headers=harness.auth(harness.alice)
    )
    assert response.status_code == 204, response.text


async def test_superuser_can_delete(harness: Harness):
    response = await harness.client.delete(
        f"/issues/{harness.issue.id}", headers=harness.auth(harness.admin)
    )
    assert response.status_code == 204, response.text


async def test_job_assignee_cannot_delete_foreign_issue(harness: Harness):
    """carol 只是作业负责人（看得见、能回复），但不是提出者/任务负责人 → 403。"""
    response = await harness.client.delete(
        f"/issues/{harness.issue.id}", headers=harness.auth(harness.carol)
    )
    assert response.status_code == 403, response.text
    assert "任务负责人" in response.json()["detail"]

    still_there = await harness.client.get(
        f"/issues?job_id={harness.job.id}", headers=harness.auth(harness.bob)
    )
    assert [item["id"] for item in still_there.json()["results"]] == [harness.issue.id]


async def test_invisible_issue_is_404_not_403(harness: Harness):
    """完全看不到的 issue 仍按 404 处理，避免用 403 探测存在性。"""
    response = await harness.client.delete(
        f"/issues/{harness.issue.id}", headers=harness.auth(harness.alice)
    )
    assert response.status_code == 404, response.text


# --------------------------------------------------------------------------- #
# 5. owner 的姓名透传（不再写死空串）
# --------------------------------------------------------------------------- #


async def test_owner_full_name_is_passed_through(harness: Harness):
    harness.bob.first_name = "三"
    harness.bob.last_name = "张"
    await harness.session.commit()

    response = await harness.client.get(
        f"/issues?job_id={harness.job.id}", headers=harness.auth(harness.bob)
    )
    assert response.status_code == 200, response.text
    owner = response.json()["results"][0]["owner"]
    assert (owner["first_name"], owner["last_name"]) == ("三", "张")

    comments = await harness.client.get(
        f"/comments?job_id={harness.job.id}", headers=harness.auth(harness.bob)
    )
    author = comments.json()["results"][0]["owner"]
    assert (author["first_name"], author["last_name"]) == ("三", "张")


async def test_owner_without_full_name_still_gets_empty_strings(harness: Harness):
    """没填姓名时给空串而不是 null，前端 `first_name || username` 这类写法才安全。"""
    response = await harness.client.get(
        f"/issues?job_id={harness.job.id}", headers=harness.auth(harness.bob)
    )
    owner = response.json()["results"][0]["owner"]
    assert (owner["first_name"], owner["last_name"]) == ("", "")


# --------------------------------------------------------------------------- #
# 6. Pydantic 请求体：PATCH 严格、POST 容忍 cvat-core 无条件附带的字段
# --------------------------------------------------------------------------- #


async def test_patch_resolved_still_works(harness: Harness):
    response = await harness.client.patch(
        f"/issues/{harness.issue.id}", json={"resolved": True}, headers=harness.auth(harness.bob)
    )
    assert response.status_code == 200, response.text
    assert response.json()["resolved"] is True

    reopened = await harness.client.patch(
        f"/issues/{harness.issue.id}", json={"resolved": False}, headers=harness.auth(harness.bob)
    )
    assert reopened.json()["resolved"] is False


async def test_patch_rejects_unknown_field(harness: Harness):
    """前端 PATCH 只发 resolved，字段名拼错必须 422 而不是静默 200。"""
    response = await harness.client.patch(
        f"/issues/{harness.issue.id}", json={"is_resolved": True}, headers=harness.auth(harness.bob)
    )
    assert response.status_code == 422, response.text


async def test_patch_rejects_odd_position(harness: Harness):
    response = await harness.client.patch(
        f"/issues/{harness.issue.id}",
        json={"position": [1.0, 2.0, 3.0]},
        headers=harness.auth(harness.bob),
    )
    assert response.status_code == 400, response.text
    assert "偶数" in response.json()["detail"]


async def test_create_issue_tolerates_created_date_from_cvat_core(harness: Harness):
    """cvat-core 的 Issue.serialize() 每次都会带 created_date，不能被 422 挡掉。"""
    response = await harness.client.post(
        "/issues",
        json={
            "job": harness.job.id,
            "frame": 2,
            "position": [0.0, 0.0, 10.0, 0.0, 10.0, 10.0, 0.0, 10.0],
            "created_date": "2026-12-10T09:00:00.000Z",
            "message": "左边少框了一个",
        },
        headers=harness.auth(harness.bob),
    )
    assert response.status_code == 201, response.text


async def test_create_comment_tolerates_created_date_and_owner_id(harness: Harness):
    """Comment.serialize() 会带 created_date，issue.comment({owner}) 还会带 owner_id。"""
    response = await harness.client.post(
        "/comments",
        json={
            "issue": harness.issue.id,
            "message": "确认了，是遮挡导致的",
            "created_date": "2026-12-10T09:00:00.000Z",
            "owner_id": harness.bob.id,
        },
        headers=harness.auth(harness.bob),
    )
    assert response.status_code == 201, response.text
    # owner_id 只用于展示，真正的作者身份取自当前登录用户
    assert response.json()["owner"]["id"] == harness.bob.id
