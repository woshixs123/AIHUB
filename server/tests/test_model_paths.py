"""两条模型根目录的解析规则（阶段 23：内置权重移出数据卷）。

为什么重要：这套规则决定了「系统自带模型」不会被用户数据顶替、也不会被写坏。

- 权重：**内置优先**，其次用户数据根；两处都没有才算缺失。
- 封面：**用户优先**（保留「换封面 = 换 data/covers 里的文件」的既有约定），
  内置封面兜底；文件名里的目录部分一律丢弃。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.core.config import settings
from app.services import model_paths


@pytest.fixture
def roots(tmp_path: Path, monkeypatch) -> tuple[Path, Path]:
    builtin = tmp_path / "builtin_models"
    user = tmp_path / "data" / "models"
    builtin.mkdir()
    user.mkdir(parents=True)
    monkeypatch.setattr(settings, "builtin_models_root", str(builtin), raising=False)
    monkeypatch.setattr(settings, "models_root", str(user), raising=False)
    monkeypatch.setattr(settings, "covers_root", str(user.parent / "covers"), raising=False)
    (user.parent / "covers").mkdir(exist_ok=True)
    return builtin, user


def test_builtin_covers_root_is_derived(roots):
    builtin, _ = roots
    assert model_paths.builtin_covers_root() == builtin / "covers"


def test_resolve_prefers_builtin(roots):
    builtin, user = roots
    (builtin / "yolo11n.pt").write_bytes(b"b" * 8)
    (user / "yolo11n.pt").write_bytes(b"u" * 8)

    assert model_paths.resolve_weights("yolo11n.pt") == builtin / "yolo11n.pt"


def test_resolve_falls_back_to_user_root(roots):
    _, user = roots
    (user / "yolov8n.pt").write_bytes(b"u" * 8)

    assert model_paths.resolve_weights("yolov8n.pt") == user / "yolov8n.pt"


def test_resolve_ignores_empty_files(roots):
    builtin, user = roots
    (builtin / "yolo11n.pt").write_bytes(b"")
    (user / "yolo11n.pt").write_bytes(b"")

    assert model_paths.resolve_weights("yolo11n.pt") is None


def test_user_weights_never_points_into_builtin(roots):
    builtin, user = roots
    assert model_paths.user_weights("x.pt").parent == user
    assert model_paths.user_weights("x.pt").parent != builtin


def test_find_cover_prefers_user_then_builtin(roots):
    builtin, _ = roots
    user_covers = Path(settings.covers_root)
    builtin_covers = builtin / "covers"
    builtin_covers.mkdir()
    (builtin_covers / "sam2.1_t.webp").write_bytes(b"b")
    (user_covers / "sam2.1_t.webp").write_bytes(b"u")

    # 管理员上传的封面放用户目录，能盖掉出厂那张
    assert model_paths.find_cover("sam2.1_t.webp") == user_covers / "sam2.1_t.webp"

    (user_covers / "sam2.1_t.webp").unlink()
    assert model_paths.find_cover("sam2.1_t.webp") == builtin_covers / "sam2.1_t.webp"


def test_find_cover_rejects_path_traversal(roots):
    builtin, user = roots
    (user / "secret.png").write_bytes(b"x")

    # 只有文件名部分参与查找，`../` 之类必须被丢掉
    assert model_paths.find_cover("../../models/secret.png") is None
    assert model_paths.find_cover("") is None
    assert model_paths.find_cover("nope.png") is None
