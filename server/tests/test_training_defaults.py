"""创建训练的权限 + 「上次参数」记忆（第 1 批 d）。

钉住四件事：

1. ``POST /api/trainings`` 仅管理员——非管理员 403（auth.admin_required），
   且**不产生任何 training_runs 行**；
2. ``GET /api/trainings/defaults`` 仅管理员，返回「已存参数 + 内置默认值」；
3. 合并口径：缺字段用默认值、多余字段忽略、越界值当没存（只丢那一项）；
4. ``training.last_params`` 只在创建成功时写一次，且与创建同一个事务——
   创建失败不写，连续两次以最后一次为准。

另外覆盖第 1 批同步收紧的「停止 / 删除只有发起人或管理员能操作」。

重活（CUDA 探测、数据集导出、起子进程）全部打桩：这里测的是接口契约，
不是 ultralytics。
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
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.api.v1 import trainings
from app.core.config import settings
from app.core.constants import TRAINING_LAST_PARAMS_KEY
from app.db.base import get_db
from app.models import Project, SystemSetting, TrainingRun, User
from app.services import gpu, system_settings, training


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

    async def run_count(self) -> int:
        return await self.session.scalar(select(func.count()).select_from(TrainingRun)) or 0

    async def stored_params(self) -> dict[str, Any]:
        return await system_settings.get(self.session, TRAINING_LAST_PARAMS_KEY)

    async def add_run(self, **kwargs: Any) -> TrainingRun:
        payload = {
            "name": "r",
            "status": "finished",
            "project_id": self.project.id,
            "owner_id": self.users["owner"].id,
            "config": {},
        }
        payload.update(kwargs)
        run = TrainingRun(**payload)
        self.session.add(run)
        await self.session.commit()
        return run


@pytest.fixture
async def harness(tmp_path, monkeypatch, db_session: AsyncSession) -> AsyncIterator[Harness]:
    runs_root = tmp_path / "runs"
    runs_root.mkdir()
    monkeypatch.setattr(settings, "training_root", str(runs_root), raising=False)

    session = db_session
    owner = User(username=f"tr-owner-{uuid.uuid4().hex[:8]}", password_hash="x", role="user")
    member = User(username=f"tr-member-{uuid.uuid4().hex[:8]}", password_hash="x", role="user")
    admin = User(username=f"tr-admin-{uuid.uuid4().hex[:8]}", password_hash="x", role="superuser")
    session.add_all([owner, member, admin])
    await session.flush()

    project = Project(name="p-defaults", owner_id=owner.id, assignee_id=member.id)
    session.add(project)
    await session.commit()

    app = FastAPI()
    app.include_router(trainings.router)

    async def _db() -> AsyncIterator[AsyncSession]:
        yield session

    app.dependency_overrides[get_db] = _db

    harness = Harness(
        client=httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test"),
        app=app,
        session=session,
        users={"owner": owner, "member": member, "admin": admin},
        project=project,
        runs_root=runs_root,
    )
    harness.as_user("admin")
    try:
        yield harness
    finally:
        await harness.client.aclose()


@pytest.fixture
def light_training(monkeypatch, tmp_path):
    """把 create_run 的重活全部打桩，只留「建行 + 写参数 + commit」这条主干。"""
    weights = tmp_path / "base" / "yolo11n.pt"
    weights.parent.mkdir(parents=True, exist_ok=True)
    weights.write_bytes(b"fake-weights")
    export_dir = tmp_path / "export"
    export_dir.mkdir()
    (export_dir / "data.yaml").write_text("path: .\n", encoding="utf-8")

    monkeypatch.setattr(gpu, "require_cuda", lambda: None)
    monkeypatch.setattr(training, "_resolve_weights", lambda name: weights)
    monkeypatch.setattr(training, "_spawn", lambda config_path: 987654)
    monkeypatch.setattr(
        training, "run_dir", lambda run_id: tmp_path / "runs" / f"run_{run_id}",
    )

    state: dict[str, Any] = {"image_count": 12, "shape_count": 30, "classes": ["cat"]}

    return state


def _payload(project_id: int, **overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "project_id": project_id,
        "name": "t",
        "base_model": "yolo11n.pt",
        "epochs": 30,
        "imgsz": 640,
        "batch": 4,
        "val_split": 0.2,
    }
    body.update(overrides)
    return body


# --------------------------------------------------------------------------- #
# 权限
# --------------------------------------------------------------------------- #


async def test_non_admin_cannot_create_training(harness: Harness, light_training) -> None:
    harness.as_user("owner")
    before = await harness.run_count()

    response = await harness.client.post("/trainings", json=_payload(harness.project.id))

    assert response.status_code == 403
    # 文案复用现有的管理员权限 key
    assert response.json()["detail"] == "需要管理员权限"
    assert await harness.run_count() == before


async def test_non_admin_create_is_rejected_before_body_validation(harness: Harness) -> None:
    """body 不合法也先吃 403：权限检查不能等到反序列化之后。"""
    harness.as_user("member")

    response = await harness.client.post(
        "/trainings", json={"project_id": harness.project.id, "epoch": 5},
    )

    assert response.status_code == 403


async def test_admin_can_create_training(harness: Harness, light_training) -> None:
    before = await harness.run_count()

    response = await harness.client.post("/trainings", json=_payload(harness.project.id))

    assert response.status_code == 201
    assert await harness.run_count() == before + 1
    assert response.json()["config"]["epochs"] == 30


async def test_non_admin_cannot_read_defaults(harness: Harness) -> None:
    harness.as_user("owner")

    response = await harness.client.get("/trainings/defaults")

    assert response.status_code == 403
    assert response.json()["detail"] == "需要管理员权限"


async def test_defaults_route_is_not_parsed_as_run_id(harness: Harness) -> None:
    """``/defaults`` 必须排在 ``/{run_id}`` 之前，否则会被当成 run_id 解析成 422。"""
    response = await harness.client.get("/trainings/defaults")

    assert response.status_code == 200


# --------------------------------------------------------------------------- #
# 默认值合并
# --------------------------------------------------------------------------- #


async def test_defaults_without_history_are_builtin(harness: Harness) -> None:
    response = await harness.client.get("/trainings/defaults")

    params = response.json()["params"]
    assert params["epochs"] == 50
    assert params["imgsz"] == 640
    assert params["batch"] == 8
    assert params["val_split"] == 0.2
    assert params["include_empty"] is True
    assert params["base_model"] == "yolo11n.pt"
    # 完整参数：高级参数键都在，未设过的是 null（界面留空 = 用 ultralytics 默认）
    assert params["patience"] is None
    assert "copy_paste" in params


async def test_defaults_fill_missing_fields_and_ignore_unknown(harness: Harness) -> None:
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    await harness.session.execute(
        pg_insert(SystemSetting).values(
            key=TRAINING_LAST_PARAMS_KEY,
            value='{"epochs": 600, "optimizer": "AdamW", "name": "不该被记住", '
                  '"project_id": 123, "device": "cpu", "not_a_param": 1}',
        ).on_conflict_do_update(
            index_elements=[SystemSetting.key],
            set_={"value": '{"epochs": 600, "optimizer": "AdamW", "name": "不该被记住", '
                           '"project_id": 123, "device": "cpu", "not_a_param": 1}'},
        ),
    )
    await harness.session.commit()

    params = (await harness.client.get("/trainings/defaults")).json()["params"]

    assert params["epochs"] == 600
    assert params["optimizer"] == "AdamW"
    # 缺的字段回内置默认值
    assert params["imgsz"] == 640
    assert params["batch"] == 8
    # 多余 / 不该记的字段不出现
    for key in ("name", "project_id", "device", "not_a_param"):
        assert key not in params


async def test_defaults_drop_only_the_out_of_range_field(harness: Harness) -> None:
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    bad = '{"epochs": 0, "batch": 16, "optimizer": "Lion"}'
    await harness.session.execute(
        pg_insert(SystemSetting).values(key=TRAINING_LAST_PARAMS_KEY, value=bad).on_conflict_do_update(
            index_elements=[SystemSetting.key], set_={"value": bad},
        ),
    )
    await harness.session.commit()

    params = (await harness.client.get("/trainings/defaults")).json()["params"]

    # 越界 / 不在枚举里的两项回到默认，好的那项保留
    assert params["epochs"] == 50
    assert params["optimizer"] is None
    assert params["batch"] == 16


async def test_defaults_accept_stored_base_model(harness: Harness, light_training) -> None:
    await harness.client.post(
        "/trainings", json=_payload(harness.project.id, base_model="yolo11m-seg.pt"),
    )

    params = (await harness.client.get("/trainings/defaults")).json()["params"]

    assert params["base_model"] == "yolo11m-seg.pt"


# --------------------------------------------------------------------------- #
# 写入时机
# --------------------------------------------------------------------------- #


async def test_successful_create_persists_params(harness: Harness, light_training) -> None:
    response = await harness.client.post(
        "/trainings",
        json=_payload(harness.project.id, epochs=120, patience=40, optimizer="SGD", include_empty=False),
    )
    assert response.status_code == 201

    stored = await harness.stored_params()
    assert stored["epochs"] == 120
    assert stored["patience"] == 40
    assert stored["optimizer"] == "SGD"
    params = (await harness.client.get("/trainings/defaults")).json()["params"]
    assert params["include_empty"] is False
    # 不该进的字段一个都不能进
    for key in ("name", "project_id", "device"):
        assert key not in stored


async def test_failed_create_does_not_write(harness: Harness, light_training) -> None:
    await harness.client.post("/trainings", json=_payload(harness.project.id, epochs=77))
    assert (await harness.stored_params())["epochs"] == 77

    response = await harness.client.post(
        "/trainings", json=_payload(harness.project.id, epochs=1001),
    )
    assert response.status_code == 422
    assert (await harness.stored_params())["epochs"] == 77


async def test_last_create_wins(harness: Harness, light_training) -> None:
    await harness.client.post("/trainings", json=_payload(harness.project.id, epochs=10, batch=2))
    other = Project(name="new-defaults")
    harness.session.add(other)
    await harness.session.commit()
    await harness.client.post("/trainings", json=_payload(other.id, epochs=20, batch=3))

    stored = await harness.stored_params()
    assert stored["epochs"] == 20
    assert stored["batch"] == 3


# --------------------------------------------------------------------------- #
# 停止 / 删除：只有发起人或管理员
# --------------------------------------------------------------------------- #


async def test_member_can_read_log_but_not_cancel(harness: Harness) -> None:
    run = await harness.add_run(status="running")
    harness.as_user("member")

    log = await harness.client.get(f"/trainings/{run.id}/log")
    assert log.status_code == 200

    cancel = await harness.client.post(f"/trainings/{run.id}/cancel")
    assert cancel.status_code == 403
    assert cancel.json()["detail"] == "只有该训练的发起人或管理员可以改名、指派、停止或删除它"


async def test_member_cannot_delete_run(harness: Harness) -> None:
    run = await harness.add_run(status="finished")
    harness.as_user("member")

    response = await harness.client.delete(f"/trainings/{run.id}")

    assert response.status_code == 403
    assert await harness.session.get(TrainingRun, run.id) is not None


async def test_owner_can_cancel_and_delete(harness: Harness) -> None:
    run = await harness.add_run(status="running")
    harness.as_user("owner")

    assert (await harness.client.post(f"/trainings/{run.id}/cancel")).status_code == 200
    assert (await harness.client.delete(f"/trainings/{run.id}")).status_code == 204
    assert await harness.session.get(TrainingRun, run.id) is None


async def test_admin_can_delete_someone_elses_run(harness: Harness) -> None:
    run = await harness.add_run(status="finished")

    assert (await harness.client.delete(f"/trainings/{run.id}")).status_code == 204
    assert await harness.session.get(TrainingRun, run.id) is None


async def test_invisible_run_is_still_404_not_403(harness: Harness) -> None:
    """看不到的项目仍是 404（不暴露存在性），只有「看得见但不是自己的」才是 403。"""
    stranger = User(username=f"tr-stranger-{uuid.uuid4().hex[:8]}", password_hash="x", role="user")
    harness.session.add(stranger)
    await harness.session.commit()
    harness.users["stranger"] = stranger
    run = await harness.add_run(status="finished")
    harness.as_user("stranger")

    response = await harness.client.delete(f"/trainings/{run.id}")

    assert response.status_code == 404

async def test_queue_accepts_multiple_projects(
    harness: Harness, light_training
) -> None:
    """单机单卡：不同项目可以按顺序排队。"""
    before = await harness.run_count()
    first = await harness.client.post("/trainings", json=_payload(harness.project.id))
    assert first.status_code == 201, first.text

    other = Project(name="p-other-global", owner_id=harness.users["owner"].id)
    harness.session.add(other)
    await harness.session.commit()

    second = await harness.client.post("/trainings", json=_payload(other.id))

    assert second.status_code == 201
    assert second.json()["phase"] == "waiting"
    assert await harness.run_count() == before + 2


async def test_idempotent_enqueue_and_immutable_args(harness: Harness, light_training, monkeypatch):
    def forbidden(*args):
        raise AssertionError("POST may not spawn or export")

    monkeypatch.setattr(training, "_spawn", forbidden)
    monkeypatch.setattr(training.yolo, "export_dataset", forbidden)
    headers={"Idempotency-Key":"retry-1"}
    payload=_payload(harness.project.id, patience=8, include_empty=False)
    first=await harness.client.post("/trainings", json=payload,headers=headers)
    repeated=await harness.client.post("/trainings",json=payload,headers=headers)
    assert first.status_code==repeated.status_code==201
    rid=first.json()["id"]
    assert rid==repeated.json()["id"]
    changed={**payload,"patience":10}
    assert (await harness.client.post("/trainings",json=changed,headers=headers)).status_code==409
    assert (await harness.client.post("/trainings", json=changed)).status_code == 409
    assert (await harness.stored_params())["patience"] == 8
    other = Project(name="other")
    harness.session.add(other)
    await harness.session.commit()
    second = await harness.client.post("/trainings", json={**changed, "project_id": other.id})
    assert second.status_code == 201 and second.json()["id"] != rid
    await harness.client.post("/trainings", json=payload,headers=headers)
    assert (await harness.stored_params())["patience"] == 10
    detail=(await harness.client.get(f"/trainings/{rid}")).json()
    assert detail["train_args"]["patience"]==8 and not detail["config"]["include_empty"]
    assert detail["dataset_id"] is None and not training.run_dir(rid).exists()
    for _ in range(2):
        cancelled=await harness.client.post(f"/trainings/{rid}/cancel")
        assert cancelled.json()["phase"]=="cancelled"
    assert not training.run_dir(rid).exists()

    again = await harness.client.post("/trainings", json=payload)
    assert again.status_code == 201 and again.json()["id"] != rid


@pytest.mark.parametrize("phase", ["preparing", "starting", "training", "stopping", "finalizing"])
async def test_busy_project_is_global_and_rejected_before_io(harness, phase, monkeypatch):
    def forbidden(*args):
        raise AssertionError("busy project must not touch model files")

    monkeypatch.setattr(training, "_submission_weights", forbidden)
    run = await harness.add_run(status="running", phase=phase)
    response = await harness.client.post("/trainings", json=_payload(harness.project.id))
    assert response.status_code == 409
    assert f"#{run.id}" in response.json()["detail"]
    options = await harness.client.get("/trainings/projects", params={"project_id": harness.project.id})
    assert options.json()["results"] == [
        {"id": harness.project.id, "name": harness.project.name, "status": "running", "phase": phase}
    ]


async def test_queued_project_is_rejected_and_visible(harness):
    run = await harness.add_run(status="queued", phase="waiting")
    response = await harness.client.post("/trainings", json=_payload(harness.project.id))
    assert response.status_code == 409
    assert f"#{run.id}" in response.json()["detail"]
    options = await harness.client.get("/trainings/projects")
    assert options.json()["results"] == [
        {"id": harness.project.id, "name": harness.project.name, "status": "queued", "phase": "waiting"}
    ]


async def test_training_options_bounded_and_admin_only(harness):
    harness.session.add_all([Project(name=f"match%_{i}") for i in range(13)])
    await harness.session.commit()
    response = await harness.client.get("/trainings/projects", params={"search": "match%_"})
    assert len(response.json()["results"]) == 10
    harness.as_user("member")
    assert (await harness.client.get("/trainings/projects")).status_code == 403
