"""列表查询契约（分页 / JSONLogic 过滤 / 搜索 / 排序）的回归测试。

对应三个现场问题：
1. 项目/任务/作业列表需要只返回当前页（默认 10、上限 500）；
2. `page` / `page_size`、`search` / `filter` / `sort` 都要真正作用到 SQL；
3. 项目详情页任务查询经 cvat-core 编成
   `filter={"and":[{"==":[{"var":"project_id"},<id>]}]}` 后，
   后端要按项目过滤并返回该项目自己的 `count`（不再复用「全部任务」的 55 页）。

测试库是开发库 `aihub_dev`（conftest 用保存点回滚），库里可能有真实数据，
所以对结果集的断言都先按唯一 token / project_id 收窄，用「包含/等于该子集」判断。
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import list_query
from app.api.deps import get_current_user
from app.api.v1 import jobs as jobs_api
from app.api.v1 import projects as projects_api
from app.api.v1 import tasks as tasks_api
from app.db.base import get_db
from app.models import Job, Project, Task, User


@dataclass
class Harness:
    client: httpx.AsyncClient
    app: FastAPI
    session: AsyncSession
    current: dict[str, User]

    def as_user(self, user: User) -> None:
        self.current["user"] = user

    async def get(self, url: str, **params: Any) -> httpx.Response:
        return await self.client.get(url, params=params)

    async def user(self, *, role: str = "user") -> User:
        user = User(
            username=f"listq-{uuid.uuid4().hex[:10]}",
            password_hash="x",
            role=role,
        )
        self.session.add(user)
        await self.session.commit()
        return user

    async def project(self, owner: User, name: str, **kwargs: Any) -> Project:
        project = Project(name=name, owner_id=owner.id, **kwargs)
        self.session.add(project)
        await self.session.commit()
        return project

    async def task(self, owner: User, project: Project, name: str, **kwargs: Any) -> Task:
        task = Task(
            name=name,
            project_id=project.id,
            owner_id=owner.id,
            **kwargs,
        )
        self.session.add(task)
        await self.session.commit()
        return task

    async def job(
        self, task: Task, owner: User, **kwargs: Any
    ) -> Job:
        values = {
            "task_id": task.id,
            "start_frame": 0,
            "stop_frame": 0,
            "assignee_id": owner.id,
        }
        values.update(kwargs)
        job = Job(**values)
        self.session.add(job)
        await self.session.commit()
        return job


@pytest.fixture
async def harness(db_session: AsyncSession) -> AsyncIterator[Harness]:
    app = FastAPI()
    app.include_router(projects_api.router)
    app.include_router(tasks_api.router)
    app.include_router(jobs_api.router)
    current: dict[str, User] = {}

    async def _db() -> AsyncIterator[AsyncSession]:
        yield db_session

    async def _current() -> User:
        return current["user"]

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_user] = _current

    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    )
    try:
        yield Harness(client=client, app=app, session=db_session, current=current)
    finally:
        await client.aclose()


def token() -> str:
    return f"lq-{uuid.uuid4().hex[:10]}"


# --------------------------------------------------------------------------- #
# 分页
# --------------------------------------------------------------------------- #


async def test_projects_pagination_default_and_page_slicing(harness: Harness) -> None:
    owner = await harness.user()
    harness.as_user(owner)
    mark = token()
    created = [await harness.project(owner, f"{mark}-{index}") for index in range(12)]

    # 不传 page_size：默认 10 条（CVAT CustomPagination），总数仍是 12
    first = await harness.get("/projects", search=mark)
    assert first.status_code == 200, first.text
    data = first.json()
    assert data["count"] == 12
    assert len(data["results"]) == 10
    # 默认排序 -id（CVAT ordering = "-id"）
    assert [item["id"] for item in data["results"]] == sorted(
        [project.id for project in created], reverse=True
    )[:10]

    second = await harness.get("/projects", search=mark, page=2)
    assert second.status_code == 200, second.text
    body = second.json()
    assert body["count"] == 12
    assert [item["id"] for item in body["results"]] == sorted(
        [project.id for project in created], reverse=True
    )[10:]

    # 超过最后一页：空列表但 count 不变
    beyond = await harness.get("/projects", search=mark, page=9, page_size=2)
    assert beyond.status_code == 200
    assert beyond.json()["count"] == 12
    assert beyond.json()["results"] == []


async def test_page_size_is_validated_and_capped(harness: Harness) -> None:
    owner = await harness.user()
    harness.as_user(owner)
    mark = token()
    await harness.project(owner, f"{mark}-0")

    assert (await harness.get("/projects", page_size=0)).status_code == 422
    assert (await harness.get("/projects", page=0)).status_code == 422
    assert (await harness.get("/projects", page_size="abc")).status_code == 422

    # 超过上限时截断为 500，而不是 422（上游 get_page_size 的 min(page_size, max)）
    assert list_query._effective_page_size(10000) == 500
    assert list_query._effective_page_size(500) == 500
    oversized = await harness.get("/projects", search=mark, page_size=10000)
    assert oversized.status_code == 200, oversized.text
    assert oversized.json()["count"] == 1


# --------------------------------------------------------------------------- #
# 过滤 / 搜索 / 排序（projects）
# --------------------------------------------------------------------------- #


async def test_projects_filter_search_and_sort(harness: Harness) -> None:
    owner = await harness.user()
    harness.as_user(owner)
    # Prevent the random hex suffix or username from matching the second search term.
    mark = token()
    p_a = await harness.project(
        owner, f"{mark}-a", status="validation", assignee_id=owner.id
    )
    p_b = await harness.project(owner, f"{mark}-b", status="annotation")
    p_c = await harness.project(owner, f"{mark}-c", status="validation")

    # 搜索：大小写不敏感 + 多词 AND
    found = await harness.get("/projects", search=mark.upper())
    assert found.status_code == 200
    assert found.json()["count"] == 3
    assert {item["id"] for item in found.json()["results"]} == {p_a.id, p_b.id, p_c.id}

    multi = await harness.get("/projects", search=f"{mark} {mark}-a")
    assert multi.status_code == 200
    assert [item["id"] for item in multi.json()["results"]] == [p_a.id]

    # 排序：name 升 / 降；未知字段静默忽略并回落默认 -id
    asc = await harness.get("/projects", search=mark, sort="name")
    assert [item["name"] for item in asc.json()["results"]] == [
        f"{mark}-a",
        f"{mark}-b",
        f"{mark}-c",
    ]
    desc = await harness.get("/projects", search=mark, sort="-name")
    assert [item["name"] for item in desc.json()["results"]] == [
        f"{mark}-c",
        f"{mark}-b",
        f"{mark}-a",
    ]
    unknown = await harness.get("/projects", search=mark, sort="not_a_field")
    default = await harness.get("/projects", search=mark)
    assert [item["id"] for item in unknown.json()["results"]] == [
        item["id"] for item in default.json()["results"]
    ]

    # JSONLogic 过滤：== / in / ! / 关系字段 assignee(用户名)
    def flt(rules: dict[str, Any]) -> str:
        return json.dumps(rules, ensure_ascii=False)

    by_status = await harness.get(
        "/projects",
        search=mark,
        filter=flt({"and": [{"==": [{"var": "status"}, "validation"]}]}),
    )
    assert by_status.json()["count"] == 2
    assert {item["id"] for item in by_status.json()["results"]} == {p_a.id, p_c.id}

    by_ids = await harness.get(
        "/projects",
        search=mark,
        filter=flt({"in": [{"var": "id"}, [p_a.id, p_b.id]]}),
    )
    assert {item["id"] for item in by_ids.json()["results"]} == {p_a.id, p_b.id}

    not_annotation = await harness.get(
        "/projects",
        search=mark,
        filter=flt({"!": {"==": [{"var": "status"}, "annotation"]}}),
    )
    assert {item["id"] for item in not_annotation.json()["results"]} == {p_a.id, p_c.id}

    by_assignee = await harness.get(
        "/projects",
        search=mark,
        filter=flt({"and": [{"==": [{"var": "assignee"}, owner.username]}]}),
    )
    assert [item["id"] for item in by_assignee.json()["results"]] == [p_a.id]

    # 文本包含（查询构造器 "like" 会编成 in + 字符串 + var）
    like = await harness.get(
        "/projects",
        search=mark,
        filter=flt({"in": ["-c", {"var": "name"}]}),
    )
    assert [item["id"] for item in like.json()["results"]] == [p_c.id]


# --------------------------------------------------------------------------- #
# 任务：问题 3 回归 + 常用过滤/排序
# --------------------------------------------------------------------------- #


async def test_project_tasks_jsonlogic_filter_controls_count_and_pages(harness: Harness) -> None:
    """项目详情页的项目任务分页回归：count 只看该项目，不再等于全部任务。"""
    owner = await harness.user()
    harness.as_user(owner)
    mark = token()
    project_a = await harness.project(owner, f"{mark}-a")
    project_b = await harness.project(owner, f"{mark}-b")
    await harness.task(owner, project_a, f"{mark}-t1", subset="train")
    await harness.task(owner, project_a, f"{mark}-t2", subset="val")
    await harness.task(owner, project_b, f"{mark}-t3", subset="train")

    project_filter = json.dumps(
        {"and": [{"==": [{"var": "project_id"}, project_a.id]}]}
    )
    response = await harness.get(
        "/tasks", filter=project_filter, page=1, page_size=1
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["count"] == 2
    assert len(body["results"]) == 1
    assert body["results"][0]["project_id"] == project_a.id

    page2 = await harness.get("/tasks", filter=project_filter, page=2, page_size=1)
    assert page2.status_code == 200
    assert page2.json()["count"] == 2
    assert len(page2.json()["results"]) == 1
    assert page2.json()["results"][0]["project_id"] == project_a.id
    assert page2.json()["results"][0]["id"] != body["results"][0]["id"]

    # 原有 project_id 查询参数继续生效，且与 filter 可叠加
    legacy = await harness.get("/tasks", project_id=project_a.id)
    assert legacy.status_code == 200
    assert legacy.json()["count"] == 2

    # camelCase 变量名同样识别（core / 旧筛选配置可能发）
    camel = await harness.get(
        "/tasks",
        filter=json.dumps({"and": [{"==": [{"var": "projectId"}, project_b.id]}]}),
    )
    assert camel.status_code == 200
    assert camel.json()["count"] == 1
    assert camel.json()["results"][0]["project_id"] == project_b.id


async def test_tasks_filter_operators_search_sort(harness: Harness) -> None:
    owner = await harness.user()
    harness.as_user(owner)
    mark = token()
    project = await harness.project(owner, f"{mark}-proj")
    t_train = await harness.task(
        owner, project, f"{mark}-alpha", subset="train", status="annotation"
    )
    t_val = await harness.task(
        owner, project, f"{mark}-beta", subset="val", status="completed"
    )
    t_pct = await harness.task(
        owner, project, f"{mark}-100%_x", subset="test", status="annotation"
    )

    project_rule = {"==": [{"var": "project_id"}, project.id]}

    def flt(*rules: dict[str, Any]) -> str:
        return json.dumps({"and": [project_rule, *rules]})

    subset = await harness.get(
        "/tasks", filter=flt({"==": [{"var": "subset"}, "train"]})
    )
    assert [item["id"] for item in subset.json()["results"]] == [t_train.id]

    or_rule = await harness.get(
        "/tasks",
        filter=flt(
            {
                "or": [
                    {"==": [{"var": "subset"}, "train"]},
                    {"==": [{"var": "subset"}, "val"]},
                ]
            }
        ),
    )
    assert {item["id"] for item in or_rule.json()["results"]} == {t_train.id, t_val.id}

    not_completed = await harness.get(
        "/tasks",
        filter=flt({"!": {"==": [{"var": "status"}, "completed"]}}),
    )
    assert {item["id"] for item in not_completed.json()["results"]} == {
        t_train.id,
        t_pct.id,
    }

    between = await harness.get(
        "/tasks",
        filter=flt(
            {
                "<=": [
                    "2000-01-01",
                    {"var": "updated_date"},
                    "2100-01-01T00:00:00Z",
                ]
            }
        ),
    )
    assert between.status_code == 200, between.text
    assert between.json()["count"] == 3

    # 任务只有图片：dimension/mode 以常量参与过滤
    image_only = await harness.get(
        "/tasks",
        filter=flt(
            {"==": [{"var": "dimension"}, "2d"]},
            {"==": [{"var": "mode"}, "annotation"]},
        ),
    )
    assert image_only.json()["count"] == 3
    no_3d = await harness.get(
        "/tasks", filter=flt({"==": [{"var": "dimension"}, "3d"]})
    )
    assert no_3d.json()["count"] == 0

    # 搜索：包含匹配大小写不敏感；% 和 _ 按字面量处理（不会被当通配符）
    searched = await harness.get("/tasks", search=f"{mark.upper()} BETA")
    assert [item["id"] for item in searched.json()["results"]] == [t_val.id]
    escaped = await harness.get("/tasks", search=f"{mark} 100%_")
    assert escaped.status_code == 200
    assert [item["id"] for item in escaped.json()["results"]] == [t_pct.id]

    # 排序：等价 join 字段 project_name / 默认 -id / 多字段
    by_name = await harness.get(
        "/tasks",
        filter=flt(),
        sort="name",
    )
    assert [item["id"] for item in by_name.json()["results"]] == sorted(
        [t_train.id, t_val.id, t_pct.id],
        key=lambda task_id: {
            t_train.id: f"{mark}-alpha",
            t_val.id: f"{mark}-beta",
            t_pct.id: f"{mark}-100%_x",
        }[task_id],
    )
    by_name_desc = await harness.get("/tasks", filter=flt(), sort="-name")
    assert [item["name"] for item in by_name_desc.json()["results"]] == [
        f"{mark}-beta",
        f"{mark}-alpha",
        f"{mark}-100%_x",
    ]
    by_project = await harness.get(
        "/tasks", filter=flt(), sort="-project_name,id"
    )
    assert by_project.status_code == 200
    assert by_project.json()["count"] == 3


@pytest.mark.parametrize(
    "rule",
    [
        {"var": " "},
        {"==": [{"var": "id"}, 2**63]},
        {"<": [{"var": "updated_date"}, 10**30]},
        {"==": [{"var": "dimension"}, {"var": []}]},
        {"in": [{"var": "mode"}, ["annotation", {}]]},
        {"in": [{"var": "name"}, "foo"]},
        {"in": [["foo"], {"var": "name"}]},
        {"in": [True, {"var": "name"}]},
        {"in": ["bad\x00value", {"var": "name"}]},
        {"==": [{"var": "name"}, "\ud800"]},
    ],
)
async def test_invalid_filter_operands(harness: Harness, rule: dict) -> None:
    harness.as_user(await harness.user())
    response = await harness.get("/tasks", filter=json.dumps(rule))
    assert response.status_code == 422, response.text
    assert response.json()["detail"]


async def test_filter_errors_are_422_not_500(harness: Harness) -> None:
    owner = await harness.user()
    harness.as_user(owner)

    malformed = await harness.get("/tasks", filter="{not-json")
    assert malformed.status_code == 422, malformed.text

    unknown_field = await harness.get(
        "/tasks", filter=json.dumps({"==": [{"var": "no_such_field"}, 1]})
    )
    assert unknown_field.status_code == 422, unknown_field.text
    assert "no_such_field" in unknown_field.json()["detail"]

    unknown_op = await harness.get(
        "/tasks", filter=json.dumps({"===": [{"var": "id"}, 1]})
    )
    assert unknown_op.status_code == 422, unknown_op.text

    bad_int = await harness.get(
        "/tasks", filter=json.dumps({"==": [{"var": "project_id"}, "abc"]})
    )
    assert bad_int.status_code == 422, bad_int.text

    bad_date = await harness.get(
        "/tasks",
        filter=json.dumps({"==": [{"var": "updated_date"}, "not-a-date"]}),
    )
    assert bad_date.status_code == 422, bad_date.text

    empty = await harness.get("/tasks", filter="{}")
    assert empty.status_code == 422, empty.text

    # 空串按「没有 filter」处理（上游 JsonLogicFilter 对空值直接跳过）
    blank = await harness.get("/tasks", filter="")
    assert blank.status_code == 200, blank.text


# --------------------------------------------------------------------------- #
# 作业
# --------------------------------------------------------------------------- #


async def test_jobs_filter_search_sort_and_legacy_params(harness: Harness) -> None:
    owner = await harness.user()
    harness.as_user(owner)
    mark = token()
    project = await harness.project(owner, f"{mark}-proj")
    other_mark = token()
    other_project = await harness.project(owner, f"{other_mark}-proj")
    task_one = await harness.task(owner, project, f"{mark}-task1")
    task_two = await harness.task(owner, project, f"{mark}-task2")
    other_task = await harness.task(owner, other_project, f"{other_mark}-task")

    job_new = await harness.job(task_one, owner, state="new", stage="annotation")
    job_done = await harness.job(
        task_one, owner, state="completed", stage="acceptance", type="ground_truth"
    )
    job_progress = await harness.job(
        task_two, owner, state="in progress", stage="validation"
    )
    await harness.job(other_task, owner, state="new", stage="annotation")

    project_rule = {"==": [{"var": "project_id"}, project.id]}
    filtered = await harness.get(
        "/jobs", filter=json.dumps({"and": [project_rule]})
    )
    assert filtered.status_code == 200, filtered.text
    body = filtered.json()
    assert body["count"] == 3
    assert {item["id"] for item in body["results"]} == {
        job_new.id,
        job_done.id,
        job_progress.id,
    }
    # 默认排序 -id
    assert [item["id"] for item in body["results"]] == sorted(
        [job_new.id, job_done.id, job_progress.id], reverse=True
    )

    # 分页
    page = await harness.get(
        "/jobs", filter=json.dumps({"and": [project_rule]}), page=2, page_size=2
    )
    assert page.json()["count"] == 3
    assert len(page.json()["results"]) == 1

    # 原有查询参数：task_id / type=ground_truth（兼容 core 探测）
    by_task = await harness.get("/jobs", task_id=task_two.id)
    assert [item["id"] for item in by_task.json()["results"]] == [job_progress.id]
    gt = await harness.get("/jobs", type="ground_truth")
    assert [item["id"] for item in gt.json()["results"]] == [job_done.id]

    # 过滤：state 列表 / task_name 包含 / project_name 等于 / 关系字段 assignee
    states = await harness.get(
        "/jobs",
        filter=json.dumps(
            {
                "and": [
                    project_rule,
                    {"in": [{"var": "state"}, ["completed", "in progress"]]},
                ]
            }
        ),
    )
    assert {item["id"] for item in states.json()["results"]} == {
        job_done.id,
        job_progress.id,
    }

    by_task_name = await harness.get(
        "/jobs",
        filter=json.dumps(
            {"and": [project_rule, {"in": ["task2", {"var": "task_name"}]}]}
        ),
    )
    assert [item["id"] for item in by_task_name.json()["results"]] == [job_progress.id]

    by_project_name = await harness.get(
        "/jobs",
        filter=json.dumps(
            {"and": [{"==": [{"var": "project_name"}, f"{mark}-proj"]}]}
        ),
    )
    assert by_project_name.json()["count"] == 3

    by_assignee = await harness.get(
        "/jobs",
        filter=json.dumps(
            {"and": [project_rule, {"==": [{"var": "assignee"}, owner.username]}]}
        ),
    )
    assert by_assignee.json()["count"] == 3

    # 3 参数 between 用 camelCase 字段别名（task-page 的旧筛选配置发 updatedDate）
    between = await harness.get(
        "/jobs",
        filter=json.dumps(
            {
                "and": [
                    project_rule,
                    {"<=": ["2000-01-01", {"var": "updatedDate"}, "2100-01-01"]},
                ]
            }
        ),
    )
    assert between.status_code == 200, between.text
    assert between.json()["count"] == 3

    # 搜索：任务/项目名/负责人；唯一 mark 只命中本项目 3 个作业
    searched = await harness.get("/jobs", search=mark)
    assert searched.status_code == 200, searched.text
    assert {item["id"] for item in searched.json()["results"]} == {
        job_new.id,
        job_done.id,
        job_progress.id,
    }

    # 排序：task_name（跨表子查询）与 state
    sorted_by_task = await harness.get(
        "/jobs", filter=json.dumps({"and": [project_rule]}), sort="task_name"
    )
    task_names = [item["task_id"] for item in sorted_by_task.json()["results"]]
    assert task_names[0] == task_one.id and task_names[-1] == task_two.id
    unknown_sort = await harness.get(
        "/jobs", filter=json.dumps({"and": [project_rule]}), sort="nope"
    )
    assert [item["id"] for item in unknown_sort.json()["results"]] == [
        item["id"] for item in body["results"]
    ]


# --------------------------------------------------------------------------- #
# 权限：过滤不能绕过可见性
# --------------------------------------------------------------------------- #


async def test_filters_cannot_bypass_visibility(harness: Harness) -> None:
    owner = await harness.user()
    stranger = await harness.user()
    harness.as_user(owner)
    mark = token()
    project = await harness.project(owner, f"{mark}-proj", status="validation")
    task = await harness.task(owner, project, f"{mark}-task", subset="train")
    await harness.job(task, owner, state="new")
    admin = await harness.user(role="superuser")

    project_filter = json.dumps(
        {"and": [{"==": [{"var": "project_id"}, project.id]}]}
    )
    # owner 自己可见
    assert (await harness.get("/tasks", filter=project_filter)).json()["count"] == 1
    assert (await harness.get("/jobs", filter=project_filter)).json()["count"] == 1
    assert (await harness.get("/projects", search=mark)).json()["count"] == 1

    # 无关用户：即便显式按 project_id 过滤也拿不到任何行
    harness.as_user(stranger)
    assert (await harness.get("/projects", search=mark)).json()["count"] == 0
    denied_tasks = await harness.get("/tasks", filter=project_filter)
    assert denied_tasks.status_code == 200
    assert denied_tasks.json() == {
        "count": 0,
        "next": None,
        "previous": None,
        "results": [],
    }
    denied_jobs = await harness.get("/jobs", filter=project_filter)
    assert denied_jobs.status_code == 200
    assert denied_jobs.json()["count"] == 0

    # 超级管理员不受可见性限制
    harness.as_user(admin)
    assert (await harness.get("/tasks", filter=project_filter)).json()["count"] == 1
    assert (await harness.get("/jobs", filter=project_filter)).json()["count"] == 1
    assert (await harness.get("/projects", search=mark)).json()["count"] == 1
