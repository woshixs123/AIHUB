# AIHUB 标注 + 训练一体化平台 — 架构设计（v3）

> 参考源码：`//wsl.localhost/Ubuntu-24.04/home/woshixs/cvat`（CVAT v2.64.0，MIT License）
> 平台定位：**仅图片标注 + YOLO 训练**，标注界面 1:1 仿造 CVAT（只提取 YOLO 相关 + 项目导入导出）
> 技术约束：后端 **FastAPI（Python + uv）**、前端 **React + CVAT 同款 UI**、数据库 **PostgreSQL**、**图片本地保存（单份）**、数据集导出**仅 txt**
> 版本：v3（2026-12-02，后端由 NestJS 迁 FastAPI；存储由 RustFS/S3 收敛为本地内容寻址）

---

## 1. 平台定位（收窄范围）

| 维度 | 范围 | 说明 |
|---|---|---|
| 标注数据类型 | 仅图片（2D） | 不做视频/点云/3D；任务=图片集，作业=图片子集 |
| 标注对象 | box / polygon / polyline / points / ellipse / mask / tag | 去掉 cuboid(3D)、轨迹(视频) |
| 训练 | 仅 YOLO 系（Ultralytics） | 数据集以 YOLO 格式导出后直接训练 |
| 数据导入导出 | 项目导入导出 + 图片导入 | 对齐 CVAT 备份；导出仅 txt |
| 存储 | 本地磁盘（内容寻址去重） | 局域网部署，图片单份，无 S3 |
| 半自动标注 | SAM2 交互分割（P5 可选） | 画布点选 → mask → polygon/box |

---

## 2. 技术栈总览（v3）

### 2.1 CVAT → AIHUB 映射

| CVAT 组件 | AIHUB 选型 | 说明 |
|---|---|---|
| Django + DRF | **FastAPI（Python 3.11 + uv）** | 端点语义对齐 CVAT OpenAPI |
| DRF Serializer | **Pydantic v2（schemas/）** | 请求校验 + 响应契约 |
| ORM (Django models) | **SQLAlchemy 2.0 异步 + asyncpg** | 实体对齐 `engine/models.py` |
| migrations | **Alembic** | 迁移管理（synchronize=false） |
| RQ + rq-scheduler | **ARQ / Celery（P1 引入）** | 队列/训练/导入导出后台任务 |
| PostgreSQL | **PostgreSQL 16+**（本机 18.4） | 不变 |
| MinIO (S3) | **本地文件系统（内容寻址）** | 移除 S3，图片单份 |
| TUS 分片上传 | **tus（python-tus / 前端 tus-js）** | 大批量图片上传 |
| Django Channels (WS) | **FastAPI WebSocket** | 任务/训练进度推送 |
| drf-spectacular | **FastAPI 自动 OpenAPI** | `/api/openapi.json` |
| Django Auth + OPA | **PyJWT + bcrypt + 自定义 RBAC** | 仿 `iam` app |
| Nuclio / ai-models | **`app/workers` + `app/services`（训练/推理）** | YOLO 训练 + SAM2/YOLO 推理 |

### 2.2 后端（FastAPI）

- **FastAPI + Pydantic v2 + SQLAlchemy 2.0（async）+ asyncpg + Alembic**
- 认证：PyJWT + bcrypt；RBAC（superuser + 分配可见 ACL）
- 后台任务：无消息队列；训练/导入导出/自动标注统一走 `requests` 长任务表（训练为子进程 + state.json，自动标注为进程内 asyncio task）
- 图片处理：Pillow（缩略图/EXIF/尺寸）
- 模型推理/训练：Ultralytics YOLO（+ SAM2 可选），在 `app/services` / `app/workers` 内实现，权重本地存储

### 2.3 前端（与 CVAT 对齐，1:1 复刻，仅图片子集）

- React 18 + TypeScript + Vite + **antd 5**（CVAT 同款组件库）+ Redux(classic)
- 画布引擎 `aihub-canvas`：svg.js 2.7 + svg.draw/drag/resize/select + martinez + polylabel（移植自 `cvat-canvas`，去 cuboid/3D/视频）
- 裁剪：`cvat-canvas3d`、视频时间线、track 轨迹（仅图片 shapes）

