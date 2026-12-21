"""训练记录的可见性，以及「删项目不再删训练」的契约测试（第 2 批）。

visibility 的五个情形（用户指定）：

===================  ==========  ================================================
情形                 期望        说明
===================  ==========  ================================================
训练属主             看得到      项目还在，按项目可见性走
同项目其他成员        看得到      可看列表/详情/日志，但停止/删除 403（第 1 批）
无关用户             看不到      列表不出现，详情 404，不暴露存在性
项目已删除           属主看得到   project_id 为 NULL，靠 project_name 快照显示
超级管理员           全看得到    -
===================  ==========  ================================================

另外两条接口契约：

* 项目下还有 queued/running 训练 → 删项目 409，项目与训练都不动；
* 只剩 finished 训练 → 删项目成功，训练**保留**（project_id 置空、快照还在、
  run 目录不被 reclaim 误删）。
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.api.v1 import projects, trainings, users
from app.core.config import settings
from app.db.base import get_db
from app.models import Project, TrainingRun, User
from app.services import gpu, training


@dataclass
class Harness:
    client: httpx.AsyncClient
    app: FastAPI
    session: AsyncSession
    users: dict[str, User]
    project: Project
    runs_root: Path

    def as_user(self, name: str) -> None:
        user = self.users[name]

        async def _current() -> User:
            return user

        self.app.dependency_overrides[get_current_user] = _current

    async def add_run(self, project_id: int | None, **kwargs: Any) -> TrainingRun:
        payload: dict[str, Any] = {
            "name": kwargs.pop("name", "run"),
            "status": kwargs.pop("status", "finished"),
            "project_id": project_id,
            "owner_id": kwargs.pop("owner_id", self.users["owner"].id),
            "config": {},
            "project_name": kwargs.pop("project_name", self.project.name),
        }
        payload.update(kwargs)
        run = TrainingRun(**payload)
        self.session.add(run)
        await self.session.commit()
        return run

    async def list_runs(self) -> list[dict[str, Any]]:
        response = await self.client.get("/trainings")
        assert response.status_code == 200, response.text
        return response.json()["results"]


@pytest.fixture
async def harness(tmp_path, monkeypatch, db_session: AsyncSession) -> AsyncIterator[Harness]:
    runs_root = tmp_path / "runs"
    runs_root.mkdir()
    monkeypatch.setattr(settings, "training_root", str(runs_root), raising=False)
    monkeypatch.setattr(training, "run_dir", lambda run_id: runs_root / f"run_{run_id}")

    session = db_session
    owner = User(username=f"vis-owner-{uuid.uuid4().hex[:8]}", password_hash="x", role="user")
    member = User(username=f"vis-member-{uuid.uuid4().hex[:8]}", password_hash="x", role="user")
    stranger = User(username=f"vis-stranger-{uuid.uuid4().hex[:8]}", password_hash="x", role="user")
    admin = User(username=f"vis-admin-{uuid.uuid4().hex[:8]}", password_hash="x", role="superuser")
    session.add_all([owner, member, stranger, admin])
    await session.flush()

    project = Project(name="p-visibility", owner_id=owner.id, assignee_id=member.id)
    session.add(project)
    await session.commit()

    app = FastAPI()
    app.include_router(trainings.router)
    app.include_router(projects.router)
    app.include_router(users.router)

    async def _db() -> AsyncIterator[AsyncSession]:
        yield session

    app.dependency_overrides[get_db] = _db

    harness = Harness(
        client=httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test"),
        app=app,
        session=session,
        users={"owner": owner, "member": member, "stranger": stranger, "admin": admin},
        project=project,
        runs_root=runs_root,
    )
    harness.as_user("owner")
    try:
        yield harness
    finally:
        await harness.client.aclose()


# --------------------------------------------------------------------------- #
# 1) 项目还在：按项目可见性
# --------------------------------------------------------------------------- #


async def test_rename_training_only_changes_name(harness: Harness) -> None:
    run = await harness.add_run(harness.project.id, status="running", phase="training")
    url = f"/trainings/{run.id}"
    response = await harness.client.patch(url, json={"name": "  镜片分割  "})
    assert response.status_code == 200
    assert response.json() == {"name": "镜片分割"}
    await harness.session.refresh(run)
    assert (run.name, run.status, run.phase) == ("镜片分割", "running", "training")
    for invalid in ({"name": " "}, {"name": "a" * 129}, {"name": "bad\nname"},
                    {"name": "test", "status": "finished"}):
        assert (await harness.client.patch(url, json=invalid)).status_code == 422
    assert (await harness.client.get(url)).json()["name"] == "镜片分割"


async def test_rename_training_permissions(harness: Harness) -> None:
    run = await harness.add_run(harness.project.id)
    url = f"/trainings/{run.id}"
    for role, expected in (("member", 403), ("stranger", 404), ("admin", 200)):
        harness.as_user(role)
        response = await harness.client.patch(url, json={"name": role})
        assert response.status_code == expected
    assert (await harness.client.get(url)).json()["name"] == "admin"


async def test_owner_sees_own_run(harness: Harness) -> None:
    run = await harness.add_run(harness.project.id)

    runs = await harness.list_runs()

    assert [item["id"] for item in runs] == [run.id]
    assert runs[0]["project_name"] == harness.project.name
    assert (await harness.client.get(f"/trainings/{run.id}")).status_code == 200


async def test_same_project_member_sees_the_run(harness: Harness) -> None:
    """项目被指派的人也能看到这条训练（可看、可下权重，但停/删会被 403）。"""
    run = await harness.add_run(harness.project.id)
    harness.as_user("member")

    runs = await harness.list_runs()

    assert [item["id"] for item in runs] == [run.id]
    assert (await harness.client.get(f"/trainings/{run.id}/log")).status_code == 200


async def test_unrelated_user_sees_nothing(harness: Harness) -> None:
    run = await harness.add_run(harness.project.id)
    harness.as_user("stranger")

    assert await harness.list_runs() == []
    assert (await harness.client.get(f"/trainings/{run.id}")).status_code == 404


# --------------------------------------------------------------------------- #
# 2) 项目已删除：只留发起人 + 项目名快照
# --------------------------------------------------------------------------- #


async def test_run_survives_project_deletion_and_stays_visible_to_owner(
    harness: Harness,
) -> None:
    run = await harness.add_run(harness.project.id, project_name="快照-项目名")
    # 模拟「项目已删，FK 置空」后的状态
    await harness.session.execute(delete(Project).where(Project.id == harness.project.id))
    await harness.session.execute(
        TrainingRun.__table__.update()
        .where(TrainingRun.id == run.id)
        .values(project_id=None)
    )
    await harness.session.commit()
    # 上面的 DML 走的是 Core，不经过 ORM 身份映射；不清缓存的话接口仍会读到旧的 project_id
    harness.session.expunge_all()

    runs = await harness.list_runs()

    assert len(runs) == 1
    # project_id 没了，名字靠快照，链接不会指到一个不存在的项目
    assert runs[0]["project_id"] is None
    assert runs[0]["project_name"] == "快照-项目名"

    detail = await harness.client.get(f"/trainings/{run.id}")
    assert detail.status_code == 200
    assert detail.json()["project_name"] == "快照-项目名"


async def test_run_without_project_is_hidden_from_others(harness: Harness) -> None:
    run = await harness.add_run(harness.project.id)
    await harness.session.execute(
        TrainingRun.__table__.update()
        .where(TrainingRun.id == run.id)
        .values(project_id=None)
    )
    await harness.session.commit()
    harness.session.expunge_all()

    harness.as_user("member")
    assert await harness.list_runs() == []
    assert (await harness.client.get(f"/trainings/{run.id}")).status_code == 404

    harness.as_user("stranger")
    assert (await harness.client.get(f"/trainings/{run.id}")).status_code == 404


# --------------------------------------------------------------------------- #
# 3) 超级管理员
# --------------------------------------------------------------------------- #


async def test_superuser_sees_everything(harness: Harness) -> None:
    visible = await harness.add_run(harness.project.id)
    orphan = await harness.add_run(None, project_name="已删项目")
    harness.as_user("admin")

    ids = [item["id"] for item in await harness.list_runs()]

    # 用包含而不是相等：测试库就是 aihub_dev，库里本来就有历史训练行（80/200），
    # 超管看得到它们是对的，写等式会随库内数据变化而红。
    assert {visible.id, orphan.id} <= set(ids)
    assert (await harness.client.get(f"/trainings/{orphan.id}")).status_code == 200


async def test_owner_list_is_a_superset_of_old_rule(harness: Harness) -> None:
    """回归：改成 outerjoin 之后，普通用户仍然能看到「项目属于自己」的全部训练。"""
    mine = await harness.add_run(harness.project.id)
    others_project = Project(name="p-other", owner_id=harness.users["stranger"].id)
    harness.session.add(others_project)
    await harness.session.flush()
    foreign = await harness.add_run(
        others_project.id, owner_id=harness.users["stranger"].id, project_name="p-other",
    )

    ids = [item["id"] for item in await harness.list_runs()]

    assert mine.id in ids
    assert foreign.id not in ids


# --------------------------------------------------------------------------- #
# 4) 删项目
# --------------------------------------------------------------------------- #


async def test_delete_project_is_blocked_while_training_runs(harness: Harness) -> None:
    run = await harness.add_run(harness.project.id, status="running")

    response = await harness.client.delete(f"/projects/{harness.project.id}")

    assert response.status_code == 409
    assert str(run.id) in response.json()["detail"]
    # 项目与训练都还在
    assert await harness.session.get(Project, harness.project.id) is not None
    assert await harness.session.get(TrainingRun, run.id) is not None


async def test_delete_project_keeps_finished_runs(harness: Harness) -> None:
    run = await harness.add_run(harness.project.id, status="finished")
    run_dir = harness.runs_root / f"run_{run.id}"
    run_dir.mkdir(parents=True)
    (run_dir / "best.pt").write_bytes(b"w")
    run_id, project_name = run.id, harness.project.name

    response = await harness.client.delete(f"/projects/{harness.project.id}")

    assert response.status_code == 204
    # project_id 是被数据库的 ON DELETE SET NULL 改的，ORM 缓存里还是旧值
    harness.session.expunge_all()
    assert await harness.session.get(Project, harness.project.id) is None

    kept = await harness.session.get(TrainingRun, run_id)
    assert kept is not None
    assert kept.project_id is None
    assert kept.project_name == project_name
    # 训练产物不能跟着项目一起消失
    assert (run_dir / "best.pt").is_file()


async def test_reclaim_does_not_sweep_orphaned_run_dirs(harness: Harness) -> None:
    """reclaim 的判定是「有没有 training_runs 行」，与 project_id 无关。"""
    from datetime import timedelta

    from app.services import reclaim

    run = await harness.add_run(None, status="finished", project_name="已删项目")
    run_dir = harness.runs_root / f"run_{run.id}"
    run_dir.mkdir(parents=True)
    (run_dir / "best.pt").write_bytes(b"w")

    state = await reclaim._load_db_state(harness.session)  # noqa: SLF001 - 专测这个内部判定
    summary = reclaim.PruneSummary(applied=True)
    # TTL 取 0：这里只想验证「有行就不扫」，不是验证时间窗
    reclaim._sweep_run_dirs(state, timedelta(0), summary, None)  # noqa: SLF001

    assert run_dir.is_dir()
    assert summary.run_dirs == []


# --------------------------------------------------------------------------- #
# 5) 建训练时项目刚好被删（竞态）
# --------------------------------------------------------------------------- #


async def test_create_run_on_deleted_project_raises_business_error(
    harness: Harness, monkeypatch, tmp_path,
) -> None:
    weights = tmp_path / "yolo11n.pt"
    weights.write_bytes(b"w")
    monkeypatch.setattr(gpu, "require_cuda", lambda: None)
    monkeypatch.setattr(training, "_resolve_weights", lambda name: weights)

    project = harness.project
    project_id = project.id
    # 模拟「检查通过之后项目被删」：先把行删掉，再拿内存里的 project 对象建训练
    await harness.session.execute(delete(Project).where(Project.id == project_id))
    await harness.session.commit()

    with pytest.raises(training.TrainingError) as exc:
        await training.create_run(
            harness.session,
            project=project,
            user=harness.users["owner"],
            params=training.TrainParams(name="race"),
        )

    assert exc.value.key == "training.project_gone"
    # 事务已回滚，没有留下半条训练记录
    assert await harness.session.scalar(
        select(func.count()).select_from(TrainingRun).where(TrainingRun.name == "race")
    ) == 0


async def test_training_assignee_is_notification_only(harness: Harness):
    run = await harness.add_run(harness.project.id)
    url = f"/trainings/{run.id}"
    other = harness.users["stranger"]
    target = {"id": other.id, "username": other.username}
    response = await harness.client.patch(url, json={"assignee_id": other.id, "name": "new"})
    assert response.json() == {"name": "new", "assignee": target}
    # The harness reuses one identity map across requests. Read back the persisted row.
    await harness.session.refresh(run)
    assert run.assignee_id == other.id
    assert (await harness.client.get(url)).json()["assignee"] == target
    assert (await harness.list_runs())[0]["assignee"] == target
    harness.as_user("stranger")
    assert await harness.list_runs() == []
    for path in ("", "/log/tail", "/weights", "/metrics", "/onnx"):
        assert (await harness.client.get(url + path)).status_code == 404
    harness.as_user("member")
    assert (await harness.client.patch(url, json={"assignee_id": None})).status_code == 403
    harness.as_user("admin")
    assert (await harness.client.patch(url, json={"assignee_id": None})).json() == {"assignee": None}
    await harness.session.refresh(run)
    assert run.assignee_id is None
    assert (await harness.client.get(url)).json()["name"] == "new"
    for invalid in ({}, {"name": None}, {"assignee_id": False}, {"assignee_id": -1}):
        assert (await harness.client.patch(url, json=invalid)).status_code == 422
    other.is_active = False
    await harness.session.commit()
    for uid in (other.id, 2**62):
        assert (await harness.client.patch(url, json={"assignee_id": uid})).status_code == 400


async def test_training_assignee_deleted_and_selector_scope(harness: Harness):
    harness.as_user("admin")
    users = harness.users
    member = users["member"]
    run = await harness.add_run(harness.project.id, assignee_id=member.id)
    users["stranger"].is_active = False
    await harness.session.commit()
    matches = (await harness.client.get("/users?search=VIS-&limit=1&is_active=true")).json()
    assert len(matches["results"]) == 1 and matches["count"] == 3
    single = (await harness.client.get(f"/users?id={member.id}")).json()
    assert single["count"] == 1 and single["results"][0]["username"] == member.username
    harness.as_user("owner")
    assert (await harness.client.get(f"/users?id={member.id}")).json()["results"] == []
    await harness.session.delete(member)
    await harness.session.commit()
    await harness.session.refresh(run)
    assert run.assignee_id is None
