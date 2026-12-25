# AIHUB

图片标注与 YOLO 训练一体化平台。标注工作台移植自 [CVAT](https://github.com/cvat-ai/cvat)，并补齐数据集导出、训练、自动标注闭环与站点汉化、管理后台。

设计文档：[架构设计](./docs/AIHUB-架构设计.md) · [数据库设计](./docs/数据库设计.md) · [i18n 规范](./docs/i18n-plan.md) · [依赖版本清单](./docs/依赖版本清单.md)

> 只支持部署在装有 NVIDIA 显卡的机器上：训练、自动标注、SAM 交互分割都走 CUDA，无 CPU 兜底。

## 部署

可使用 Docker Compose 启动全部服务，或通过 Python 在 Windows、Linux 和 WSL 上原生部署。两种部署各用一份根目录 `.env`，切换时先备份原配置。

### 方式一：Docker

三个容器即全部：`db`（PostgreSQL）+ `server`（FastAPI）+ `ui`（Nginx + 前端静态资源）。宿主机只需 Docker 与 NVIDIA 驱动。

**1. 准备配置**

```bash
cp .env.docker.example .env      # Windows: Copy-Item .env.docker.example .env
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

#### GPU 前置

- Docker Desktop（WSL2）：装好 NVIDIA 驱动即可。
- Linux 原生 Docker：装 NVIDIA Container Toolkit：`sudo nvidia-ctk runtime configure --runtime=docker && sudo systemctl restart docker`。

验证：

```bash
docker run --rm --gpus all nvidia/cuda:12.4.0-base-ubuntu22.04 nvidia-smi
```

无卡会在 create 阶段直接失败（`could not select device driver "" with capabilities: [[gpu]]`）。

Windows 上放行 8080：管理员终端执行 `.\scripts\allow-lan.ps1`（`-Check` 查看，`-Remove` 撤销）。

### 方式二：原生运行（Windows、Linux、WSL）

准备 Python 3.12、uv、Node.js 22.12+、npm、PostgreSQL 和 Nginx。训练和自动标注需要 NVIDIA 驱动。WSL 请在 Linux 文件系统中安装依赖，使用独立的项目目录。

在仓库根目录执行一条命令即可启动。

```bash
python run.py
```

Linux 和 WSL 也可使用 `python3 run.py`。首次运行若缺少根目录的 `.env`，脚本会复制 `.env.native.example` 并提示配置。填写 `DATABASE_URL` 和 `JWT_SECRET`，如果 Nginx 不在 PATH 中，再填写 `NGINX_HOME`（例如 `D:\nginx-1.30.8`）。请确认本机 PostgreSQL 服务已启动且目标库存在，再执行同一命令。使用默认库名时，可用 `createdb -U postgres aihub_dev` 建库。

启动器同步 Python 依赖，按需安装 npm 依赖和构建前端，执行数据库迁移，启动 FastAPI 和 Nginx。看到「AIHUB 已就绪」后访问终端显示的局域网地址，默认端口 8080。保持窗口打开，按 Ctrl+C 同时停止这两个进程。

Nginx 直接托管 `ui/dist`，运行配置、日志和 PID 位于 `.cache/native-nginx`。更改根目录的 `.env` 后重启即可。需要强制重建时运行 `python run.py --rebuild`。已准备好依赖和前端产物时可用 `python run.py --skip-sync --skip-build`。

原生启动按依赖清单内容判断是否执行 `npm ci`。仅修改项目版本号、构建命令或界面代码时会复用现有依赖，仍按需重新构建前端。

默认显示启动进度、耗时和访问地址，准备步骤失败时会打印该步骤的完整输出。需要查看构建明细、目录路径和后端请求日志时，运行 `python run.py --verbose`。

首次创建管理员可在另一窗口进入 `server` 目录执行 `uv run aihub createsuperuser`。需要补齐内置权重时执行 `uv run aihub fetch-builtin`。

## 配置

根目录 `.env` 供后端、CLI 和 Compose 读取。Docker 部署复制 `.env.docker.example`，原生部署复制 `.env.native.example`，已有配置可以沿用。

| 项 | 说明 |
|---|---|
| 访问地址 | AIHUB_PUBLIC_IP 只用于显示，留空时原生运行自动探测。AIHUB_PUBLIC_PORT 控制 原生 Nginx 监听或 Docker 映射，默认 8080 |
| 数据目录 | Docker：`AIHUB_DATA_DIR=./server/data`、`AIHUB_SHARE_DIR=./server/share`，备份即拷目录；原生：`DATA_ROOT=./data`、`SHARE_ROOT=./share`（以 `server/` 为基准） |
| 数据库 | Docker：trust 免密，不发布 5432；数据在 named volume，`docker compose down -v` 会清库，备份用 `pg_dump`；原生：`DATABASE_URL` 指向本机 PostgreSQL |
| 构建代理 | 拉不到 GitHub 权重时填 `BUILD_HTTP_PROXY`；pip 源由 `UV_INDEX` 控制（两者只作用于 Docker 构建） |
| 旧数据迁移 | 独立 postgres 容器，与宿主库无关：宿主 `pg_dump` → `docker compose exec -T db psql` |

`AIHUB_HOST` 与 `AIHUB_PORT` 控制后端监听，启动器自动生成 Nginx 代理配置。数据库地址、端口和库名在 `DATABASE_URL` 中设置，数据库物理目录由 PostgreSQL 服务管理。

## 内置模型

SAM2 与 YOLO11 十个权重与用户数据卷分离：Docker 部署在**镜像构建期**下载到只读目录，原生运行用 `aihub fetch-builtin` 落到 `server/builtin_models/`；运行期只读、`down -v` 与删除宿主数据目录都不影响它们。其余基座权重按需下载，落在 `server/data/models/`，点击训练页下拉框的下载按钮才拉取。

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

原生部署在仓库根目录运行 `python run.py`，管理员用 `aihub createsuperuser` / `changepassword` 维护。

磁盘回收：训练进入终态后自动清理导出目录，图片按引用回收；孤儿可用 `aihub prune` 处理（默认只预览，`--apply` 才删）。

### Docker 构建缓存

首次切换到新 Dockerfile 时需要重新建立缓存。后续仅升级项目版本或修改业务代码时，BuildKit 可以复用后端依赖、内置权重和前端 `npm ci` 层。构建时只在临时清单中固定项目自身的版本，打包使用真实版本。更换依赖、基础镜像或依赖源后，对应的层会重新构建。

uv 和 npm 的包缓存通过 BuildKit 挂载，独立于镜像。安装步骤重新执行时可复用已下载的包，缓存被回收后可能需要重新下载。用以下命令检查依赖步骤是否显示 `CACHED`，并查看磁盘占用。

```bash
docker compose --progress=plain build server
docker compose --progress=plain build ui
docker buildx du
docker system df -v
```

Docker Desktop 的 `builder.gc.defaultKeepStorage` 用于[构建缓存定期回收](https://docs.docker.com/build/cache/garbage-collection/)。按宿主磁盘余量设置，并为镜像、卷和构建临时文件预留空间。containerd 会同时保留压缩数据和解包快照，部分数据与构建缓存共享。在 WSL2 里构建时也要检查 Docker 数据虚拟磁盘所在的 Windows 分区。

## 本机开发

需要不依赖 Docker 的完整部署见「方式二：原生运行」；下面是开发模式（热更新，不走 nginx）：

```bash
cd server && uv run aihub run      # 后端 8091，改代码需重启
npm run dev:ui                     # 前端 5173，代理 /api 与 /static 到 8091
```

日常修改界面用 `npm run dev:ui` 热更新。正式构建用 `npm run build`，统一检查 UI 与三个子包，增量信息保存在 `.cache/typescript`。仅检查类型可运行 `npm run typecheck`。

首次需训练依赖时执行 `cd server && uv sync --extra train`。提交前门禁：`ruff check`、`pytest`、`npm run build`（含 i18n 校验）、`npm run api:check`。

## 限制

以下为明确决策后的现状，不是缺陷。

| 项 | 现状 |
|---|---|
| 视频 / 点云 / 3D | 仅图片帧 |
| 上传方式 | 仅 `client_files` 与 `server_files`；TUS、远程 URL、云存储未实现 |
| 训练类型 | 仅 detect / segment / obb |
| 部署形态 | Docker（推荐）与 原生运行 |
| GPU | 仅 NVIDIA，无 CPU 兜底 |
| 登出 | JWT 无状态，已签发的 token 在有效期内仍可用 |
| 登录 | 失败统一 401，无计数锁定 |
| 管理员账号 | 不写入 `.env`，人工创建 |
| 组织 / 邀请 / 分析 / 质量校验 | 单租户设计，不做 |
| Webhook / 事件 | `POST /events` 接收后丢弃；PAT 已实现 |
| 普通用户指派范围 | `GET /users` 对非管理员只返回自己 |
| 后台路线图 | 存储用量、请求 TTL 可视化、训练预设编辑、用户自助改密、PAT / Webhook 管理 |

## 许可

集成 Ultralytics 的 AIHUB 整体发行版本按 AGPL-3.0 授权。AIHUB 作者独立拥有版权的原创代码同时按 MIT 授权。第三方代码、模型及其他资源保留各自的许可条件。

在「关于」中点击「MIT 许可证」可查看项目许可与开源致谢（[中文](./license/LICENSE.cn.md) / [English](./license/LICENSE.en.md)），点击「更新日志」可分页阅读历史版本（[中文](./changelog/CHANGELOG.cn.md) / [English](./changelog/CHANGELOG.en.md)）。两个页面默认跟随站点语言，可在标题右侧单独切换中英文。[完整许可条款与依赖声明](./deploy/third-party-notices.zip)随部署包提供，可离线解压查阅。
