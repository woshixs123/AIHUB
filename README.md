# AIHUB

图片标注与 YOLO 训练一体化平台。标注工作台移植自 [CVAT](https://github.com/cvat-ai/cvat)，并补齐数据集导出、训练、自动标注闭环与站点汉化、管理后台。

设计文档：[架构设计](./docs/AIHUB-架构设计.md) · [数据库设计](./docs/数据库设计.md) · [i18n 规范](./docs/i18n-plan.md) · [依赖版本清单](./docs/依赖版本清单.md)

> 只支持部署在装有 NVIDIA 显卡的机器上：训练、自动标注、SAM 交互分割都走 CUDA，无 CPU 兜底。

## 部署

支持两种方式：**Docker**（推荐，一条命令起 db + server + ui）与 **Windows 原生运行**（本机 PostgreSQL + nginx + 后端裸跑）。同一台机器两种方式不要混用；切换方式时先备份当前 `.env`，再复制对应模板。

### 方式一：Docker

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

#### GPU 前置

- Docker Desktop（WSL2）：装好 NVIDIA 驱动即可。
- Linux 原生 Docker：装 NVIDIA Container Toolkit：`sudo nvidia-ctk runtime configure --runtime=docker && sudo systemctl restart docker`。

验证：

```bash
docker run --rm --gpus all nvidia/cuda:12.4.0-base-ubuntu22.04 nvidia-smi
```

无卡会在 create 阶段直接失败（`could not select device driver "" with capabilities: [[gpu]]`）。

Windows 上放行 8080：管理员终端执行 `.\scripts\allow-lan.ps1`（`-Check` 查看，`-Remove` 撤销）。

### 方式二：Windows 原生运行

前置：Windows + NVIDIA 显卡/驱动、Python 3.12（uv）、Node 22+、本机 PostgreSQL，以及解压好的 nginx 官方 zip（如 `nginx-1.30.8`，目录下应有 `nginx.exe`）。

**1. 准备配置**

```powershell
Copy-Item .env.windows.example .env
```

编辑根 `.env`：`JWT_SECRET` 换成随机串，`DATABASE_URL` 填本机 PostgreSQL 口令，`NGINX_HOME` 填 nginx 解压目录（如 `D:\nginx-1.30.8`），`AIHUB_PUBLIC_IP` 可留空自动探测或指定本机局域网 IP。

**2. 准备 PostgreSQL**

建库 `aihub_dev`（或改 `DATABASE_URL` 指向已有库）：

```powershell
createdb -U postgres aihub_dev
```

**3. 构建前端**

```powershell
npm install
npm run build
```

**4. 启动后端**

```powershell
cd server
uv sync --extra train
uv run aihub init
uv run aihub run
```

首次部署需要内置权重时执行 `uv run aihub fetch-builtin`（把 SAM2 与 YOLO11 权重补到 `server/builtin_models/`）。
也可以用 `.\scripts\deploy.ps1` 一步完成构建前端、同步依赖、初始化和启动（首次会从 `.env.windows.example` 生成 `.env`，改好后重跑）。

**5. 安装 nginx 配置**

```powershell
.\scripts\nginx-windows.ps1        # 读根 .env 的 NGINX_HOME；也可 -NginxHome 覆盖
cd D:\nginx-1.30.8                 # 换成 .env 里 NGINX_HOME 指向的目录
.\nginx.exe
```

Windows nginx 监听根 .env 的 AIHUB_PUBLIC_PORT（默认 8080）。改端口后重新运行安装脚本并在 nginx 安装目录执行 nginx.exe -s reload。首次启动用 nginx.exe。默认通过局域网 IP 访问。

**6. 创建管理员**

```powershell
cd server
uv run aihub createsuperuser
```

**7. 访问**

浏览器打开 `http://<局域网IP>:<AIHUB_PUBLIC_PORT>`。

## 配置

配置真源是仓库根 `.env`，后端、CLI 与 compose 都读它。Docker 部署复制 `.env.example`，Windows 原生运行复制 `.env.windows.example`；只认根目录一个 `.env`（Windows 版不再使用 `server/.env`）。

| 项 | 说明 |
|---|---|
| 访问地址 | AIHUB_PUBLIC_IP 只用于显示，留空时原生运行自动探测。AIHUB_PUBLIC_PORT 控制 Windows nginx 监听或 Docker 映射，默认 8080 |
| 数据目录 | Docker：`AIHUB_DATA_DIR=./server/data`、`AIHUB_SHARE_DIR=./server/share`，备份即拷目录；Windows 原生：`DATA_ROOT=./data`、`SHARE_ROOT=./share`（以 `server/` 为基准） |
| 数据库 | Docker：trust 免密，不发布 5432；数据在 named volume，`docker compose down -v` 会清库，备份用 `pg_dump`；Windows 原生：`DATABASE_URL` 指向本机 PostgreSQL |
| 构建代理 | 拉不到 GitHub 权重时填 `BUILD_HTTP_PROXY`；pip 源由 `UV_INDEX` 控制（两者只作用于 Docker 构建） |
| 旧数据迁移 | 独立 postgres 容器，与宿主库无关：宿主 `pg_dump` → `docker compose exec -T db psql` |

Windows 原生运行时，NGINX_HOME 指向 nginx.exe 所在目录。AIHUB_HOST 与 AIHUB_PORT 控制后端监听，Windows nginx 配置生成脚本与 Vite 自动读取两项。修改后重启后端和开发服务器，重新生成并重载 nginx 配置。脚本参数 -ServerHost 可单独覆盖上游。数据库地址、端口和库名在 DATABASE_URL 中设置，数据库物理目录由 PostgreSQL 服务管理。

## 内置模型

SAM2 与 YOLO11 十个权重与用户数据卷分离：Docker 部署在**镜像构建期**下载到只读目录，Windows 原生运行用 `aihub fetch-builtin` 落到 `server/builtin_models/`；运行期只读、`down -v` 与删除宿主数据目录都不影响它们。其余基座权重按需下载，落在 `server/data/models/`，点击训练页下拉框的下载按钮才拉取。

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

Windows 原生运行：后端用 `cd server && uv run aihub run` 启动，nginx 通过 `scripts/nginx-windows.ps1` 生成的配置用 `nginx.exe -s reload` 重载；管理员用 `aihub createsuperuser` / `changepassword` 维护。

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

需要不依赖 Docker 的完整部署见「Windows 原生运行」；下面是开发模式（热更新，不走 nginx）：

```bash
cd server && uv run aihub run      # 后端 8091，改代码需重启
npm run dev:ui                     # 前端 5173，代理 /api 与 /static 到 8091
```

首次需训练依赖时执行 `cd server && uv sync --extra train`。提交前门禁：`ruff check`、`pytest`、`npm run build`（含 i18n 校验）、`npm run api:check`。

## 限制

以下为明确决策后的现状，不是缺陷。

| 项 | 现状 |
|---|---|
| 视频 / 点云 / 3D | 仅图片帧 |
| 上传方式 | 仅 `client_files` 与 `server_files`；TUS、远程 URL、云存储未实现 |
| 训练类型 | 仅 detect / segment / obb |
| 部署形态 | Docker（推荐）与 Windows 原生运行 |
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
