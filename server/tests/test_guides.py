"""标注指南与指南图片（``/api/guides``、``/api/assets``）的契约测试。

对齐的上游实现：``cvat/apps/engine/views.py::AnnotationGuidesViewSet`` /
``::AssetsViewSet``、``cvat/apps/engine/serializers.py::AssetReadSerializer``。

分两层：

1. **纯函数层**（不需要数据库）：魔数识别、文件名清洗、磁盘路径不越界、可见性判定、
   ``AssetOut`` 的对外字段名、本地化文案齐备。
2. **HTTP 层**（需要可连接的 PostgreSQL）：用 ``httpx.ASGITransport`` 直接打 ASGI 应用，
   会话绑在一个外层事务里、``join_transaction_mode="create_savepoint"``，
   测试结束整体回滚 —— 不会在开发库里留脏数据；上传文件写到 ``tmp_path``，随 pytest 清理。

为什么 HTTP 层用 ``httpx.AsyncClient`` 而不是 ``TestClient``：``TestClient`` 会在自己的
事件循环里跑应用，asyncpg 连接不能跨事件循环使用，会出现 "attached to a different loop"。
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.api.v1 import guides as guides_api
from app.api.v1 import projects as projects_api
from app.api.v1 import tasks as tasks_api
from app.core.config import settings
from app.db.base import get_db
from app.locales.messages import MESSAGES
from app.models import AnnotationGuide, GuideAsset, Project, Task, User
from app.schemas.engine import TaskOut
from app.schemas.guide import AssetOut
from app.services import guides as guide_storage

PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + b"\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00"
)
JPEG_BYTES = b"\xff\xd8\xff\xe0" + b"\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
SVG_BYTES = b'<svg xmlns="http://www.w3.org/2000/svg"></svg>'


# --------------------------------------------------------------------------- #
# 纯函数层
# --------------------------------------------------------------------------- #


def test_sniff_mime_recognizes_every_allowed_type():
    assert guide_storage.sniff_mime(PNG_BYTES[:16]) == "image/png"
    assert guide_storage.sniff_mime(JPEG_BYTES[:16]) == "image/jpeg"
    assert guide_storage.sniff_mime(b"GIF87a....") == "image/gif"
    assert guide_storage.sniff_mime(b"GIF89a....") == "image/gif"
    assert guide_storage.sniff_mime(b"RIFF\x00\x00\x00\x00WEBPVP8 ") == "image/webp"


def test_sniff_mime_rejects_non_images():
    """SVG 是文本但浏览器能执行脚本，上游也不在白名单里；其余任意字节一律不认。"""
    assert guide_storage.sniff_mime(SVG_BYTES[:16]) is None
    assert guide_storage.sniff_mime(b"PK\x03\x04") is None
    assert guide_storage.sniff_mime(b"") is None
    # 魔数必须从头匹配：前缀不对就不算（避免把任意二进制误判成图片）
    assert guide_storage.sniff_mime(b"x" + PNG_BYTES[:15]) is None


def test_safe_filename_strips_path_and_control_chars():
    assert guide_storage.safe_filename("../../etc/passwd") == "passwd"
    # Windows 上是 WindowsPath，反斜杠已被 Path.name 处理掉；POSIX 上由下面的字符过滤处理。
    # 两种平台都要求：结果里不能留下任何路径分隔符。
    windows = guide_storage.safe_filename("C:\\Windows\\evil.png")
    assert windows.endswith("evil.png")
    assert "/" not in windows and "\\" not in windows
    assert guide_storage.safe_filename("a/b/c.png") == "c.png"
    assert guide_storage.safe_filename("bad\x00name.png") == "badname.png"
    assert len(guide_storage.safe_filename("x" * 500)) == 120


def test_safe_filename_falls_back_for_empty_input():
    for raw in (None, "", "   ", ".", "..", "/"):
        cleaned = guide_storage.safe_filename(raw)
        assert cleaned, f"{raw!r} 必须回退成非空文件名"
        assert "/" not in cleaned and "\\" not in cleaned


def test_asset_path_never_escapes_root(tmp_path, monkeypatch):
    """目录名是服务端生成的 UUID，用户文件名只当基名，所以拼不出上级路径。"""
    monkeypatch.setattr(settings, "guides_root", str(tmp_path), raising=False)
    asset_id = guide_storage.new_asset_id()
    path = guide_storage.asset_path(asset_id, "../../../../etc/passwd")
    assert path.parent == tmp_path / asset_id
    assert path.name == "passwd"


def _user(uid: int, role: str = "user") -> User:
    return User(id=uid, username=f"u{uid}", password_hash="x", role=role)


def test_can_access_matches_project_visibility():
    """与 projects/tasks 的可见性一致：超管 / owner / assignee 可见，其他人不可见。"""
    owner = _user(1)
    assignee = _user(2)
    stranger = _user(3)
    admin = _user(4, role="superuser")
    project = Project(id=10, name="p", owner_id=owner.id, assignee_id=assignee.id)
    task = Task(id=20, name="t", project_id=project.id, owner_id=owner.id)
    task_assignee = _user(5)
    task.assignee_id = task_assignee.id

    assert guides_api._can_access(admin, None, None) is True
    assert guides_api._can_access(owner, project, None) is True
    assert guides_api._can_access(assignee, project, None) is True
    assert guides_api._can_access(task_assignee, project, task) is True
    assert guides_api._can_access(stranger, project, task) is False
    # 任务不挂在项目上时只看任务本身的 owner / assignee
    assert guides_api._can_access(owner, None, task) is True
    assert guides_api._can_access(stranger, None, task) is False


def test_asset_out_exposes_upstream_field_names():
    """``AssetReadSerializer`` 对外是 ``uuid`` / ``created_date``，不是 ``id`` / ``created_at``。"""
    payload = {
        "id": "6f1c0a9e-0000-4000-8000-000000000000",
        "filename": "a.png",
        "created_at": "2026-01-02T03:04:05Z",
        "owner": None,
        "guide_id": 7,
    }
    out = AssetOut.model_validate(payload)
    dumped = out.model_dump(mode="json")
    assert dumped["uuid"] == payload["id"]
    assert "id" not in dumped
    assert dumped["created_date"].startswith("2026-01-02T03:04:05")
    assert dumped["guide_id"] == 7


@pytest.mark.parametrize(
    "key",
    [
        "guide.not_found",
        "guide.target_required",
        "guide.already_exists",
        "asset.not_found",
        "asset.too_large",
        "asset.unsupported_type",
        "asset.max_count",
    ],
)
def test_new_messages_have_both_locales(key):
    entry = MESSAGES[key]
    assert entry["zh"].strip() and entry["en"].strip()


# --------------------------------------------------------------------------- #
# HTTP 层（需要 PostgreSQL；连不上就跳过，不让整个套件变红）
# --------------------------------------------------------------------------- #


@dataclass
class Harness:
    client: httpx.AsyncClient
    app: FastAPI
    session: AsyncSession
    users: dict[str, User]
    project: Project
    other_project: Project
    task: Task

    def as_user(self, name: str) -> None:
        """切换当前登录人（模拟不同账号打同一批接口）。"""
        user = self.users[name]

        async def _current() -> User:
            return user

        self.app.dependency_overrides[get_current_user] = _current

    async def create_guide(self, **payload) -> httpx.Response:
        return await self.client.post("/guides", json=payload)

    async def upload(self, guide_id: int, content: bytes = PNG_BYTES, mime: str = "image/png"):
        return await self.client.post(
            "/assets",
            data={"guide_id": str(guide_id)},
            files={"file": ("tiny.png", content, mime)},
        )


@pytest.fixture
async def harness(tmp_path, monkeypatch, db_session: AsyncSession) -> AsyncIterator[Harness]:
    """在共享的「回滚会话」上搭一个只挂 guides 路由的最小应用。"""
    monkeypatch.setattr(settings, "guides_root", str(tmp_path / "guides"), raising=False)
    session = db_session

    owner = User(username=f"owner-{uuid.uuid4().hex[:8]}", password_hash="x", role="user")
    stranger = User(username=f"stranger-{uuid.uuid4().hex[:8]}", password_hash="x", role="user")
    admin = User(username=f"admin-{uuid.uuid4().hex[:8]}", password_hash="x", role="superuser")
    session.add_all([owner, stranger, admin])
    await session.commit()

    project = Project(name="p-guide", owner_id=owner.id)
    other_project = Project(name="p-other", owner_id=stranger.id)
    session.add_all([project, other_project])
    await session.commit()
    task = Task(name="t-guide", project_id=project.id, owner_id=owner.id)
    session.add(task)
    await session.commit()

    app = FastAPI()
    app.include_router(guides_api.router)

    async def _db() -> AsyncIterator[AsyncSession]:
        yield session

    app.dependency_overrides[get_db] = _db

    users = {"owner": owner, "stranger": stranger, "admin": admin}
    harness = Harness(
        client=httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test"),
        app=app,
        session=session,
        users=users,
        project=project,
        other_project=other_project,
        task=task,
    )
    harness.as_user("owner")
    try:
        yield harness
    finally:
        await harness.client.aclose()


async def test_guide_crud_round_trip(harness: Harness):
    created = await harness.create_guide(project_id=harness.project.id, markdown="# 标题")
    assert created.status_code == 201, created.text
    guide = created.json()
    assert guide["project_id"] == harness.project.id
    assert guide["task_id"] is None
    assert guide["markdown"] == "# 标题"
    assert guide["created_date"] and guide["updated_date"]

    fetched = await harness.client.get(f"/guides/{guide['id']}")
    assert fetched.status_code == 200
    assert fetched.json()["markdown"] == "# 标题"

    patched = await harness.client.patch(f"/guides/{guide['id']}", json={"markdown": "改过"})
    assert patched.status_code == 200
    assert patched.json()["markdown"] == "改过"

    deleted = await harness.client.delete(f"/guides/{guide['id']}")
    assert deleted.status_code == 204
    assert (await harness.client.get(f"/guides/{guide['id']}")).status_code == 404


async def test_task_guide_does_not_require_project(harness: Harness):
    """无项目归属的任务同样能挂指南（前端任务详情页的「标注指南」入口）。"""
    orphan = Task(name="t-orphan", project_id=None, owner_id=harness.users["owner"].id)
    harness.session.add(orphan)
    await harness.session.commit()

    created = await harness.create_guide(task_id=orphan.id)
    assert created.status_code == 201, created.text
    assert created.json()["project_id"] is None
    assert created.json()["task_id"] == orphan.id


async def test_guide_requires_exactly_one_target(harness: Harness):
    neither = await harness.create_guide(markdown="x")
    assert neither.status_code == 400
    both = await harness.create_guide(project_id=harness.project.id, task_id=harness.task.id)
    assert both.status_code == 400
    for response in (neither, both):
        assert "project_id" in response.json()["detail"]


async def test_guide_missing_target_is_400_not_500(harness: Harness):
    assert (await harness.create_guide(project_id=999_999_999)).status_code == 400
    assert (await harness.create_guide(task_id=999_999_999)).status_code == 400


async def test_guide_is_one_per_object(harness: Harness):
    assert (await harness.create_guide(project_id=harness.project.id)).status_code == 201
    duplicate = await harness.create_guide(project_id=harness.project.id)
    assert duplicate.status_code == 400


async def test_guide_hidden_from_unrelated_user(harness: Harness):
    """无权限按 404 处理（与 projects/tasks 一致，避免枚举存在性）。"""
    guide_id = (await harness.create_guide(project_id=harness.project.id)).json()["id"]

    harness.as_user("stranger")
    assert (await harness.client.get(f"/guides/{guide_id}")).status_code == 404
    assert (await harness.client.patch(f"/guides/{guide_id}", json={"markdown": "x"})).status_code == 404
    assert (await harness.client.delete(f"/guides/{guide_id}")).status_code == 404
    # 也不能给别人的项目建指南
    assert (await harness.create_guide(project_id=harness.project.id)).status_code == 404

    harness.as_user("admin")
    assert (await harness.client.get(f"/guides/{guide_id}")).status_code == 200


async def test_asset_upload_download_delete(harness: Harness):
    guide_id = (await harness.create_guide(project_id=harness.project.id)).json()["id"]

    uploaded = await harness.upload(guide_id)
    assert uploaded.status_code == 201, uploaded.text
    asset = uploaded.json()
    assert asset["guide_id"] == guide_id
    assert asset["filename"] == "tiny.png"
    assert asset["owner"]["username"] == harness.users["owner"].username
    uuid.UUID(asset["uuid"])  # 必须是合法 UUID

    stored = settings.assets_root / asset["uuid"] / "tiny.png"
    assert stored.exists() and stored.read_bytes() == PNG_BYTES

    downloaded = await harness.client.get(f"/assets/{asset['uuid']}")
    assert downloaded.status_code == 200
    assert downloaded.headers["content-type"] == "image/png"
    # 上游同样带这条：即便白名单图片里塞了脚本，浏览器也不执行
    assert downloaded.headers["content-security-policy"] == "default-src 'none'; sandbox"
    # 禁止浏览器嗅探/猜测类型（nginx 全局也加了，这里保证直连后端时同样有）
    assert downloaded.headers["x-content-type-options"] == "nosniff"
    assert downloaded.content == PNG_BYTES

    assert (await harness.client.delete(f"/assets/{asset['uuid']}")).status_code == 204
    assert (await harness.client.get(f"/assets/{asset['uuid']}")).status_code == 404
    assert not stored.exists()


async def test_asset_rejects_non_image_content(harness: Harness):
    guide_id = (await harness.create_guide(project_id=harness.project.id)).json()["id"]

    svg = await harness.upload(guide_id, SVG_BYTES, "image/png")
    assert svg.status_code == 400
    assert "不支持" in svg.json()["detail"]
    # 声明与内容不符（把 jpeg 改名成 png）同样拒绝
    mismatch = await harness.upload(guide_id, JPEG_BYTES, "image/png")
    assert mismatch.status_code == 400


async def test_asset_accepts_octet_stream_with_valid_magic(harness: Harness):
    """curl / 部分客户端会把图片声明成 octet-stream：声明不可信，以内容为准。"""
    guide_id = (await harness.create_guide(project_id=harness.project.id)).json()["id"]
    uploaded = await harness.upload(guide_id, PNG_BYTES, "application/octet-stream")
    assert uploaded.status_code == 201, uploaded.text
    assert uploaded.json()["guide_id"] == guide_id


async def test_asset_content_type_follows_content_not_filename(harness: Harness):
    """文件名后缀不参与安全判定：下载时一律按上传时嗅探出的真实类型回 Content-Type。

    存盘用的是「服务端 UUID 目录 + 清洗后的基名」，后缀只是展示用；真正要保证的是
    浏览器不会把图片当别的类型解析（配 nosniff）。
    """
    guide_id = (await harness.create_guide(project_id=harness.project.id)).json()["id"]
    uploaded = await harness.client.post(
        "/assets",
        data={"guide_id": str(guide_id)},
        files={"file": ("note.txt", PNG_BYTES, "image/png")},
    )
    assert uploaded.status_code == 201, uploaded.text
    asset = uploaded.json()
    assert asset["filename"] == "note.txt"

    downloaded = await harness.client.get(f"/assets/{asset['uuid']}")
    assert downloaded.status_code == 200
    assert downloaded.headers["content-type"] == "image/png"
    assert downloaded.headers["x-content-type-options"] == "nosniff"


async def test_asset_download_sniffs_when_mime_is_missing(harness: Harness):
    """历史数据 mime 为空时现场嗅探文件头，绝不让 Starlette 按后缀猜类型。"""
    guide_id = (await harness.create_guide(project_id=harness.project.id)).json()["id"]
    asset = (await harness.upload(guide_id)).json()

    row = await harness.session.get(GuideAsset, asset["uuid"])
    assert row is not None
    row.mime = ""
    await harness.session.commit()

    downloaded = await harness.client.get(f"/assets/{asset['uuid']}")
    assert downloaded.status_code == 200
    assert downloaded.headers["content-type"] == "image/png"


async def test_asset_size_limit(harness: Harness, monkeypatch):
    monkeypatch.setattr(settings, "asset_max_size_mb", 1, raising=False)
    guide_id = (await harness.create_guide(project_id=harness.project.id)).json()["id"]
    too_big = PNG_BYTES + b"\x00" * (1024 * 1024)
    response = await harness.upload(guide_id, too_big, "image/png")
    assert response.status_code == 400
    assert "1 MB" in response.json()["detail"]
    # 超限的文件不能落盘
    assert not list(settings.assets_root.glob("*/tiny.png"))


async def test_asset_count_limit(harness: Harness, monkeypatch):
    monkeypatch.setattr(settings, "asset_max_count_per_guide", 1, raising=False)
    guide_id = (await harness.create_guide(project_id=harness.project.id)).json()["id"]
    assert (await harness.upload(guide_id)).status_code == 201
    second = await harness.upload(guide_id)
    assert second.status_code == 400
    assert second.json()["detail"] == MESSAGES["asset.max_count"]["zh"]
    # 被拒的那次不能留下文件
    assert len(list(settings.assets_root.glob("*/tiny.png"))) == 1


async def test_asset_hidden_from_unrelated_user(harness: Harness):
    guide_id = (await harness.create_guide(project_id=harness.project.id)).json()["id"]
    asset_id = (await harness.upload(guide_id)).json()["uuid"]

    harness.as_user("stranger")
    assert (await harness.client.get(f"/assets/{asset_id}")).status_code == 404
    assert (await harness.client.delete(f"/assets/{asset_id}")).status_code == 404
    # 也不能往别人的指南里塞图片
    assert (await harness.upload(guide_id)).status_code == 404

    harness.as_user("admin")
    assert (await harness.client.get(f"/assets/{asset_id}")).status_code == 200


async def test_deleting_guide_removes_asset_files(harness: Harness):
    guide_id = (await harness.create_guide(project_id=harness.project.id)).json()["id"]
    asset = (await harness.upload(guide_id)).json()
    stored = settings.assets_root / asset["uuid"] / asset["filename"]
    assert stored.exists()

    assert (await harness.client.delete(f"/guides/{guide_id}")).status_code == 204
    assert not stored.exists()
    # 行随指南级联删除
    remaining = await harness.session.get(GuideAsset, asset["uuid"])
    assert remaining is None


async def test_project_json_carries_guide_id(harness: Harness):
    """前端靠 ``guide_id`` 判断「有没有指南」，缺字段会去请求 /api/guides/undefined。"""
    before = await projects_api._attach_extras(harness.session, [harness.project])
    assert before[0].guide_id is None

    guide_id = (await harness.create_guide(project_id=harness.project.id)).json()["id"]
    after = await projects_api._attach_extras(harness.session, [harness.project])
    assert after[0].guide_id == guide_id
    # 别人的项目不受影响，且不产生 N+1（一次批量查询）
    others = await projects_api._attach_extras(harness.session, [harness.other_project])
    assert others[0].guide_id is None


async def test_task_json_carries_guide_id(harness: Harness):
    """任务侧同构：``TaskOut.guide_id`` 缺失时前端会去请求 /api/guides/undefined。"""
    await tasks_api._attach_guide_ids([harness.task], harness.session)
    assert harness.task.guide_id is None
    assert TaskOut.model_validate(harness.task).guide_id is None

    guide_id = (await harness.create_guide(task_id=harness.task.id)).json()["id"]
    fresh = await harness.session.get(Task, harness.task.id)
    await tasks_api._attach_guide_ids([fresh], harness.session)
    assert fresh.guide_id == guide_id
    assert TaskOut.model_validate(fresh).guide_id == guide_id
    # 批量一次查询即可，两个任务各自取值互不干扰
    await tasks_api._attach_guide_ids([harness.task, fresh], harness.session)
    assert harness.task.guide_id == guide_id


async def test_guide_row_is_bound_to_exactly_one_target(harness: Harness):
    """数据库层也有约束兜底：两个归属都为空或都有值时插不进去。"""
    harness.session.add(AnnotationGuide(project_id=None, task_id=None, markdown="x"))
    with pytest.raises(IntegrityError):
        await harness.session.commit()
    await harness.session.rollback()