---

## 3. 目录结构（monorepo）

```
AIHUB/
├── server/                         # ★ FastAPI 后端（Python，uv 管理）
│   ├── pyproject.toml              #   依赖 + uv 配置
│   ├── uv.lock / .python-version   #   锁文件 / Python 3.12.13
│   ├── .env.example                #   DATABASE_URL / DATA_ROOT / JWT
│   ├── alembic.ini / alembic/      #   ★ 数据库迁移（已启用）
│   ├── app/
│   │   ├── main.py                 #   FastAPI 入口（/api 前缀 + health）
│   │   ├── core/config.py          #   pydantic-settings 配置
│   │   ├── core/security.py        #   bcrypt 密码哈希 + PyJWT 令牌
│   │   ├── db/base.py              #   engine / session / Base / TimestampMixin
│   │   ├── models/                 #   ★ SQLAlchemy ORM（17 表，见数据库设计.md）
│   │   ├── schemas/                #   Pydantic DTO（auth/user/engine）
│   │   ├── api/deps.py             #   get_current_user / get_current_superuser
│   │   ├── api/v1/                 #   路由：auth/users/projects/tasks/jobs/labels/annotations
│   │   ├── services/               #   业务逻辑（标注/导出/训练/存储）
│   │   └── workers/                #   后台任务（训练/导入导出/自动标注）
│   ├── scripts/                    #   gen_ddl.py / smoke_test.py
│   ├── data/ share/                #   运行时数据（不入库，随 AIHUB_DATA_DIR 映射到宿主）
│   ├── builtin_models/             #   ★ 系统内置权重清单 + 出厂封面（*.pt 构建期下载，不入库）
│   └── tests/
├── ui/                             # ★ 前端应用（Vite + React）
│   ├── index.html / admin.html     #   主站 + 管理后台两个入口
│   ├── vite.config.ts / tsconfig.json
│   ├── src/ dev/ public/
│   └── packages/                   #   npm workspaces：aihub-core / aihub-canvas / aihub-data
├── deploy/
│   ├── nginx/                      #   nginx.conf + conf.d/aihub.conf（只给 ui 镜像用）
│   └── db/aihub-schema.sql         #   DDL 基线（由 gen_ddl.py 生成）
├── Dockerfile.server               #   后端镜像（python:3.12.13-slim + uv；上下文=仓库根）
├── Dockerfile.ui                   #   前端镜像（node 构建 → nginx-unprivileged；上下文=仓库根）
├── .dockerignore                   #   两个镜像共用的排除规则
├── docker-compose.yml              #   Docker 部署（唯一）：db + server + ui（GPU 预留写在这里）
├── docs/                           #   架构设计 / 数据库设计 / 依赖版本清单
├── scripts/                        #   校验与工具脚本（i18n-check / api-check / 依赖清单生成 / allow-lan）
└── package.json                    #   npm workspaces 根（ui + ui/packages/*）
```

---

## 4. 存储模型（本地单份，内容寻址）

- 图片统一落本地磁盘，根目录由 `server` 的 `DATA_ROOT` 配置（局域网可指向共享盘/NAS）。
- 物理布局：`{DATA_ROOT}/images/{sha256[:2]}/{sha256}.{ext}`；上传/导入时按 sha256 去重，同图只存一份。
- `assets` 表存 `sha256 + rel_path + name`；`name`（原始文件名）用于 YOLO txt 命名与 manifest 映射。
- 目录规划（均在 DATA_ROOT 下）：
  - `images/` —— 图片单份存储
  - `datasets/` —— YOLO 导出（仅 txt）
  - `runs/` —— 训练产物（weights / 日志 / 指标）
  - `models/` —— 用户导入的权重 + 按需下载的非内置基座权重
  - `covers/` —— 模型封面（管理员可替换）
- **系统内置权重不在 DATA_ROOT 下**：SAM2 与 YOLO11 十个由镜像构建期写到
  `/app/builtin_models`（本机开发 `server/builtin_models`），运行时只读；解析顺序
  「内置 → 数据目录」，所以清空数据卷不会让系统模型消失（`services/model_paths.py`）。

