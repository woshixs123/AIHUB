"""基座权重目录（``GET /api/trainings/base-models``）与下载（``POST .../download``）的契约。

要守住的三件事：

1. **目录是静态表**：镜像可能没装 train extra（``INSTALL_TRAIN=0``），那里 import
   ultralytics 会直接失败，所以接口不能在运行时去问 ultralytics 要列表。
2. **不落到 cwd**：权重必须落在 ``models_root``。旧实现里 ``config["base_model"]``
   是裸文件名，ultralytics 找不到就下载到进程工作目录（仓库根的 ``server/``）。
3. **幂等**：文件已在就直接返回，连点下载按钮不会触发第二次网络请求。
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.api.v1 import trainings
from app.core.config import settings
from app.db.base import get_db
from app.models import User
from app.services import base_models

# --------------------------------------------------------------------------- #
# 目录（纯函数层）
# --------------------------------------------------------------------------- #


def test_catalog_marks_yolo11_as_builtin():
    builtin = {item.name for item in base_models.CATALOG if item.builtin}
    assert builtin == {
        "yolo11n.pt", "yolo11s.pt", "yolo11m.pt", "yolo11l.pt", "yolo11x.pt",
        "yolo11n-seg.pt", "yolo11s-seg.pt", "yolo11m-seg.pt", "yolo11l-seg.pt", "yolo11x-seg.pt",
    }


def test_catalog_covers_all_five_tasks():
    names = {item.name for item in base_models.CATALOG}
    # 分割模型：标注是多边形，分割训练要能选到
    assert {"yolo26n-seg.pt", "yolov8x-seg.pt", "yolov9c-seg.pt"} <= names
    # 老版本检测模型：按需下载
    assert {"yolov5nu.pt", "yolov10x.pt", "yolo12m.pt"} <= names
    # 阶段 16：把姿态 / 旋转框 / 分类也补进目录（YOLO11 与 YOLO26 全系列都有）
    assert {"yolo11n-pose.pt", "yolo11n-obb.pt", "yolo11n-cls.pt"} <= names
    assert {"yolo26x-pose.pt", "yolo26x-obb.pt", "yolov8m-cls.pt"} <= names
    # 上游没有发过的组合不该凭空出现（yolo12 没有 seg/pose/obb/cls、v10 只有检测）
    assert "yolo12n-seg.pt" not in names
    assert "yolov10n-seg.pt" not in names
    assert "yolov10n-pose.pt" not in names
    # v9 只有 c/e 有分割
    assert "yolov9t-seg.pt" not in names


def test_catalog_has_unique_names_and_valid_tasks():
    names = [item.name for item in base_models.CATALOG]
    assert len(names) == len(set(names))
    assert {item.task for item in base_models.CATALOG} == {
        "detect", "segment", "pose", "obb", "classify",
    }
    # 98 项 = 各家族真实发布的四类任务组合，改目录必须同步改这里
    assert len(base_models.CATALOG) == 98



def test_label_formatting():
    assert base_models.BY_NAME["yolo11n.pt"].label == "YOLO11n"
    assert base_models.BY_NAME["yolo11n-seg.pt"].label == "YOLO11n-seg"
    assert base_models.BY_NAME["yolo11n-pose.pt"].label == "YOLO11n-pose"
    assert base_models.BY_NAME["yolo11n-obb.pt"].label == "YOLO11n-obb"
    assert base_models.BY_NAME["yolo11n-cls.pt"].label == "YOLO11n-cls"
    assert base_models.BY_NAME["yolov5nu.pt"].label == "YOLOv5N"
    assert base_models.BY_NAME["yolov9t.pt"].label == "YOLOv9t"


def test_resolve_rejects_unknown_and_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "models_root", str(tmp_path), raising=False)
    # 内置目录也要隔离：开发机 server/builtin_models 里真有 yolo11n.pt，
    # 否则「内置都没有 → base_missing」这条断言会因为本机权重而失效
    monkeypatch.setattr(settings, "builtin_models_root", str(tmp_path / "builtin"), raising=False)
    with pytest.raises(base_models.BaseModelError) as unknown:
        base_models.resolve("yolo11n.pt")
    assert unknown.value.key == "training.base_missing"

    with pytest.raises(base_models.BaseModelError) as bogus:
        base_models.resolve("../../etc/passwd")
    assert bogus.value.key == "training.base_unknown"


# --------------------------------------------------------------------------- #
# HTTP 层
# --------------------------------------------------------------------------- #


@dataclass
class Harness:
    client: httpx.AsyncClient
    app: FastAPI
    session: AsyncSession
    user: User
    models_root: Path
    builtin_root: Path

    def put_weight(self, name: str, size: int = 4096) -> Path:
        path = self.models_root / name
        path.write_bytes(b"x" * size)
        return path

    def put_builtin(self, name: str, size: int = 8192) -> Path:
        path = self.builtin_root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"b" * size)
        return path

    async def as_user(self, user: User) -> None:
        async def _current() -> User:
            return user

        self.app.dependency_overrides[get_current_user] = _current


@pytest.fixture
async def harness(tmp_path, monkeypatch, db_session: AsyncSession) -> AsyncIterator[Harness]:
    models_root = tmp_path / "models"
    builtin_root = tmp_path / "builtin_models"
    models_root.mkdir()
    builtin_root.mkdir()
    monkeypatch.setattr(settings, "models_root", str(models_root), raising=False)
    # 内置权重根必须隔离：开发机 server/builtin_models 里真有 yolo11n 等文件，
    # 不隔离的话「未下载」类断言会被本机权重弄假
    monkeypatch.setattr(settings, "builtin_models_root", str(builtin_root), raising=False)

    user = User(username=f"trainer-{uuid.uuid4().hex[:8]}", password_hash="x", role="user")
    db_session.add(user)
    await db_session.commit()

    app = FastAPI()
    app.include_router(trainings.router)

    async def _db() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_db] = _db

    harness = Harness(
        client=httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test"),
        app=app,
        session=db_session,
        user=user,
        models_root=models_root,
        builtin_root=builtin_root,
    )
    await harness.as_user(user)
    try:
        yield harness
    finally:
        await harness.client.aclose()


async def test_list_base_models_marks_availability(harness: Harness):
    harness.put_weight("yolo11n.pt")

    response = await harness.client.get("/trainings/base-models")

    assert response.status_code == 200
    items = {item["name"]: item for item in response.json()["items"]}
    assert items["yolo11n.pt"]["available"] is True
    assert items["yolo11n.pt"]["size_bytes"] == 4096
    assert items["yolo11n.pt"]["builtin"] is True
    assert items["yolo11x.pt"]["available"] is False
    assert items["yolo11x.pt"]["size_bytes"] is None
    # 目录项要能直接渲染（族名 + 比例尺 + 任务类型）
    assert items["yolo11n.pt"]["label"] == "YOLO11n"
    assert items["yolo11n-seg.pt"]["task"] == "segment"


async def test_download_rejects_name_outside_catalog(harness: Harness):
    response = await harness.client.post("/trainings/base-models/evil.pt/download")

    assert response.status_code == 400
    assert "evil.pt" in response.json()["detail"]


async def test_download_is_idempotent_when_file_present(harness: Harness, monkeypatch):
    path = harness.put_weight("yolo26n.pt")
    calls: list[str] = []

    def _fake_fetch(name: str, target: Path) -> None:
        calls.append(name)
        raise AssertionError("文件已存在时不该再下载")

    monkeypatch.setattr(base_models, "_fetch", _fake_fetch)

    response = await harness.client.post("/trainings/base-models/yolo26n.pt/download")

    assert response.status_code == 200
    assert response.json()["available"] is True
    assert response.json()["size_bytes"] == path.stat().st_size
    assert calls == []


async def test_download_reports_failure_when_offline(harness: Harness, monkeypatch):
    def _offline(name: str, target: Path) -> None:
        raise OSError("network unreachable")

    monkeypatch.setattr(base_models, "_fetch", _offline)

    response = await harness.client.post("/trainings/base-models/yolo26s.pt/download")

    assert response.status_code == 400
    assert "yolo26s.pt" in response.json()["detail"]
    assert not (harness.models_root / "yolo26s.pt").exists()


async def test_download_writes_into_models_root(harness: Harness, monkeypatch):
    def _fake_fetch(name: str, target: Path) -> None:
        assert target.parent == harness.models_root
        target.write_bytes(b"w" * 2048)

    monkeypatch.setattr(base_models, "_fetch", _fake_fetch)

    response = await harness.client.post("/trainings/base-models/yolov8n.pt/download")

    assert response.status_code == 200
    assert (harness.models_root / "yolov8n.pt").stat().st_size == 2048


# --------------------------------------------------------------------------- #
# 内置 vs 用户数据：两条根目录的边界（阶段 23）
# --------------------------------------------------------------------------- #


def test_builtin_root_wins_over_models_root(harness: Harness):
    """同名时用镜像里那份；用户目录里残留的同名文件不能顶替内置模型。"""
    builtin = harness.put_builtin("yolo11n.pt")
    harness.put_weight("yolo11n.pt")

    assert base_models.resolve("yolo11n.pt") == builtin.resolve()
    assert base_models.is_available("yolo11n.pt") is True


async def test_download_returns_builtin_without_copying(harness: Harness, monkeypatch):
    """内置权重已随镜像到位：下载接口直接返回它，不往数据卷拷第二份、不联网。"""
    builtin = harness.put_builtin("yolo11n.pt")

    def _fail(name: str, target: Path) -> None:
        raise AssertionError("内置权重已在镜像里，不该触发下载")

    monkeypatch.setattr(base_models, "_fetch", _fail)

    response = await harness.client.post("/trainings/base-models/yolo11n.pt/download")

    assert response.status_code == 200
    assert response.json()["size_bytes"] == builtin.stat().st_size
    assert not (harness.models_root / "yolo11n.pt").exists()


async def test_catalog_reports_builtin_available_without_user_copy(harness: Harness):
    harness.put_builtin("yolo11x-seg.pt", size=12345)

    response = await harness.client.get("/trainings/base-models")

    items = {item["name"]: item for item in response.json()["items"]}
    assert items["yolo11x-seg.pt"]["available"] is True
    assert items["yolo11x-seg.pt"]["size_bytes"] == 12345
    assert items["yolo11x.pt"]["available"] is False


def test_check_builtin_only_reports_never_downloads(harness: Harness, monkeypatch):
    """启动体检纯只读：缺内置权重只告警，不往 models_root 下载。"""

    def _fail(name: str, target: Path) -> None:
        raise AssertionError("运行期不允许下载内置权重")

    monkeypatch.setattr(base_models, "_fetch", _fail)

    missing = base_models.check_builtin()

    assert "yolo11n.pt" in missing
    assert list(harness.models_root.iterdir()) == []
