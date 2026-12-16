"""项目 / 任务标签写入契约测试（对齐 CVAT LabelSerializer 行为）。

覆盖：项目与任务创建/更新携带标签、PATCH /labels/{id}、deleted=true 删除、
属性 values 数组兼容、删旧建同名、重名/非法类型 400、可见性与跨项目 404、
失败整体回滚、删除标签级联清理标注。
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1 import labels as labels_api
from app.api.v1 import projects as projects_api
from app.api.v1 import tasks as tasks_api
from app.core.security import create_access_token
from app.db.base import get_db
from app.models import (
    AttributeSpec,
    Job,
    Label,
    LabeledShape,
    LabeledTag,
    Project,
    Task,
    User,
)


@dataclass
class Harness:
    client: httpx.AsyncClient
    session: AsyncSession
    bob: User  # 项目 / 任务创建者
    alice: User  # 无权限的其他用户
    bob_headers: dict[str, str]
    alice_headers: dict[str, str]

    def auth(self, user: User) -> dict[str, str]:
        # 路由失败会 rollback，session 里的 User 实例随之过期；用预先生成的头避免
        # 测试在读 user.id 时触发异步惰性加载（真实请求里每次都会重新认证）。
        return self.bob_headers if user is self.bob else self.alice_headers

    async def create_project(
        self, name: str = "p", labels: list[dict] | None = None
    ) -> dict:
        body: dict = {"name": name}
        if labels is not None:
            body["labels"] = labels
        response = await self.client.post(
            "/projects", json=body, headers=self.auth(self.bob)
        )
        assert response.status_code == 201, response.text
        return response.json()

    async def list_labels(self, **params) -> list[dict]:
        response = await self.client.get(
            "/labels", params=params, headers=self.auth(self.bob)
        )
        assert response.status_code == 200, response.text
        return response.json()["results"]


@pytest.fixture
async def harness(db_session: AsyncSession) -> AsyncIterator[Harness]:
    session = db_session
    bob = User(username=f"lbl-w-bob-{uuid.uuid4().hex[:8]}", password_hash="x", role="user")
    alice = User(
        username=f"lbl-w-alice-{uuid.uuid4().hex[:8]}", password_hash="x", role="user"
    )
    session.add_all([bob, alice])
    await session.commit()
    bob_headers = {"Authorization": f"Bearer {create_access_token(bob.id, bob.role)}"}
    alice_headers = {"Authorization": f"Bearer {create_access_token(alice.id, alice.role)}"}

    app = FastAPI()
    app.include_router(projects_api.router)
    app.include_router(tasks_api.router)
    app.include_router(labels_api.router)

    async def _db() -> AsyncIterator[AsyncSession]:
        yield session

    app.dependency_overrides[get_db] = _db

    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    )
    try:
        yield Harness(
            client=client,
            session=session,
            bob=bob,
            alice=alice,
            bob_headers=bob_headers,
            alice_headers=alice_headers,
        )
    finally:
        await client.aclose()


# --------------------------------------------------------------------------- #
# 项目创建 / 更新携带标签
# --------------------------------------------------------------------------- #


async def test_create_project_with_labels_and_values_array(harness: Harness):
    project = await harness.create_project(
        "p-labels",
        labels=[
            {
                "name": "车",
                "color": "#ff0000",
                "type": "rectangle",
                "attributes": [
                    {
                        "name": "颜色",
                        "input_type": "select",
                        "mutable": True,
                        "default_value": "red",
                        "values": ["red", "blue"],
                    }
                ],
            },
            {"name": "人", "type": "any"},
        ],
    )

    labels = await harness.list_labels(project_id=project["id"])
    assert [item["name"] for item in labels] == ["车", "人"]
    assert labels[0]["color"] == "#ff0000"
    assert labels[0]["attributes"][0]["values"] == ["red", "blue"]
    # 未指定颜色时自动补默认色
    assert labels[1]["color"].startswith("#") and len(labels[1]["color"]) == 7

    # 落库格式必须是换行分隔（与 CVAT / backup 一致）
    attr = await harness.session.scalar(
        select(AttributeSpec).where(AttributeSpec.label_id == labels[0]["id"])
    )
    assert attr is not None
    assert attr.values == "red\nblue"


async def test_patch_project_add_label_and_validation_errors(harness: Harness):
    project = await harness.create_project("p-patch")
    pid = project["id"]

    response = await harness.client.patch(
        f"/projects/{pid}",
        json={"labels": [{"name": "人", "color": "#00ff00", "type": "rectangle"}]},
        headers=harness.auth(harness.bob),
    )
    assert response.status_code == 200, response.text
    labels = await harness.list_labels(project_id=pid)
    assert [item["name"] for item in labels] == ["人"]

    # 重名 400
    duplicate = await harness.client.patch(
        f"/projects/{pid}",
        json={"labels": [{"name": "人", "type": "rectangle"}]},
        headers=harness.auth(harness.bob),
    )
    assert duplicate.status_code == 400, duplicate.text

    # 非法类型 400
    bad_type = await harness.client.patch(
        f"/projects/{pid}",
        json={"labels": [{"name": "新标签", "type": "not-a-type"}]},
        headers=harness.auth(harness.bob),
    )
    assert bad_type.status_code == 400, bad_type.text
    assert [item["name"] for item in await harness.list_labels(project_id=pid)] == ["人"]


async def test_patch_project_rolls_back_all_on_label_failure(harness: Harness):
    project = await harness.create_project("orig")
    pid = project["id"]

    response = await harness.client.patch(
        f"/projects/{pid}",
        json={
            "name": "changed",
            "labels": [
                {"name": "合法", "type": "rectangle"},
                {"name": "非法", "type": "bogus"},
            ],
        },
        headers=harness.auth(harness.bob),
    )
    assert response.status_code == 400, response.text

    detail = await harness.client.get(
        f"/projects/{pid}", headers=harness.auth(harness.bob)
    )
    assert detail.status_code == 200
    assert detail.json()["name"] == "orig"
    assert await harness.list_labels(project_id=pid) == []


async def test_create_project_with_invalid_label_rolls_back_project(harness: Harness):
    response = await harness.client.post(
        "/projects",
        json={"name": "p-bad-label", "labels": [{"name": "坏", "type": "bogus"}]},
        headers=harness.auth(harness.bob),
    )
    assert response.status_code == 400, response.text

    rows = list(
        await harness.session.scalars(
            select(Project).where(Project.name == "p-bad-label")
        )
    )
    assert rows == []


# --------------------------------------------------------------------------- #
# PATCH /labels/{id}
# --------------------------------------------------------------------------- #


async def test_patch_label_updates_fields_and_attributes(harness: Harness):
    project = await harness.create_project(
        "p-update",
        labels=[
            {
                "name": "车",
                "color": "#ff0000",
                "type": "rectangle",
                "attributes": [
                    {
                        "name": "颜色",
                        "input_type": "select",
                        "default_value": "red",
                        "values": ["red", "blue"],
                    }
                ],
            }
        ],
    )
    label = (await harness.list_labels(project_id=project["id"]))[0]
    attr_id = label["attributes"][0]["id"]

    response = await harness.client.patch(
        f"/labels/{label['id']}",
        json={
            "name": "汽车",
            "color": "#0000ff",
            "type": "polygon",
            "attributes": [
                {
                    "id": attr_id,
                    "name": "外观颜色",
                    "input_type": "select",
                    "mutable": True,
                    "default_value": "red",
                    "values": ["red", "blue", "green"],
                },
                {
                    "name": "备注",
                    "input_type": "text",
                    "default_value": "",
                    "values": [],
                },
            ],
        },
        headers=harness.auth(harness.bob),
    )
    assert response.status_code == 200, response.text
    updated = response.json()
    assert updated["name"] == "汽车"
    assert updated["color"] == "#0000ff"
    assert updated["type"] == "polygon"
    attrs = {item["name"]: item for item in updated["attributes"]}
    assert set(attrs) == {"外观颜色", "备注"}
    assert attrs["外观颜色"]["values"] == ["red", "blue", "green"]

    # 已读回的数据与库内分隔符一致
    label2 = (await harness.list_labels(project_id=project["id"]))[0]
    assert label2["name"] == "汽车"
    assert {item["name"] for item in label2["attributes"]} == {"外观颜色", "备注"}

    # 属性候选值不允许缩短（单选只能追加）
    shrink = await harness.client.patch(
        f"/labels/{label['id']}",
        json={"attributes": [{"id": attr_id, "values": ["red"]}]},
        headers=harness.auth(harness.bob),
    )
    assert shrink.status_code == 400, shrink.text

    # 删除属性：先 deleted=true 删旧属性，再新增同名属性（同请求生效）
    replace_attr = await harness.client.patch(
        f"/labels/{label['id']}",
        json={
            "attributes": [
                {"id": attr_id, "deleted": True},
                {"name": "外观颜色", "input_type": "text", "values": []},
            ]
        },
        headers=harness.auth(harness.bob),
    )
    assert replace_attr.status_code == 200, replace_attr.text
    replaced = replace_attr.json()["attributes"]
    assert [item["name"] for item in replaced] == ["备注", "外观颜色"]
    assert replaced[1]["input_type"] == "text"

    # 独立端点不能用 deleted=true 删除
    rejected = await harness.client.patch(
        f"/labels/{label['id']}",
        json={"deleted": True},
        headers=harness.auth(harness.bob),
    )
    assert rejected.status_code == 400, rejected.text

    # DELETE 正常删除
    deleted = await harness.client.delete(
        f"/labels/{label['id']}", headers=harness.auth(harness.bob)
    )
    assert deleted.status_code == 204, deleted.text
    assert await harness.list_labels(project_id=project["id"]) == []
    remaining_attrs = list(
        await harness.session.scalars(
            select(AttributeSpec).where(AttributeSpec.label_id == label["id"])
        )
    )
    assert remaining_attrs == []


async def test_delete_label_via_project_patch_and_recreate_same_name(harness: Harness):
    project = await harness.create_project(
        "p-replace",
        labels=[
            {"name": "车", "color": "#111111", "type": "rectangle"},
            {"name": "人", "color": "#222222", "type": "rectangle"},
        ],
    )
    pid = project["id"]
    before = {item["name"]: item["id"] for item in await harness.list_labels(project_id=pid)}
    old_car_id = before["车"]

    # 同一请求里先删除旧「车」再新增同名新标签
    response = await harness.client.patch(
        f"/projects/{pid}",
        json={
            "labels": [
                {"id": old_car_id, "deleted": True},
                {"name": "车", "color": "#333333", "type": "rectangle"},
            ]
        },
        headers=harness.auth(harness.bob),
    )
    assert response.status_code == 200, response.text
    after = {item["name"]: item for item in await harness.list_labels(project_id=pid)}
    assert set(after) == {"车", "人"}
    assert after["车"]["id"] != old_car_id
    assert after["车"]["color"] == "#333333"
    assert after["人"]["id"] == before["人"]


async def test_delete_label_cascades_annotations(harness: Harness):
    project = await harness.create_project(
        "p-cascade", labels=[{"name": "车", "color": "#ff0000", "type": "rectangle"}]
    )
    label_id = (await harness.list_labels(project_id=project["id"]))[0]["id"]

    task = Task(name="t-cascade", project_id=project["id"], owner_id=harness.bob.id)
    harness.session.add(task)
    await harness.session.flush()
    job = Job(task_id=task.id, start_frame=0, stop_frame=1)
    harness.session.add(job)
    await harness.session.flush()
    shape = LabeledShape(
        job_id=job.id, label_id=label_id, type="rectangle", frame=0, points=[0, 0, 10, 10]
    )
    tag = LabeledTag(job_id=job.id, label_id=label_id, frame=0)
    harness.session.add_all([shape, tag])
    await harness.session.commit()

    response = await harness.client.patch(
        f"/projects/{project['id']}",
        json={"labels": [{"id": label_id, "deleted": True}]},
        headers=harness.auth(harness.bob),
    )
    assert response.status_code == 200, response.text

    assert await harness.session.scalar(select(LabeledShape).where(LabeledShape.id == shape.id)) is None
    assert await harness.session.scalar(select(LabeledTag).where(LabeledTag.id == tag.id)) is None
    assert await harness.session.scalar(select(Label).where(Label.id == label_id)) is None


# --------------------------------------------------------------------------- #
# 权限与跨项目归属校验
# --------------------------------------------------------------------------- #


async def test_label_visibility_and_cross_project_scope(harness: Harness):
    project_a = await harness.create_project(
        "p-a", labels=[{"name": "A标签", "color": "#111111", "type": "rectangle"}]
    )
    project_b = await harness.create_project(
        "p-b", labels=[{"name": "B标签", "color": "#222222", "type": "rectangle"}]
    )
    label_a = (await harness.list_labels(project_id=project_a["id"]))[0]
    label_b = (await harness.list_labels(project_id=project_b["id"]))[0]

    # 无权限用户改标签 -> 404
    response = await harness.client.patch(
        f"/labels/{label_a['id']}",
        json={"name": "被篡改"},
        headers=harness.auth(harness.alice),
    )
    assert response.status_code == 404, response.text

    # 无权限用户 POST /labels -> 404（新增的可见性校验）
    response = await harness.client.post(
        "/labels",
        json={"project_id": project_a["id"], "name": "越权新增"},
        headers=harness.auth(harness.alice),
    )
    assert response.status_code == 404, response.text

    # 无权限用户 DELETE /labels -> 404（新增的可见性校验）
    response = await harness.client.delete(
        f"/labels/{label_a['id']}", headers=harness.auth(harness.alice)
    )
    assert response.status_code == 404, response.text

    # 通过项目 A 的 PATCH 改项目 B 的标签 id -> 404，不改动 B
    response = await harness.client.patch(
        f"/projects/{project_a['id']}",
        json={"labels": [{"id": label_b["id"], "name": "越权改名"}]},
        headers=harness.auth(harness.bob),
    )
    assert response.status_code == 404, response.text
    assert (await harness.list_labels(project_id=project_b["id"]))[0]["name"] == "B标签"

    # 通过项目 A 的 PATCH 删项目 B 的标签 id -> 404
    response = await harness.client.patch(
        f"/projects/{project_a['id']}",
        json={"labels": [{"id": label_b["id"], "deleted": True}]},
        headers=harness.auth(harness.bob),
    )
    assert response.status_code == 404, response.text
    assert len(await harness.list_labels(project_id=project_b["id"])) == 1

    # 属性 id 不属于该标签 -> 404
    response = await harness.client.post(
        "/labels",
        json={
            "project_id": project_a["id"],
            "name": "带属性",
            "type": "rectangle",
            "attributes": [{"name": "x", "input_type": "text", "values": []}],
        },
        headers=harness.auth(harness.bob),
    )
    assert response.status_code == 201, response.text
    created = response.json()
    response = await harness.client.patch(
        f"/labels/{created['id']}",
        json={"attributes": [{"id": 999999999, "name": "y"}]},
        headers=harness.auth(harness.bob),
    )
    assert response.status_code == 404, response.text

    # 可见用户通过 POST /labels 新建、DELETE 删除
    response = await harness.client.post(
        "/labels",
        json={
            "project_id": project_a["id"],
            "name": "手动新增",
            "type": "rectangle",
            "attributes": [
                {"name": "选择", "input_type": "radio", "values": ["是", "否"]}
            ],
        },
        headers=harness.auth(harness.bob),
    )
    assert response.status_code == 201, response.text
    manual = response.json()
    assert manual["attributes"][0]["values"] == ["是", "否"]
    response = await harness.client.delete(
        f"/labels/{manual['id']}", headers=harness.auth(harness.bob)
    )
    assert response.status_code == 204, response.text


# --------------------------------------------------------------------------- #
# 独立任务 / 项目内任务
# --------------------------------------------------------------------------- #


async def test_standalone_task_labels_crud(harness: Harness):
    response = await harness.client.post(
        "/tasks",
        json={
            "name": "独立任务",
            "labels": [
                {
                    "name": "人",
                    "color": "#00ff00",
                    "type": "rectangle",
                    "attributes": [
                        {"name": "姿态", "input_type": "select", "values": ["站", "坐"]}
                    ],
                }
            ],
        },
        headers=harness.auth(harness.bob),
    )
    assert response.status_code == 201, response.text
    task = response.json()
    labels = await harness.list_labels(task_id=task["id"])
    assert [item["name"] for item in labels] == ["人"]
    assert labels[0]["attributes"][0]["values"] == ["站", "坐"]

    # PATCH task 新增标签
    response = await harness.client.patch(
        f"/tasks/{task['id']}",
        json={"labels": [{"name": "车", "color": "#0000ff", "type": "rectangle"}]},
        headers=harness.auth(harness.bob),
    )
    assert response.status_code == 200, response.text
    assert {item["name"] for item in await harness.list_labels(task_id=task["id"])} == {
        "人",
        "车",
    }

    # PATCH /labels/{id} 更新独立任务标签
    label_id = next(
        item["id"]
        for item in await harness.list_labels(task_id=task["id"])
        if item["name"] == "车"
    )
    response = await harness.client.patch(
        f"/labels/{label_id}",
        json={"name": "汽车", "color": "#abcdef"},
        headers=harness.auth(harness.bob),
    )
    assert response.status_code == 200, response.text
    assert response.json()["name"] == "汽车"

    # 通过任务 PATCH 的 deleted=true 删除
    response = await harness.client.patch(
        f"/tasks/{task['id']}",
        json={"labels": [{"id": label_id, "deleted": True}]},
        headers=harness.auth(harness.bob),
    )
    assert response.status_code == 200, response.text
    assert [item["name"] for item in await harness.list_labels(task_id=task["id"])] == ["人"]


async def test_project_task_cannot_manage_own_labels(harness: Harness):
    project = await harness.create_project("p-task-labels")
    pid = project["id"]

    # 创建时携带 labels 与 project_id 互斥 -> 400（对齐 CVAT）
    response = await harness.client.post(
        "/tasks",
        json={
            "project_id": pid,
            "name": "项目任务",
            "labels": [{"name": "任务标签", "type": "rectangle"}],
        },
        headers=harness.auth(harness.bob),
    )
    assert response.status_code == 400, response.text

    # 不带标签可创建
    response = await harness.client.post(
        "/tasks",
        json={"project_id": pid, "name": "项目任务"},
        headers=harness.auth(harness.bob),
    )
    assert response.status_code == 201, response.text
    task = response.json()

    # PATCH 项目内任务的 labels 被忽略（标签仍为空且不报错）
    response = await harness.client.patch(
        f"/tasks/{task['id']}",
        json={"labels": [{"name": "任务标签", "type": "rectangle"}]},
        headers=harness.auth(harness.bob),
    )
    assert response.status_code == 200, response.text
    assert await harness.list_labels(task_id=task["id"]) == []
    rows = list(
        await harness.session.scalars(select(Label).where(Label.task_id == task["id"]))
    )
    assert rows == []


async def test_task_label_create_rolls_back_on_failure(harness: Harness):
    response = await harness.client.post(
        "/tasks",
        json={
            "name": "坏任务",
            "labels": [
                {"name": "合法", "type": "rectangle"},
                {"name": "合法", "type": "rectangle"},
            ],
        },
        headers=harness.auth(harness.bob),
    )
    assert response.status_code == 400, response.text
    rows = list(
        await harness.session.scalars(select(Task).where(Task.name == "坏任务"))
    )
    assert rows == []
