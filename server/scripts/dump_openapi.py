"""把 FastAPI 的 OpenAPI 打到 stdout（给 scripts/api-check.mjs 用）。

不启动服务、不连数据库：只构造 app 的路由表并序列化。用法：

    cd server && uv run --no-sync python scripts/dump_openapi.py

需要调试时可以重定向到文件：`... > .workbuddy/tmp/openapi.json`。
"""

from __future__ import annotations

import json
import sys


def main() -> None:
    from app.main import app

    json.dump(app.openapi(), sys.stdout, ensure_ascii=False)


if __name__ == "__main__":
    main()
