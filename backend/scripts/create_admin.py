"""【已废弃】创建超级管理员的老脚本。

原本默认 admin / admin123456，与上游「强制交互输入、不留默认口令」的做法相悖，
已由 ``aihub`` 命令取代：

    uv run aihub init                          # 初始化时顺带建首个管理员（交互）
    uv run aihub createsuperuser               # 单独建一个（交互）
    uv run aihub reset-password <用户名>        # 改口令

保留这个文件只为兼容老脚本调用，逻辑直接转交给 aihub，不再自己实现一份。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.cli import main as aihub_main


def main() -> int:
    print(
        "[废弃] scripts/create_admin.py 已由 `uv run aihub createsuperuser` 取代。\n"
        "       新做法会交互输入口令（不回显），不再使用默认口令。\n",
        file=sys.stderr,
    )
    name = sys.argv[1] if len(sys.argv) > 1 else "admin"
    argv = ["createsuperuser", "--username", name]
    if len(sys.argv) > 2:
        # 老用法的第二个参数是口令；提示它不如交互安全
        print("[提示] 从命令行传口令会留在 shell 历史里，建议改用交互输入。", file=sys.stderr)
        argv += ["--password", sys.argv[2]]
    return aihub_main(argv)


if __name__ == "__main__":
    raise SystemExit(main())
