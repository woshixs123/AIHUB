"""Verified Ultralytics release assets for Native and the standalone build stage."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import urllib.request
from contextlib import contextmanager
from pathlib import Path


def read_manifest(path: Path) -> list[str]:
    """读清单：一行一个权重文件名，忽略空行与 ``#`` 注释。"""
    names: list[str] = []
    for raw in Path(path).read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line and not line.startswith("#"):
            names.append(line)
    return names


def _download(url: str, target: Path) -> None:
    with urllib.request.urlopen(url, timeout=120) as response, target.open("wb") as output:
        shutil.copyfileobj(response, output, length=1024 * 1024)


def _valid(path, digest):
    if not path.is_file() or not path.stat().st_size:
        return False
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == digest


@contextmanager
def _exclusive(path):
    # OS locks are released even if a download is interrupted.
    with path.open("a+b") as handle:
        if os.name == "nt":
            import msvcrt
            import time

            handle.seek(0)
            while True:
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except PermissionError:
                    time.sleep(0.2)
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def fetch(names, target_dir, *, sources=None, force=False, log=print, output=None):
    target = Path(target_dir)
    target.mkdir(parents=True, exist_ok=True)
    if sources is None:
        sources = json.loads((target / "sources.json").read_text("utf-8"))
    if output:
        output.mkdir(parents=True, exist_ok=True)
    done = []
    for name in names:
        if not re.fullmatch(r"[\w.-]+\.pt", name) or name not in sources:
            raise RuntimeError(f"缺少可信来源：{name}")
        entry = sources[name]
        digest = entry["sha256"]
        dest = target / name
        with _exclusive(target / ".fetch.lock"):
            if force or not _valid(dest, digest):
                log(f"下载内置权重：{name}")
                with tempfile.TemporaryDirectory(dir=target) as work:
                    temp = Path(work) / name
                    try:
                        _download(entry["url"], temp)
                    except Exception as exc:
                        raise RuntimeError(f"下载内置权重失败 {name}：{exc}") from exc
                    if not temp.is_file() or not temp.stat().st_size:
                        raise RuntimeError(f"下载后仍没有文件：{name}")
                    if not _valid(temp, digest):
                        raise RuntimeError(f"SHA256 校验失败：{name}")
                    temp.replace(dest)
                done.append(name)
            if output:
                shutil.copyfile(dest, output / name)
    return done


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="下载系统内置模型权重（构建期/本机）")
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--target", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--force", action="store_true", help="已存在的也重新下载")
    args = parser.parse_args(argv)
    try:
        sources = json.loads(args.manifest.with_name("sources.json").read_text("utf-8"))
        done = fetch(
            read_manifest(args.manifest),
            args.target,
            force=args.force,
            sources=sources,
            output=args.output,
        )
    except RuntimeError as exc:
        print(f"[失败] {exc}", file=sys.stderr)
        return 1
    print(f"内置权重就绪：新下载 {len(done)} 个")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
