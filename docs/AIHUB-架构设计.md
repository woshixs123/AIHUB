# AIHUB 架构设计

图片标注 + YOLO 训练一体化平台。标注界面与数据模型移植自 CVAT 的图片子集，后端为 FastAPI，前端为 React，数据库为 PostgreSQL，图片本地单份存储。仅支持 NVIDIA GPU 部署。

## 技术栈

| 层 | 选型 |
|---|---|
| 后端 | FastAPI + Pydantic v2 + SQLAlchemy 2.0（async）+ asyncpg + Alembic，Python 3.12 / uv |
| 认证 | PyJWT + bcrypt + 自实现 RBAC（superuser 与分配可见） |
| 前端 | React 18 + TypeScript + Vite + antd 5 + Redux；画布 `aihub-canvas` 移植自 CVAT（去 3D / 视频 / 轨迹） |
| 管理后台 | `ui/admin.html` 独立入口，Tailwind + shadcn |
| 推理 / 训练 | Ultralytics YOLO（detect / segment / obb）与 SAM2，走 CUDA |
| 部署 | Docker Compose（db + server + ui，GPU 预留写在 compose）或 Windows、Linux、WSL 原生运行（`python run.py`，需已有 PostgreSQL 和 Nginx） |

## 目录结构

```text
server/                     FastAPI 后端与 aihub CLI
  app/api/v1/               路由：auth / users / projects / tasks / jobs / labels / annotations / training / models
  app/models/               SQLAlchemy ORM（17 表）
  app/services/             标注、导出、训练、推理、存储
  builtin_models/           内置权重清单与出厂封面（权重构建期下载，不入库）
  data/ share/              运行时数据（映射到宿主）
ui/                         前端（npm workspaces：aihub-core / canvas / data）
deploy/nginx/               nginx 配置（native/ 为原生部署主配置，conf.d/ 为两种部署共用的站点模板）
deploy/db/aihub-schema.sql  DDL 基线
Dockerfile.server / Dockerfile.ui / docker-compose.yml
scripts/                    校验与工具脚本
```

## 存储

图片本地单份、内容寻址：物理路径 `{DATA_ROOT}/images/{sha256[:2]}/{sha256}.{ext}`，同图只存一份，`assets` 表记录 `sha256 + rel_path + name`。

数据目录（均在 DATA_ROOT 下）：

- `images/` 图片单份
- `datasets/` YOLO txt 导出
- `runs/` 训练产物
- `models/` 用户导入与按需下载的权重
- `covers/` 模型封面

内置权重不在 DATA_ROOT 下，而在镜像内的只读目录（本机开发在 `server/builtin_models/`），解析顺序为「内置 → 数据目录」，清数据卷不影响系统模型。

## 训练闭环

```text
标注（labeled_shapes）
  ├─ 导出 YOLO txt（labels/*.txt + classes.txt + data.yaml + manifest.json，不含图片）
  ├─ 训练（单份图片 + txt 硬链接组训练视图 → ultralytics → 指标回写 training_runs）
  └─ 权重 best.pt → 标注页做自动标注
```

训练只支持 detect / segment / obb，独立子进程运行；只提供 GPU，无 CPU 兜底。

## 数据库

17 张业务表，逐字段见 [数据库设计](./数据库设计.md)，DDL 见 `deploy/db/aihub-schema.sql`。

- 对齐 CVAT：`users / projects / tasks / jobs / labels / attribute_specs / assets / labeled_shapes / labeled_tags / annotation_snapshots / issues / comments / webhooks / requests`
- 训练扩展：`datasets / training_runs / models`

## i18n

主站与管理后台中英双语，英文文案以 CVAT 同名文件为唯一真源，key 为英文原文，中文在 `locales/zh.json`。写法规范与门禁见 [i18n 规范](./i18n-plan.md)。
