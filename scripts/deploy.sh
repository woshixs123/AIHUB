#!/usr/bin/env bash
# AIHUB 一键部署（Linux / macOS，原生运行）
#
# 逻辑与 scripts/deploy.ps1 完全一致，只是 shell 语法不同。真正的动作都在
# backend/app/cli.py（`uv run aihub ...`）里，脚本只做串联。
#
# 用法：
#   ./scripts/deploy.sh                 # 首次部署
#   ./scripts/deploy.sh --skip-build    # 前端产物已是最新
#   ./scripts/deploy.sh --skip-init     # 已初始化过，只启动
#   ./scripts/deploy.sh --port 9000
#
# 想「一条命令起全部、不装 PostgreSQL」请走 Docker：
#   docker compose up -d --build

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND_DIR="$REPO_ROOT/backend"
UI_DIR="$REPO_ROOT/packages/aihub-ui"

SKIP_BUILD=0
SKIP_INIT=0
LISTEN_HOST=""
PORT=""

while [[ $# -gt 0 ]]; do
    case "$1" in
        --skip-build) SKIP_BUILD=1; shift ;;
        --skip-init)  SKIP_INIT=1; shift ;;
        --host)       LISTEN_HOST="$2"; shift 2 ;;
        --port)       PORT="$2"; shift 2 ;;
        -h|--help)    sed -n '2,16p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "未知参数：$1" >&2; exit 1 ;;
    esac
done

command -v uv >/dev/null 2>&1 || {
    echo "缺少 uv。安装：curl -LsSf https://astral.sh/uv/install.sh | sh" >&2
    exit 1
}

# ---- 1. 配置文件 ----
if [[ ! -f "$REPO_ROOT/.env" ]]; then
    cp "$REPO_ROOT/.env.example" "$REPO_ROOT/.env"
    echo "已从 .env.example 生成 .env"
    echo "请编辑 $REPO_ROOT/.env，把 DATABASE_URL 与 JWT_SECRET 里的 CHANGE_ME 换成真实值，然后重跑。"
    exit 1
fi

# ---- 2. 前端产物 ----
if [[ "$SKIP_BUILD" -eq 0 ]]; then
    if [[ ! -f "$UI_DIR/dist/index.html" ]]; then
        command -v npm >/dev/null 2>&1 || { echo "前端构建需要 Node 22+" >&2; exit 1; }
        echo "构建前端产物…"
        (cd "$UI_DIR" && npm run build)
    else
        echo "跳过前端构建（dist/index.html 已存在；强制重建请先删 dist）"
    fi
fi

# ---- 3. 后端依赖 ----
echo "同步后端依赖…"
(cd "$BACKEND_DIR" && uv sync)

# ---- 4. 初始化 ----
if [[ "$SKIP_INIT" -eq 0 ]]; then
    echo "初始化：检查依赖 → 建目录 → 迁移 → 首个管理员"
    (cd "$BACKEND_DIR" && uv run aihub init)
fi

# ---- 5. 启动 ----
run_args=(run)
[[ -n "$LISTEN_HOST" ]] && run_args+=(--host "$LISTEN_HOST")
[[ -n "$PORT" ]] && run_args+=(--port "$PORT")
echo "启动：uv run aihub ${run_args[*]}"
cd "$BACKEND_DIR" && exec uv run aihub "${run_args[@]}"
