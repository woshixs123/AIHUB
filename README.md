# AIHUB

图片标注 + YOLO 训练一体化平台，标注界面 1:1 仿造 CVAT（v2.64.0，MIT）。
架构设计见 [AIHUB-架构设计.md](./AIHUB-架构设计.md)，数据库设计见 [数据库设计.md](./数据库设计.md)。

## 技术栈

| 层 | 选型 |
|---|---|
| 前端 | React 18 + TypeScript + Vite + antd 5 + Redux(classic)，SVG 画布（svg.js，移植自 cvat-canvas） |
| 后端 | **FastAPI**（Python 3.11 + uv）+ SQLAlchemy 2.0(async) + asyncpg + Alembic |
| 数据库 | PostgreSQL 16+（本机 18.4） |
| 存储 | 本地磁盘，内容寻址去重（图片单份），导出仅 txt |
| 训练 | Ultralytics YOLO，`training_runs → models` 闭环 |
| 部署 | Docker Compose 一键 |

## Monorepo 布局

```
backend/        # FastAPI 后端（uv/Python）：app/{main,core,db,models,schemas,api,services,workers}
packages/       # 前端（npm workspaces）：aihub-ui / aihub-core / aihub-canvas / aihub-data
deployment/     # docker-compose / Dockerfile / nginx / init / db/aihub-schema.sql
scripts/        # db-create.mjs（建库）
```

## 快速开始

前置：uv、Node >= 22.12、本地 PostgreSQL（实测 localhost:5432 = 18.4，postgres/575718，psql 在 `D:\PostgreSQL\bin\`）。

### 后端（FastAPI）

```bash
cd backend
cp .env.example .env            # 按需改 DATABASE_URL / DATA_ROOT / JWT_SECRET
uv sync                         # 安装依赖 + 生成 .venv

# 建库（幂等；需要 Node）+ 应用迁移（Alembic）
cd .. && node scripts/db-create.mjs
cd backend && uv run alembic upgrade head

# 创建超级管理员（默认 admin / admin123456）
uv run python scripts/create_admin.py

# 启动（http://127.0.0.1:8091/api，OpenAPI 文档 /api/docs）
uv run uvicorn app.main:app --reload --port 8091

# 冒烟测试（注册→登录→项目/任务/标签，测完自动清理）
uv run python scripts/smoke_test.py
```

### 前端

```bash
npm install
npm run dev:ui                   # http://localhost:5173，/api 已代理到后端（真实数据）
AIHUB_MOCK=1 npm run dev:ui      # 后端没起时的演示数据模式（内存态，刷新即丢）
```

前端启动链路严格按 CVAT 契约请求后端（`server/health`、`server/about`、`schema`、
`user-agreements`、`organizations`、`requests`、`lambda/functions` 等），
这些端点由 `backend/app/api/v1/server.py` 实现，因此**默认不再走 mock**。

## 数据库与迁移

- 唯一事实来源：`backend/app/models/*.py`（SQLAlchemy 2.0 async，17 张业务表）。
- 迁移：`uv run alembic revision --autogenerate` 生成、`uv run alembic upgrade head` 应用（已应用到 aihub_dev）。
- DDL 基线：`deployment/db/aihub-schema.sql`（由 `backend/scripts/gen_ddl.py` 生成，与 ORM 一致）。

## 已实现 API（v1，前缀 /api）

| 模块 | 端点 | 说明 |
|---|---|---|
| auth | `POST /auth/register` `POST /auth/login` `GET /auth/me` | 注册/登录（JWT）/当前用户 |
| users | `GET /users` | 管理员：用户列表 |
| projects | `GET/POST /projects` `GET/PATCH/DELETE /projects/{id}` | 项目 CRUD |
| tasks | `GET/POST /tasks` `GET/PATCH/DELETE /tasks/{id}` | 任务 CRUD |
| jobs | `GET /jobs` `GET/PATCH /jobs/{id}` | 作业查询/分配/状态 |
| labels | `GET/POST /labels` `DELETE /labels/{id}` | 标签树 + 属性 |
| annotations | `GET/PUT /annotations/{job_id}` | 作业标注快照读写 |
| server(契约) | `GET /server/health/` `/server/about` `/server/annotation/formats` `/server/plugins` `/server/share` `/schema/` | 前端启动链路 + 能力探测 |
| 兼容桩 | `GET /user-agreements` `/organizations` `/invitations` `/consensus/merges` `/lambda/functions` `/lambda/requests` | 按 CVAT 契约返回空结果，AIHUB 不做多租户 |
| requests | `GET /requests` `/requests/{id}` `POST /requests/{id}/cancel` | 长任务查询（导入/导出/训练/自动标注轮询） |

ACL：superuser 全可见；普通用户仅见 owner/assignee 相关资源（已实测）。