---

## 5. 数据集导出（仅 txt）与训练闭环

```
标注完成（labeled_shapes）
   │
   ├─ 导出 YOLO 数据集（POST /api/datasets）→ requests(action=export)
   │    产物（不含图片）：
   │      labels/<name>.txt   # 每图一个，YOLO 归一化框
   │      classes.txt         # 类别名
   │      data.yaml           # path 指向图片存储 / 训练 staging
   │      manifest.json       # [{name, rel_path, sha256, split}]
   │
   ├─ 创建训练作业（POST /api/training）→ training_runs(config=超参, base_model)
   │    训练进程：单份图片存储 + txt → 硬链接 staging（不复制）→ ultralytics 训练
   │    → 进度/指标回写 training_runs（mAP50/mAP50-95/...）
   │
   └─ 训练完成 → 注册 models（source=training，weights_ref=best.pt）
        → 标注页选该模型做自动标注（requests(action=autoannotate)）
```

---

## 6. 数据库设计（摘要）

17 张业务表（详见 `数据库设计.md`，DDL 见 `deploy/db/aihub-schema.sql`）：

- **CVAT 对齐**：`users / projects / tasks / jobs / labels / attribute_specs / assets / labeled_shapes / labeled_tags / annotation_snapshots / issues / comments / webhooks / requests`
- **AIHUB 扩展（训练）**：`datasets`（YOLO txt 导出）、`training_runs`（训练作业）、`models`（模型注册）

---

## 7. 实施路线

| 阶段 | 内容 | 里程碑 |
|---|---|---|
| P0 | ✅ uv 后端环境 + FastAPI 骨架（/api/health）+ 目录重构 + 数据库设计（ORM+DDL 实测建表） | 后端可跑、17 表建库通过 |
| P1 | 🔶 后端 auth/engine REST（已实现 auth/users/projects/tasks/jobs/labels/annotations + ACL）+ Alembic 迁移（已引入）+ 本地图片存储（上传/缩略图/内容寻址）+ ARQ 队列（待做） | 后端 API 覆盖 CVAT 核心端点 |
| P2 | 前端移植 projects/tasks/jobs 页面 + 路由 + Redux 骨架 | 页面级可浏览、可建任务 |
| P3 | ★标注画布：cvat-canvas → aihub-canvas（去 cuboid/3D/视频），工作台组件对齐 | 画框/多边形/椭圆/mask 可用 |
| P4 | 数据集导入导出（YOLO txt 直出 / CVAT 备份导入）+ 质检 | 数据闭环 |
| P5 | YOLO 训练闭环（training_runs + worker + 模型注册 + 回标）；（可选 SAM2 交互分割） | 标注→训练→自动标注闭环 |
| P6 | 一键部署打磨（Dockerfile、nginx、init、CI） | `docker compose up -d` 一键可用 |

---

## 8. 关键决策

1. **复刻 UI 的最优策略**：CVAT 是 MIT，`cvat-ui/core/canvas` 的 TS 代码可近乎原样搬入 `packages/`（保留版权声明），API 层换成 FastAPI 后端；先按 CVAT OpenAPI 对齐 REST 端点。
2. **本地单份存储**：局域网场景去掉 S3 复杂度，内容寻址（sha256）保证"图片只有一份"，导出仅 txt、训练用硬链接，磁盘不膨胀。
3. **后端选 FastAPI 而非 Django**：与前端 React 解耦的纯 API 服务；Python 侧统一承载"训练 + 推理"（Ultralytics 生态原生 Python），不再需要 Node/Python 双后端。
4. **训练与推理内聚在 `app/workers` + `app/services`，但只允许 GPU**：不提供 CPU 兜底，拿不到 CUDA 时推理/训练直接报错（`app/services/gpu.py`）。CPU 上 SAM2 编码要 7s、YOLO 训练慢十几倍，静默降级表现出来是"页面卡住"，比直接失败更难排查。部署前必须确认 `torch.cuda.is_available()` 为 True。
5. **许可合规**：保留 CVAT MIT 版权声明；Ultralytics YOLO 为 AGPL-3.0，训练侧为服务端自用需自行评估；SAM2（Apache 2.0）。
