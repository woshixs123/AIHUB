"""内置权重清单与下载器（镜像构建期与本机共用的那条路径）。

守住三件事：

1. **清单是唯一真源且不漂移**：`server/builtin_models/manifest.txt` 必须等于
   目录表里 ``builtin=True`` 的十项 + SAM2（SAM 不在训练目录表里）。增删内置模型
   时漏改一边，这里直接红。
2. **幂等**：已存在且通过校验的文件不再下载（构建层可反复执行）。
3. **失败即失败**：任何一项拉不下来都抛 RuntimeError，不留「装了一半」的镜像。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from app.services import base_models, builtin_fetch, builtin_models, model_paths


def _source_manifest() -> Path:
    """仓库里的清单（不读 settings：单测不该被本机目录配置影响）。"""
    return Path(__file__).resolve().parents[1] / "builtin_models" / "manifest.txt"


def test_manifest_matches_catalog_and_sam():
    names = set(builtin_fetch.read_manifest(_source_manifest()))
    expected = {item.name for item in base_models.CATALOG if item.builtin}
    expected.add(builtin_models.BUILTIN_SAM_WEIGHTS)
    assert names == expected
    # SAM 不在训练目录表里，必须是清单单独给出来的那一项
    assert builtin_models.BUILTIN_SAM_WEIGHTS not in {i.name for i in base_models.CATALOG}


def test_manifest_has_no_comments_or_paths():
    for name in builtin_fetch.read_manifest(_source_manifest()):
        assert "/" not in name and "\\" not in name
        assert name.endswith(".pt")


def fixtures(tmp_path, files):
    sources = {k: dict(url=k, sha256=hashlib.sha256(v).hexdigest()) for k, v in files.items()}
    (tmp_path / "sources.json").write_text(json.dumps(sources))


def test_fetch_skips_existing_files(tmp_path: Path, monkeypatch):
    existing = tmp_path / "yolo11n.pt"
    existing.write_bytes(b"x" * 16)
    fixtures(tmp_path, {"yolo11n.pt": b"x" * 16, "yolo11s.pt": b"z" * 16})
    calls: list[str] = []

    def _fake(name: str, target: Path) -> None:
        calls.append(name)
        target.write_bytes(b"z" * 16)

    monkeypatch.setattr(builtin_fetch, "_download", _fake)

    done = builtin_fetch.fetch(["yolo11n.pt", "yolo11s.pt"], tmp_path, log=lambda _: None)

    # 已存在的跳过，缺的补齐
    assert done == ["yolo11s.pt"]
    assert calls == ["yolo11s.pt"]
    assert (tmp_path / "yolo11s.pt").is_file()


def test_fetch_force_redownloads(tmp_path: Path, monkeypatch):
    existing = tmp_path / "yolo11n.pt"
    existing.write_bytes(b"x" * 16)

    def _fake(name: str, target: Path) -> None:
        target.write_bytes(b"y" * 32)

    monkeypatch.setattr(builtin_fetch, "_download", _fake)

    fixtures(tmp_path, {"yolo11n.pt": b"y" * 32})
    done = builtin_fetch.fetch(["yolo11n.pt"], tmp_path, force=True, log=lambda _: None)

    assert done == ["yolo11n.pt"]
    assert existing.stat().st_size == 32


def test_fetch_raises_when_download_fails(tmp_path: Path, monkeypatch):
    def _boom(name: str, target: Path) -> None:
        raise OSError("network unreachable")

    monkeypatch.setattr(builtin_fetch, "_download", _boom)

    fixtures(tmp_path, {"yolo11n.pt": b"x"})
    with pytest.raises(RuntimeError, match="yolo11n.pt"):
        builtin_fetch.fetch(["yolo11n.pt"], tmp_path, log=lambda _: None)


def test_fetch_raises_when_file_stays_empty(tmp_path: Path, monkeypatch):
    # 下载"成功"却什么都没写：同样当失败，否则镜像里会留一张空壳卡片
    monkeypatch.setattr(builtin_fetch, "_download", lambda name, target: None)

    fixtures(tmp_path, {"yolo11n.pt": b"x"})
    with pytest.raises(RuntimeError, match="下载后仍没有文件"):
        builtin_fetch.fetch(["yolo11n.pt"], tmp_path, log=lambda _: None)


def test_cli_downloader_defaults_follow_settings(monkeypatch, tmp_path: Path):
    """CLI 走 settings 派生出来的清单与目标目录（与镜像里同一份文件）。"""
    from app.core.config import settings

    builtin_dir = tmp_path / "builtin"
    builtin_dir.mkdir()
    (builtin_dir / "manifest.txt").write_text("x.pt\n", encoding="utf-8")
    monkeypatch.setattr(settings, "builtin_models_root", str(builtin_dir), raising=False)

    assert model_paths.builtin_manifest() == builtin_dir / "manifest.txt"
    assert builtin_fetch.read_manifest(model_paths.builtin_manifest()) == ["x.pt"]


def test_verified_incremental_snapshot(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    files = {"a.pt": b"a", "b.pt": b"b"}
    fixtures(tmp_path, files)
    calls = []

    def download(name, dest):
        calls.append(name)
        dest.write_bytes(files[name])

    monkeypatch.setattr(builtin_fetch, "_download", download)
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda _: builtin_fetch.fetch(list(files), tmp_path), range(2)))
    assert sorted(calls) == sorted(files)
    (tmp_path / "a.pt").write_bytes(b"corrupt")
    output = tmp_path / "out"
    assert builtin_fetch.fetch(["a.pt"], tmp_path, output=output) == ["a.pt"]
    assert list(output.iterdir()) == [output / "a.pt"]
    files["a.pt"] = b"bad download"
    with pytest.raises(RuntimeError, match="SHA256"):
        builtin_fetch.fetch(["a.pt"], tmp_path, force=True)
    assert (tmp_path / "a.pt").read_bytes() == b"a"
