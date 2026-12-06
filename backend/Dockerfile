# AIHUB 后端镜像
#
# 与上游 CVAT 的对照
# ------------------
# 上游是 Dockerfile 多阶段构建的 cvat/server 镜像（基于 Ubuntu，自己编译
# OpenCV / ffmpeg / 数据集工具），容器入口是 backend_entrypoint.sh，靠
# `init` 与 `run server` 两个子命令完成迁移和启动（见 cvat-src/backend_entrypoint.sh）。
#
# 本项目没有需要编译的原生依赖：Pillow、asyncpg、bcrypt、cryptography 都有
# manylinux 轮子。所以：
#   - 基础镜像用 python:3.12-slim，不装 gcc / ffmpeg；
#   - 依赖用 uv（与宿主机开发一致，同一个 uv.lock，不会出现两套版本）；
#   - 入口换成 aihub CLI（Python 实现），语义与上游 init/run 对齐，
#     但 Windows / Linux / macOS 与容器里跑的是同一份代码。
#
# 构建（上下文是 backend/，不是仓库根——镜像里不需要前端与 node_modules）：
#   docker build -f backend/Dockerfile -t aihub-backend backend/
# 或者直接 `docker compose -f deployment/docker-compose.prod.yml up -d --build`

FROM python:3.12-slim

# AIHUB_HOST=0.0.0.0：容器里必须绑所有网卡，否则容器外（含同网络的 nginx）连不上。
# 宿主机原生部署时默认 127.0.0.1，只给 nginx 反代用，两种场景由启动参数区分。
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    AIHUB_HOST=0.0.0.0 \
    AIHUB_PORT=8091 \
    AIHUB_BACKEND_DIR=/app \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app

# 依赖源。默认走清华镜像：容器里没有宿主机的代理设置，直连 files.pythonhosted.org
# 在国内经常超时（实测构建时 45 秒后失败）。
# 需要官方源时加 --build-arg UV_INDEX=https://pypi.org/simple 覆盖。
ARG UV_INDEX=https://pypi.tuna.tsinghua.edu.cn/simple
ENV UV_DEFAULT_INDEX=${UV_INDEX} \
    UV_INDEX_URL=${UV_INDEX} \
    UV_HTTP_TIMEOUT=120

# uv 直接取官方镜像里的二进制（与本地开发用的同一个工具，uv.lock 才能一致）
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

# 是否把训练能力打进镜像（torch + ultralytics + opencv，约 2–3 GB）。
# 默认 0：镜像轻、启动快，标注/导出/备份全可用；训练与自动标注会提示缺依赖。
# 需要训练时：docker compose build --build-arg INSTALL_TRAIN=1
# 或把根 .env 的 INSTALL_TRAIN 设为 1。
ARG INSTALL_TRAIN=0

# 依赖层。
# 注意不能加 --frozen：uv.lock 里记录的是 files.pythonhosted.org 的绝对 URL，
# --frozen 会照那个 URL 下载，镜像源就形同虚设（实测卡在 uvloop wheel 上超时）。
# 所以先在镜像内按镜像源重新锁定，再 frozen 安装——版本仍由 pyproject 的约束决定。
COPY pyproject.toml uv.lock ./
RUN if [ "$INSTALL_TRAIN" = "1" ]; then \
        uv lock && uv sync --frozen --no-dev --extra train --no-install-project; \
    else \
        uv lock && uv sync --frozen --no-dev --no-install-project; \
    fi

# ---- 业务代码层 ----
COPY . .
# 上一步的 uv.lock 已被新的 COPY 覆盖回公网版本，这里再锁一次
RUN if [ "$INSTALL_TRAIN" = "1" ]; then \
        uv lock && uv sync --frozen --no-dev --extra train --no-editable; \
    else \
        uv lock && uv sync --frozen --no-dev --no-editable; \
    fi

EXPOSE 8091

# 与 CVAT 的差别：上游容器普遍没有 healthcheck（靠 restart: always 兜底）。
# 这里给一个，compose 的 depends_on: service_healthy 才有依据。
# 用 python 而不是 curl：slim 镜像里没有 curl。
HEALTHCHECK --interval=15s --timeout=5s --start-period=40s --retries=5 \
    CMD python -c "import urllib.request,sys; \
sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8091/api/health', timeout=4).status == 200 else 1)"

# 入口语义 = 上游的 `init run server`：
#   aihub init → 等数据库、建目录、迁移、确保首个管理员（凭据来自 AIHUB_ADMIN_*）
#   aihub run  → 启动 uvicorn
# init 幂等：容器重启不会重复建号、不会改已有口令。
CMD ["sh", "-c", "aihub init && exec aihub run"]
