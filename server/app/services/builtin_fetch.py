"""内置权重下载器：镜像构建期与本机补装共用**同一份实现**。

为什么不直接在构建里跑 `aihub fetch-builtin`：
  那个 CLI 要 import app（settings / i18n），只能放在 `COPY server/` 之后；于是
  每次改后端代码都会让这一层失效，500 多 MB 权重重新下一次。本模块**不 import
  app 包**，Dockerfile 在依赖层之后单独 COPY 它 + manifest，只有清单变了才重下
  （见 Dockerfile.server）。

权重来源与运行期完全一致：`ultralytics.utils.downloads.attempt_download_asset`，
它按 `GITHUB_ASSETS_NAMES`（含 `sam2.1_t.pt`）拼官方 release 地址。必须传绝对路径，
否则权重会落在进程 cwd（上游踩过这个坑）。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


def read_manifest(path: Path) -> list[str]:
    """读清单：一行一个权重文件名，忽略空行与 ``#`` 注释。"""
    names: list[str] = []
    for raw in Path(path).read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line and not line.startswith("#"):
            names.append(line)
    return names


def _download(name: str, target: Path) -> None:
    from ultralytics.utils.downloads import attempt_download_asset

    # progress=False：构建日志里不刷几百行进度条
    attempt_download_asset(str(target), progress=False)


def fetch(
    names: list[str],
    target_dir: Path,
    *,
    force: bool = False,
    log=print,
) -> list[str]:
    """把 `names` 补齐到 `target_dir`，返回本次真正下载的文件名。

    已存在且非空的一律跳过（幂等，构建层可反复执行）。任何一个失败都抛
    RuntimeError —— 镜像构建宁可失败，也不要「装了一半」的镜像在运行期少卡片。
    """
    target = Path(target_dir)
    target.mkdir(parents=True, exist_ok=True)

    done: list[str] = []
    for name in names:
        dest = target / name
        if not force and dest.is_file() and dest.stat().st_size > 0:
            log(f"已有内置权重，跳过：{name}")
            continue
        log(f"下载内置权重：{name}")
        try:
            _download(name, dest)
        except ImportError as exc:  # 没装 AI 依赖
            raise RuntimeError(f"缺少 ultralytics，无法下载 {name}：{exc}") from exc
        except Exception as exc:  # noqa: BLE001 网络/校验/写盘失败都归一类
            raise RuntimeError(f"下载内置权重失败 {name}：{exc}") from exc
        if not (dest.is_file() and dest.stat().st_size > 0):
            raise RuntimeError(f"下载后仍没有文件：{dest}")
        done.append(name)
        log(f"  完成 {name}（{dest.stat().st_size / 1048576:.1f} MB）")
    return done


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="下载系统内置模型权重（构建期/本机）")
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--target", type=Path, required=True)
    parser.add_argument("--force", action="store_true", help="已存在的也重新下载")
    args = parser.parse_args(argv)
    try:
        done = fetch(read_manifest(args.manifest), args.target, force=args.force)
    except RuntimeError as exc:
        print(f"[失败] {exc}", file=sys.stderr)
        return 1
    print(f"内置权重就绪：新下载 {len(done)} 个")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
