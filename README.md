# AIHUB

图片标注与 YOLO 训练一体化平台。标注工作台移植自 [CVAT](https://github.com/cvat-ai/cvat)，并补齐数据集导出、训练、自动标注闭环与站点汉化、管理后台。

设计文档：[架构设计](./docs/AIHUB-架构设计.md) · [数据库设计](./docs/数据库设计.md) · [i18n 规范](./docs/i18n-plan.md) · [依赖版本清单](./docs/依赖版本清单.md)

> 只支持部署在装有 NVIDIA 显卡的机器上：训练、自动标注、SAM 交互分割都走 CUDA，无 CPU 兜底。

## 部署

三个容器即全部：`db`（PostgreSQL）+ `server`（FastAPI）+ `ui`（Nginx + 前端静态资源）。宿主机只需 Docker 与 NVIDIA 驱动。

**1. 准备配置**

```bash
cp .env.example .env      # Windows: Copy-Item .env.example .env
```

把 `.env` 里的 `JWT_SECRET` 换成随机串：

```bash
python -c "import secrets;print(secrets.token_urlsafe(48))"
```

**2. 启动**

```bash
docker compose up -d --build
```

首次构建较久（CUDA 运行库、torch 与内置权重）。

**3. 创建管理员**

```bash
docker compose exec server aihub createsuperuser
```

管理员账号不写在 `.env`，需人工创建。改密码用 `docker compose exec server aihub changepassword <用户名>`。

**4. 访问**

浏览器打开 `http://<局域网IP>:8080`（端口由 `AIHUB_PUBLIC_PORT` 决定）。`localhost` 与 `127.0.0.1` 被 Nginx 返回 404——邮件链接按请求 Host 拼接，回环地址会生成只有本机能打开的链接。

### GPU 前置

- Docker Desktop（WSL2）：装好 NVIDIA 驱动即可。
- Linux 原生 Docker：装 NVIDIA Container Toolkit：`sudo nvidia-ctk runtime configure --runtime=docker && sudo systemctl restart docker`。

验证：

```bash
docker run --rm --gpus all nvidia/cuda:12.4.0-base-ubuntu22.04 nvidia-smi
```

无卡会在 create 阶段直接失败（`could not select device driver "" with capabilities: [[gpu]]`）。

Windows 上放行 8080：管理员终端执行 `.\scripts\allow-lan.ps1`（`-Check` 查看，`-Remove` 撤销）。

## 配置

配置真源是仓库根 `.env`，后端、CLI 与 compose 都读它。

| 项 | 说明 |
|---|---|
| 访问地址 | `AIHUB_PUBLIC_IP`（局域网 IP，仅用于打印）与 `AIHUB_PUBLIC_PORT`（对外端口，默认 8080），不影响服务监听 |
| 数据目录 | `AIHUB_DATA_DIR=./server/data`、`AIHUB_SHARE_DIR=./server/share`，备份即拷目录 |
| 数据库 | trust 免密，不发布 5432；数据在 named volume，`docker compose down -v` 会清库，备份用 `pg_dump` |
| 构建代理 | 拉不到 GitHub 权重时填 `BUILD_HTTP_PROXY`；pip 源由 `UV_INDEX` 控制 |
| 旧数据迁移 | 独立 postgres 容器，与宿主库无关：宿主 `pg_dump` → `docker compose exec -T db psql` |

本机裸跑的连接串放 `server/.env`，不写进根 `.env`——`BUILD_HTTP_PROXY` 会被 compose 当构建参数传进镜像。

## 内置模型

SAM2 与 YOLO11 十个权重在**镜像构建期**下载到只读目录，与用户数据卷分离；运行期只读、`down -v` 与删除宿主数据目录都不影响它们。其余基座权重按需下载，落在 `server/data/models/`，点击训练页下拉框的下载按钮才拉取。

## 功能

- **标注**：图片帧、CVAT 同款画布（框 / 多边形 / 点 / 线 / 掩码）、问题单与评论、标注指南、SAM2 交互分割。
- **训练**：YOLO detect / segment / obb，独立子进程；曲线、日志、权重下载与 ONNX 导出。
- **自动标注**：导入 `.pt` / `.onnx`，按 CVAT serverless 契约实现 `/api/lambda/*`，无需 Nuclio。
- **管理后台** `/admin`：系统信息、邮件、账号与权限、品牌资源、审计日志。
- **权限**：superuser 全量可见，普通用户仅见自己负责的资源。

API 清单以运行时 Swagger（`/docs`）与 OpenAPI（`/api/openapi.json`）为准。

## 运维

```bash
docker compose logs -f server
docker compose up -d --build server    # 只改后端
docker compose up -d --build ui        # 只改前端
docker compose down                    # 停止，数据保留
docker compose down -v                 # 停止并清空数据库
```

磁盘回收：训练进入终态后自动清理导出目录，图片按引用回收；孤儿可用 `aihub prune` 处理（默认只预览，`--apply` 才删）。

构建缓存：Docker 默认构建缓存上限为 20 GB，而 `aihub-server`（torch / CUDA 依赖层）本身就约 20 GB，缓存超限被回收后，下次 `docker compose build` 会重新拉取基础镜像并重装依赖。推荐把 `builder.gc.defaultKeepStorage` 调到 **`100GB`**（Docker Desktop → Settings → Docker Engine；Linux 原生 Docker 写入 `/etc/docker/daemon.json` 后重启 docker）。首次开代理拉取一次基础镜像（`python:3.12.13-slim`、`ghcr.io/astral-sh/uv:0.11.21`、`node:22.12.0-alpine`、`nginxinc/nginx-unprivileged:1.30.6-alpine`）后，后续改代码重建基本只走增量；不要执行 `docker image prune -a`、`docker system prune -a` 或 `docker compose build --pull`。

## 本机开发

本机裸跑不是部署形态：

```bash
cd server && uv run aihub run      # 后端 8091，改代码需重启
npm run dev:ui                     # 前端 5173，代理 /api 与 /static 到 8091
```

裸跑需训练依赖时执行 `cd server && uv sync --extra train`。提交前门禁：`ruff check`、`pytest`、`npm run build`（含 i18n 校验）、`npm run api:check`。

## 限制

以下为明确决策后的现状，不是缺陷。

| 项 | 现状 |
|---|---|
| 视频 / 点云 / 3D | 仅图片帧 |
| 上传方式 | 仅 `client_files` 与 `server_files`；TUS、远程 URL、云存储未实现 |
| 训练类型 | 仅 detect / segment / obb |
| 部署形态 | 仅 Docker |
| GPU | 仅 NVIDIA，无 CPU 兜底 |
| 登出 | JWT 无状态，已签发的 token 在有效期内仍可用 |
| 登录 | 失败统一 401，无计数锁定 |
| 管理员账号 | 不写入 `.env`，人工创建 |
| 组织 / 邀请 / 分析 / 质量校验 | 单租户设计，不做 |
| Webhook / 事件 | `POST /events` 接收后丢弃；PAT 已实现 |
| 普通用户指派范围 | `GET /users` 对非管理员只返回自己 |
| 后台路线图 | 存储用量、请求 TTL 可视化、训练预设编辑、用户自助改密、PAT / Webhook 管理 |

## 许可

以 MIT 许可发布，见 [license/LICENSE.md](./license/LICENSE.md)，也可通过 `/api/server/license` 获取。标注工作台的界面、数据模型与前端组件移植自 CVAT。
