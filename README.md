# AIHUB

图片标注 + YOLO 训练一体化平台，标注界面 1:1 仿造 CVAT（v2.64.0，MIT）。
架构设计见 [docs/AIHUB-架构设计.md](./docs/AIHUB-架构设计.md)，数据库设计见 [docs/数据库设计.md](./docs/数据库设计.md)，依赖版本见 [docs/依赖版本清单.md](./docs/依赖版本清单.md)。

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
server/        # FastAPI 后端（uv/Python）：app/{main,core,db,models,schemas,api,services,workers}
                #   app/cli.py 是部署与运维命令（init / run / doctor …）
ui/            # 前端应用（Vite + React）：src / dev / public，两个入口 index.html + admin.html
                #   ui/packages/ 是内部库（npm workspaces）：aihub-core / aihub-canvas / aihub-data
deploy/        # 部署资产：nginx 配置（只给 ui 镜像用）、db schema
docs/          # 架构设计 / 数据库设计 / 依赖版本清单
scripts/       # 校验与工具：i18n-check / api-check / gen-deps-doc / allow-lan.ps1
Dockerfile.server         # 后端镜像（上下文=仓库根，与 CVAT 的 Dockerfile 位置对齐）
Dockerfile.ui             # 前端镜像（node 构建 → 内置 nginx，上下文=仓库根）
docker-compose.yml        # 唯一的 Docker 部署方式：postgres + server + ui
.env.example   # 配置真源模板（复制为 .env）
```

## 部署

配置只有一个真源：**仓库根的 `.env`**。后端（`server/app/core/config.py`）、
`aihub` 命令、`docker compose` 都读它。`server/.env` 是可选的兼容文件，
不存在也能跑（示例见 `server/.env.example`）。

**只支持 Docker 部署**。宿主机不装 PostgreSQL / Python / Node，也不维护原生 nginx：
`db` + `server` + `ui` 三个容器就是全部，跨平台（Windows / macOS / Linux）行为一致。

> 历史上还有两种形态，都已移除：①「宿主机 PostgreSQL + `aihub run` + 原生 nginx」的
> 全 Windows 原生部署；②只起 nginx、后端留在宿主机的 `docker-compose.nginx.yml` 混合形态。
> 原因相同：多套环境并存（三个 Python、两个数据库、两份 nginx 配置）时，同一个现象能对上
> 三个不同的根因。本机开发仍然可以直接 `uv run aihub run` + `npm run dev:ui`，
> 但那不是部署方式，也不提供 nginx/证书/开机自启这一层。

### 一条命令起全栈

```bash
cp .env.example .env         # Windows: Copy-Item .env.example .env
#   只需要改一处：JWT_SECRET

docker compose up -d --build # 起全部服务（前端在 ui 镜像里构建）
```

访问 `http://<本机IP>:${AIHUB_PUBLIC_PORT}`（默认 8080）。

> **Windows 宿主：首次部署后别的设备打不开，几乎一定是防火墙只放行了「公用网络」。**
> 见下面「Windows 宿主放行 8080」一节，一条命令解决。

**首个管理员必须手工建**（照 CVAT：容器不会自动建号，见
`site/content/en/docs/administration/community/basics/admin-account.md:30-45`）：

```bash
docker compose exec server aihub createsuperuser
#   Username: admin
#   Email address: admin@example.com      （可留空）
#   Password:                             （两次输入，不回显）
#   Password (again):
```

`.env` 里**没有**管理员账号：谁、用什么名字、绑什么邮箱由人当场决定，
避免「改了 .env 却和库里的旧账号对不上」这类问题。

```bash
docker compose logs -f server                         # 看启动日志
docker compose exec server aihub changepassword admin # 改口令
docker compose down                                   # 停（数据在宿主数据目录与 aihub-db-data 卷里）
```

**数据放在哪**：`server` 的数据目录是**宿主目录 bind mount**（容器内恒为 `/app/data`），
默认 `./server/data`，`docker compose down` 甚至 `down -v` 都不会动它，备份就是拷目录。
要换位置（Linux 生产建议 `/srv/aihub/data`）在 `.env` 里写：

```
AIHUB_DATA_DIR=/srv/aihub/data
AIHUB_SHARE_DIR=/mnt/nas/datasets
```

数据库不在这里：它在 named volume `aihub-db-data` 里，`docker compose down -v` 会清空，
所以要备份数据库用 `pg_dump`（见「数据库与迁移」一节）。

几个边界，先说清楚：

- **两个自建镜像**：`server`（Python + uv + FastAPI）与 `ui`（node 构建 → nginx 托管）。
  改了前端或后端都要 `docker compose up -d --build` 重建对应镜像，不再手工构建 dist。
- **AI 依赖恒装进 `server` 镜像。** CUDA 版 torch / ultralytics / opencv / onnxruntime
  合计约 4–5 GB，`docker compose up -d --build` 一次到位；GPU 预留也写在 compose 里，
  没有覆盖文件了。这套依赖走 `download.pytorch.org`，不受内置镜像源影响，
  首次构建 20–40 分钟（之后依赖层命中缓存，只重建 `COPY server/` 之后的层）。
  为什么不做成开关、没有卡的机器会怎样，见下一节「GPU」。
- **日常只改后端**就只重建 `server`：`docker compose up -d --build server`
  （依赖层与系统层全部命中缓存，真正重跑的只有 `COPY server/` 之后的两层；`db`、`ui` 不动）。
  改前端同理 `... --build ui`。
- **国内拉不到 PyPI 时**在 `.env` 里设 `BUILD_HTTP_PROXY`（镜像源已内置，代理是给容器出网用的）。
- 全栈用的是**独立的 postgres 容器**，与宿主机那套 PostgreSQL 是两个库。
  要把现有数据搬进去：`pg_dump` 宿主机库 → `docker compose exec -T db psql` 灌进容器库，
  否则打开会是空系统。
- **数据库免密，对齐上游 CVAT**：`db` 用 `POSTGRES_HOST_AUTH_METHOD: trust`，
  `.env` 里不再需要 `POSTGRES_PASSWORD`（`cvat-src/docker-compose.yml:43-52` 就是这么做的）。
  敢免密的前提是**这个服务不发布端口**——5432 只存在于 compose 网络内部，宿主机与局域网都连不进来。
  `pg_hba.conf` 只在数据目录为空时生成，所以**用口令初始化过的旧 volume 不会自动变成 trust**：
  要么 `docker compose down -v` 重建（清库），要么进容器改 `/var/lib/postgresql/data/pg_hba.conf`。

### 第三方镜像（部署依赖哪些外部镜像）

`docker compose up -d --build` 会拉 5 个外部镜像，其中 **3 个进最终运行环境，2 个只参与构建**
（多阶段构建的中间层，不落进成品镜像）：

| 镜像 | 钉的版本 | 用在哪 | 是否进最终镜像 |
|---|---|---|---|
| `postgres` | `18.4-alpine` | 数据库（官方镜像，无自建 Dockerfile） | 运行时容器 |
| `nginxinc/nginx-unprivileged` | `1.30.6-alpine` | `ui` 的运行阶段：托管 dist + 反代 `/api` | 运行时容器（非 root，uid 101） |
| `python` | `3.12.13-slim` | `server` 的运行阶段基础镜像 | 运行时容器 |
| `node` | `22.12.0-alpine` | `ui` 的构建阶段编译前端 | 否（`--from=build` 只取 dist） |
| `ghcr.io/astral-sh/uv` | `0.11.21` | `server` 构建阶段装 Python 依赖 | 否（只 `COPY --from` 二进制） |

- 版本全部钉死，不用 `:latest`；清单与 digest 见 `docs/依赖版本清单.md`
  （由 `node scripts/gen-deps-doc.mjs` 从 uv.lock / package-lock.json / Dockerfile 生成，别手改）。
- 内网 / 离线环境：在能上网的机器上把这三个运行时镜像 `docker pull` 后 `docker save`，
  目标机 `docker load`；自建的两个镜像用 `docker compose build` 单独产出后一起搬运。
- 只有 `python` 与 `node` 是「拉不到就没法构建」的硬依赖；`uv` 镜像只是为了拿一个二进制。

### GPU（必需，不是可选加速）

训练、自动标注、SAM 交互分割都只允许 GPU（没有 CPU 兜底，见 `server/app/services/gpu.py`），
所以本项目**只部署在有 NVIDIA 显卡的机器上**：GPU 预留与 AI 依赖（CUDA 版 torch 等约 4–5 GB）
都写死在 `docker-compose.yml` 里，一条命令到位：

```bash
docker compose up -d --build
```

没有卡会怎样：容器在 create 阶段直接报
`could not select device driver "" with capabilities: [[gpu]]`，数据库与前端也一起起不来。
这是有意的——留一个「有卡加速、无卡降级」的开关，只会让人以为功能可用，
实际全是「缺少依赖」。原来的 `docker-compose.gpu.yml` 就是那个开关，已删除。

**宿主侧只需一次的前置**：

| 平台 | 要做什么 |
|---|---|
| Windows + Docker Desktop | 装最新的 NVIDIA 驱动就行。WSL2 自带 CUDA 直通，**不需要** NVIDIA Container Toolkit |
| Linux | 装 NVIDIA Container Toolkit，然后 `sudo nvidia-ctk runtime configure --runtime=docker && sudo systemctl restart docker` |

先验证卡在容器里真的可见（这一步不通过，后面全是白忙）：

```bash
docker run --rm --gpus all nvidia/cuda:12.4.0-base-ubuntu22.04 nvidia-smi
```

起来之后再验一次后端认到了卡：

```bash
docker compose exec server \
  python -c "from app.services.gpu import cuda_name, is_cuda_available; print(is_cuda_available(), cuda_name())"
# 期望：True NVIDIA GeForce RTX 5060 Laptop GPU
```

**为什么训不训练都用同一个镜像**：`train` 这组依赖（torch + ultralytics + opencv +
onnxruntime）不是训练专用的。`ultralytics` 同一个包里既有 `train` 也有 `predict`，
`opencv` 是 SAM 解图用的，`onnxruntime` 是加载 `.onnx` 做自动标注用的。
推理已经把这一整套拉进来了，再拆一个「训练镜像」只会让 5 GB 依赖存两份。
真要解耦得连推理一起搬出 `server` 进程——上游 CVAT 就是这么做的（模型跑在 Nuclio 的
serverless 函数里，`cvat_server` 镜像不含 torch）；本项目没有 Nuclio，那是另一个量级的改动。

### Windows 宿主放行 8080

Windows 防火墙按**网络配置文件**分表：**「专用网络」和「公用网络」是两张独立的规则表**，
只放行其中一张，另一张下就访问不了。Docker Desktop 与 nginx 首次监听端口时，
系统弹窗默认只勾「公用」——于是把网络设成「专用网络」后，本机能开、别的设备打不开。

一次性修好（两种网络都放行，按**端口**匹配，与哪个进程监听无关）：

```powershell
# 必须用「管理员」终端打开一次
.\scripts\allow-lan.ps1              # 放行 TCP 8080（专用 + 公用 + 域）
.\scripts\allow-lan.ps1 -Check       # 只看现状，不改
.\scripts\allow-lan.ps1 -Remove      # 撤销
```

没装脚本也能手敲等价的一条：

```powershell
New-NetFirewallRule -DisplayName 'AIHUB LAN 8080' -Direction Inbound -Action Allow `
  -Protocol TCP -LocalPort 8080 -Profile Any
```

> 验证：`Get-NetConnectionProfile` 看当前是 Private 还是 Public；再用另一台机器打开
> `http://<本机IP>:8080/api/health`，返回 `{"status":"ok"}` 即通。`127.0.0.1` / `localhost`
> 会被站点配置挡成 404（见下面「端口与地址」），本机自测请用局域网 IP。

### 命令一览（容器内 `docker compose exec server aihub <命令>`，本机开发 `uv run aihub <命令>`）

| 命令 | 作用 | 对应上游 |
|---|---|---|
| `aihub init` | 等数据库 → 建目录 → 迁移（**不建管理员**） | `backend_entrypoint.sh init` |
| `aihub run` | 启动服务，`--host/--port/--workers/--reload` 可覆盖 `.env` | `run server` |
| `aihub createsuperuser` | 交互建管理员：用户名 / 邮箱 / 口令 | `manage.py createsuperuser` |
| `aihub changepassword <用户名>` | 改口令，getpass 两次确认（`reset-password` 是别名） | `manage.py changepassword` |
| `aihub doctor` | 自检：配置来源、数据库、目录、端口、账号 | 无 |

本机开发在 `server/` 目录下跑 `uv run aihub doctor`；容器里用 `docker compose exec server aihub doctor`。

### 端口与地址

| 项 | 变量 | 默认 | 说明 |
|---|---|---|---|
| 后端监听 | `AIHUB_HOST` / `AIHUB_PORT` | `0.0.0.0:8091` | 容器内由 Dockerfile 固定，**8091 不发布到宿主**，只有 `ui` 容器能连；本机开发时同样绑 `0.0.0.0` |
| 对外端口 | `AIHUB_PUBLIC_PORT` | `8080` | 只影响宿主机映射，容器内 nginx 恒 8080；改了要 `docker compose up -d` 重建 `ui` |
| 访问地址 | — | 用局域网 IP | nginx 层禁掉 `127.0.0.1`/`localhost`/`[::1]`，照上游 traefik 的 Host 规则 |

`127.0.0.1` 被禁是刻意的：邮件里的验证/重置链接用请求 Host 拼，若允许回环访问，
管理员本机点一下就会发出「只有本机能打开」的链接（上游靠 traefik 的
`Host(${CVAT_HOST})` 达到同样效果）。


### 前端

```bash
npm install
npm run dev:ui                   # http://localhost:5173，/api 已代理到后端（真实数据）
AIHUB_MOCK=1 npm run dev:ui      # 后端没起时的演示数据模式（内存态，刷新即丢）
```

前端启动链路严格按 CVAT 契约请求后端（`server/health`、`server/about`、`schema`、
`user-agreements`、`organizations`、`requests`、`lambda/functions` 等），
这些端点由 `server/app/api/v1/server.py` 实现，因此**默认不再走 mock**。

## 管理员账号（首个账号）与权限

**AIHUB 不提供"注册即管理员"的入口**：`POST /api/auth/register` 注册出来的账号一律是普通用户
`role=user`，无法自助提权；首个超级管理员只能在部署阶段创建。

对应上游：CVAT 装完要求手动跑
`docker exec -it cvat_server bash -ic 'python3 ~/manage.py createsuperuser'`
（`admin-account.md:30-45`、`installation.md:110`），依次填 username / email / password。
AIHUB 照这个做：**容器启动不建号，`aihub init` 也不建号**，首个管理员由人执行。

### 创建首个管理员

```bash
# 容器部署
docker compose exec server aihub createsuperuser

# 本机开发
cd server && uv run aihub createsuperuser
```

交互顺序与 Django 一致：Username → Email address → Password → Password (again)。
邮箱可留空；两次不一致、口令短于后台配置的最小长度、用户名或邮箱已被占用，都会重问。

参数化与无人值守：

```bash
# 预填用户名/邮箱，口令仍走交互
uv run aihub createsuperuser --username ops --email ops@example.com

# 完全不交互（等价 Django 的 --noinput），给 CI 用
AIHUB_SUPERUSER_USERNAME=ops \
AIHUB_SUPERUSER_PASSWORD='Str0ng-Pass-123' \
  uv run aihub createsuperuser --noinput
```

> 与 CVAT 的两处差异，都因为本项目的模型更严：`users.email` 有唯一约束
> （CVAT 的 `User.email` 不唯一），所以邮箱被占用也会重问；用命令行参数指定的
> 用户名/邮箱若已存在，**直接失败**而不是静默换名；留空邮箱存 `NULL`，不存空串。

### 再建一个管理员

```bash
uv run aihub createsuperuser --username ops   # 用户名预填，邮箱与口令仍走交互
```

或进管理后台 `/admin` → 用户 → 新建，角色选 `superuser`。

### 忘记口令 / 重置口令

**推荐**：管理员登录后进管理后台 `/admin` → 用户 → 「重置口令」。

所有账号都进不去时，命令行兜底（命令名与 Django 一致，`reset-password` 是别名）：

```bash
cd server
uv run aihub changepassword admin            # 交互输入新口令（getpass，两次确认）
uv run aihub changepassword admin --stdin    # 从管道读，用于脚本
docker compose exec server aihub changepassword admin   # 容器部署
```

两点如实说明：

- JWT 无状态，改口令**不会**让已签发的令牌立即失效，到期自然失效。
  要立刻全部作废，换 `.env` 里的 `JWT_SECRET` 并重启所有实例。
- 口令强度按后台的「密码最小长度」校验，且拒绝纯数字（对齐 CVAT 的
  `AUTH_PASSWORD_VALIDATORS` 里的 MinimumLength 与 NumericPassword）。

### 默认权限

| 能力 | `user`（自助注册） | `superuser`（脚本创建） |
|---|---|---|
| 建项目/任务/标签，上传图片，标注 | ✅ | ✅ |
| 可见范围 | 仅本人负责的项目/任务/作业（owner/assignee） | 全部 |
| `GET /users` 用户列表 | ❌ | ✅ |
| 用户管理（改角色 / 停用 / 重置口令） | ❌ | ✅ |

### 关闭自助注册

局域网内一般希望账号由管理员统一开，可在 `server/.env`（或环境变量）中设置：

```bash
ALLOW_REGISTRATION=false
```

- 重启后 `POST /api/auth/register` 返回 403「管理员已关闭自助注册」；
- 登录页的「注册账号」入口自动消失（前端按 `/api/schema` 里有没有该路由判断）；
- 首个管理员仍用 `docker compose exec server aihub createsuperuser` 创建。

### 用户管理（顶栏「用户」/ 管理后台）

两处入口，同一套后端权限（仅超级管理员）：

- **顶栏「用户」**：CVAT 原生的列表页，改角色、启停、重置口令。
- **管理后台 `/admin`**：新增、删除、批量启停、账号策略（见下节「管理后台」）。

安全约束：不能改自己的角色、不能停用或删除自己，也不能把**最后一个启用中的**管理员
降权/停用/删除。删除用户不会删数据——`projects.owner_id` / `tasks.owner_id` 的外键是
`SET NULL`，对方名下的项目与任务会变成「无主」，确认框和审计日志里都会写明数量。

口令规则由管理后台的「密码最小长度」决定（默认 8，对齐 CVAT 的
`DEFAULT_MIN_PASSWORD_LENGTH`），并拒绝纯数字（对齐 `NumericPasswordValidator`）。

可见性由 `server/app/services/access.py` 统一判定，作业一级按
「负责人/复核人 → 任务负责人 → 项目负责人」三层兜底，数据端点（`data/meta`、`data/chunk`）
同样受该规则保护。

已知限制见文末「尚未实现」与「有意保留的限制」两节。

## 管理后台（`/admin`）

CVAT 用 Django admin（`cvat/urls.py: path("admin/", admin.site.urls)`），入口在用户菜单，
`window.open('/admin', '_blank')` **另开浏览器标签页**。AIHUB 沿用这个入口与打开方式，
页面是独立布局（不套主站 Header），组件用 antd、变量复用主站 `base.scss`。

| 页面 | 内容 | 对应 CVAT |
| --- | --- | --- |
| 概览 | 版本 / Python / 数据库 / 磁盘 / 显卡、各表数量、后台任务心跳、SQL 与邮件状态 | Django admin 首页 + `CRON_JOBS` |
| 品牌与站点 | 站点全称 / 短名；替换导航栏 logo、浏览器标签页图标（副标题与介绍文案固定走 i18n，不在此配置） | `views.py::about`（硬编码）+ `LOGO_FILENAME` |
| 邮件服务 | SMTP 主机 / 端口 / 加密 / 账号 / 密码 / 发件人、邮箱验证策略、测试发信 | `EMAIL_*`、`ACCOUNT_EMAIL_VERIFICATION` |
| 账号与权限 | 用户增删改、批量启停、重置口令、注册开关、密码最小长度 | `iam/admin.py::CustomUserAdmin`、`ACCOUNT_*` |
| 审计日志 | 后台写操作留痕（操作人 / 动作 / 内容 / IP） | Django admin `LogEntry` |

实现要点：

- **配置存在 `system_settings` 表**，读取顺序「DB → 环境变量默认值」，改完即生效，
  不用重启（后端没开 `--reload`）。敏感项（SMTP 密码）用 Fernet 加密，密钥从
  `JWT_SECRET` 派生，界面只显示「已配置 / 未配置」。
- **所有写操作都记 `audit_logs`**，与业务改动同一个事务；`actor_username` 存快照，
  删用户后仍能读出操作人。
- **邮箱验证**（默认关闭，与 CVAT 一致）开启后：自助注册的账号 `is_email_verified=false`，
  必须点开邮件里的链接（`GET /api/auth/email/confirm`）才能登录；重发入口
  `POST /api/auth/email/resend` 用「用户名 + 密码」自证，避免登录被拒后拿不到 token 的死锁。
  开启强制验证前必须先配好 SMTP，否则保存时直接 400。
- **品牌资源**仍走 CVAT 契约端点 `PUT/DELETE /api/server/logo|favicon`，`/admin/branding`
  只读当前状态；上传文件落 `data/branding/`，地址带内容哈希 `?v=`。

## 训练（YOLO）

训练在**独立子进程**里跑（`app/services/trainer_worker.py`），进度写 `state.json`，
API 侧每 3 秒同步进数据库，所以训练不会占用 Web 进程、也不会被页面刷新打断。

### 安装训练依赖

```bash
cd server
uv sync --extra train
```

一条命令装齐 torch / torchvision / ultralytics / opencv / psutil / onnxruntime / onnx
（最后一个只给「导出 onnx」用）。

- **torch 是 CUDA 版，不是 PyPI 的 CPU 版。** `pyproject.toml` 末尾用
  `[[tool.uv.index]]`（`pytorch-cu130`，`explicit = true`）+ `[tool.uv.sources]`
  把 torch / torchvision 钉到 `download.pytorch.org/whl/cu130`。原因：PyPI 上
  **Windows 的 torch 恒为 `+cpu`**，装完 `torch.cuda.is_available()` 是 False，
  显卡完全用不上——`sam.py` 的 device 选择和训练都会退回 CPU。
- 首次安装要下约 1.9 GB（实测 11 分钟）；之后有 uv 缓存，重装只要十几秒。
- **不要再用 `uv pip install torch --index-url ...` 单独装**：下次 `uv sync`
  会按 `uv.lock` 把它改回去。要换 CUDA 版本就改 pyproject 里的 index url，再 `uv lock`。
- **无 NVIDIA 卡的机器**：把 `[tool.uv.sources]` 下那两行注释掉再 `uv lock`，
  否则照样会拉 1.9 GB CUDA 轮子。
- 验证是否生效：`GET /api/trainings/presets` 返回的 `gpu.cuda` / `gpu.device_name`。
  本机实测 `{"cuda": true, "device_name": "NVIDIA GeForce RTX 5060 Laptop GPU"}`。

> 如果卡在下载阶段（进度不动、CPU 占用接近 0），改成离线装：
> 用 curl 把 `torch-2.14.1+cu130-cp312-cp312-win_amd64.whl` 与对应的 torchvision
> 轮子下到本地，`uv pip install --no-index --find-links . torch torchvision`，
> 再 `uv sync --extra train` 补齐其余包。轮子名可在
> `https://download.pytorch.org/whl/cu130/torch/` 索引页里搜 `cp312.*win_amd64`。


### 使用

1. 「训练」页右上角 **+ → 新建训练** 进入 `/trainings/create`（独立路由，不是弹窗；
   加号弹出按钮列与项目页、模型页同款），版面与「新建任务」一致：名称、项目（数据集）、
   基座模型、轮数/分辨率/batch/**验证集划分**，展开 **高级参数** 可以透传 30 个
   YOLO 训练参数（optimizer / lr0 / mosaic / 增强系数……，留空即用 Ultralytics 默认值）；
2. 基座模型下拉按家族分组（YOLO11 / YOLO26 / YOLO12 / YOLOv10 / YOLOv9 / YOLOv8 /
   YOLOv5），共 98 项，覆盖 detect / segment / pose / obb / classify 五类任务。
   **只有 detect / segment / obb 可选**（项目标注里没有关键点，也没有图级分类），
   pose / cls 项置灰显示 `Not supported yet`。**系统内置的 YOLO11 十个权重（detect +
   segment）后面是绿勾**，其余点蓝色下载按钮按需下载（落 `DATA_ROOT/models/`，下完变绿勾）；
3. 提交后回到列表页，卡片是横条样式，**逐条对齐请求页的卡片**：左侧项目链接、训练名、
   状态标签与两行时间（`MMM Do YY, H:mm`，与请求页同一格式），右侧当前阶段消息 +
   进度条 + 百分比 + `型号 · 任务 · 轮数 · mAP50 · 耗时`；看日志、下载 pt、导出 onnx、
   取消、删除都收在右侧三点菜单里（按状态置灰，卡片本身不响应点击，
   「查看详情」也在菜单里）。详情弹窗三个页签 = 概览 / 曲线（mAP 与 loss 双轴）/ 日志，
   训练中每 5 秒刷新当前页签；
4. 项目数据集自动导出到 `DATA_ROOT/datasets/`，训练产物在 `TRAINING_ROOT/run_{id}/`；
5. 训练完成**只登记权重路径，不写 `models` 表**：可下载 `best.pt`、导出 `best.onnx`
   （就地生成，幂等）。想拿训练结果做自动标注，把 pt 下载下来再到模型页「导入模型」——
   训练作业的数量远多于真正要部署的模型，自动入库会让模型页变成训练历史列表；
   多这一步换来的是「模型页里每一份权重都是人主动放进来的」。

**权重不会下到 cwd。** 建 run 时基座名先查内置目录，命中就解析成
`DATA_ROOT/models/<name>.pt` 的绝对路径写进 `config.json`，`trainer_worker` 直接
用绝对路径调用 `YOLO(...)`。旧版写的是裸文件名，Ultralytics 找不到就下到进程 cwd
（`server/`），`DATA_ROOT/models/` 里的同名权重永远复用不上——原来的
`server/yolo11n.pt` 就是这么来的，已删。

**数据集默认只导 txt。** `save_images=False`：`images/` 目录照旧存在（Ultralytics 的
`img2label_paths` 靠把路径里的 `/images/` 换成 `/labels/` 找标签，这一层不能省），
里面的图是硬链接、零额外空间，但不打进 zip——zip 里只有 `data.yaml`、`classes.txt`、
`labels/**`、`manifest.json`、`README.txt`。图片本来就在宿主机卷上，不需要再传一份。

### 导出格式（detect / segment / obb）

对齐上游 `cvat-src/cvat/apps/dataset_manager/formats/yolo.py`，`GET /api/server/annotation/formats`
列出三个 exporter（version 均为 `1.0`），导出与训练数据集共用同一套实现：

| 格式名 | scheme | 标签行 |
| --- | --- | --- |
| `Ultralytics YOLO Detection 1.0` | detect | `cls cx cy w h` |
| `Ultralytics YOLO Segmentation 1.0` | segment | `cls x1 y1 x2 y2 ...` |
| `Ultralytics YOLO Oriented Bounding Boxes 1.0` | obb | `cls x1 y1 x2 y2 x3 y3 x4 y4` |

- 老名字 `YOLO 1.1` 仍可传（映射到 detect），但不再出现在格式清单里。
- **不做 Detection Track / Pose / Classify**：本项目的 `labeled_shapes` 没有 track 字段
  （视频也直接拒收），`labels` 没有 skeleton 类型，也没有图级分类目录——硬导只会得到
  「能读但语义错」的数据集。
- OBB 的两种来源：**矩形**按 `rotation`（度）精确旋转——CVAT 以框中心为原点、画面 y 轴向下，
  用标准旋转公式算四角即可（坐标系本身 y 向下，不翻符号）；**多边形 / 椭圆**取最小面积
  外接矩形（旋转卡壳）。本项目标注来自 SAM 2 的多边形，只认矩形会让真实数据导出成空，
  而多边形拟合旋转框和 detect 分支用多边形外接框是同一个道理。角点算完夹到 `[0,w]×[0,h]`。
- **`data.yaml` 用相对路径**：不写 `path`，只写 `train: images/train` / `val: images/val`
  ——Ultralytics 没写 `path` 时以 yaml 所在目录为根，等价于绝对语义。zip 里的 `README.txt`
  写明「图片在同级 `images/`，训练请用绝对路径的 data.yaml」。
  不把绝对路径写死的原因：zip 是下载物不是训练输入，换机器/改目录名/换个解压位置就废，
  而且报错是难定位的 `No labels found`；反而不如让根目录跟着 yaml 走。

### 实现要点与实测

- **子进程 + state.json**：训练在独立进程跑，每 Batch 心跳（5 秒限流）写一次
  `state.json`，API 侧 3 秒同步进库；页面刷新、后端重启都不影响训练。
- **进度只增不减**：轮内按 batch 算 `(epoch + batch进度) / epochs`，轮结束再按
  epoch 校正，长训练不会卡在 0%。
- **验证集按类别分布分层抽**：早先按帧号等距抽，视频相邻帧几乎一样，验证集与训练集
  高度相关（mAP 虚高）；标注稀疏或类别不平衡时还会抽出一个没有任何框的验证集，
  Ultralytics 报 `no labels found in detect set`、指标全 0。现在按「每帧出现了哪些类别」
  做多标签迭代分层，只在有标注的帧里抽，占比由创建页的 **验证集划分** 决定
  （默认 20%，0 表示不划、`val` 指回 `images/train`）；有标注的帧少于 2 张时全部进训练集。
  算法移植自 [trent-b/iterative-stratification](https://github.com/trent-b/iterative-stratification)
  （BSD 3-Clause，Sechidis / Tsoumakas / Vlahavas 2011），
  代码在 `server/app/services/stratify.py`：上游依赖 numpy / scikit-learn，
  这里用纯 Python 重写同样的步骤，不新增依赖；seed 固定，同一份数据每次导出的划分一致。
- **空标注拒绝启动**：项目一个标注框都没有时直接 400，避免训出一个空模型。
- **Windows dataloader**：`workers` 每轮重建，小数据集（<500 帧）用 0（主进程
  加载）更快；0 是合法值，不能用 `or 4` 兜底。
- **实测（RTX 5060 Laptop, 8GB）**：合成数据集 64 图 / 8 轮 / 320px / batch16，
  训练本身 1.9~2.3 分钟，mAP50 0.63~0.73；项目 180 帧 / 2 轮 / 320px 约 3.5 分钟
  （本机瓶颈在取数——GPU 利用率只有 3~4%，显存占用 0.4GB）。
- **标签写法按任务类型分派**：`task` 由权重名后缀推出（`-seg` / `-pose` / `-obb` / `-cls`，
  其余按 detect），只放行 detect / segment / obb 三种。检测写 `cls cx cy w h`，
  分割写 `cls x1 y1 x2 y2 ...`（归一化到 [0,1]，≥3 个点），obb 写旋转框四角（见上节）。
  polygon 用原始顶点；rectangle / ellipse 用外接矩形四角；points / polyline 没有面积，
  跳过。`save_images=False` 只是不打包，`labels/` 里该有的切图都还在。
- **曲线读 results.csv**：`GET /{id}/metrics` 解析 `train/results.csv`，
  表头历史上有前导空格，检测与分割的列名分别是 `(B)` 与 `(M)` 后缀，两套都兜；
  NaN 转 null（JSON 不允许 NaN），csv 缺失或只跑了几步时退回 `state.json` 单点。
- **onnx 导出在服务进程里做**：`POST /{id}/export?format=onnx` 用
  `model.export(format="onnx", device="cpu")`（导出不碰 GPU，避免与训练抢显存），
  每 run 一把锁、产物落在 `best.onnx`，重复调用直接返回已有文件。


## 自动标注（本地推理）

训练产物（下载下来的 `best.pt` / `best.onnx`）与导入的 ONNX 权重都能用来给整个任务打框，
**不需要 Nuclio / OpenFaaS**。注意训练完成不会自动出现在模型下拉里——先按下一节
「导入自己的模型」把权重导入一次。
前端那套「自动标注」弹窗（任务页 → 操作 → 自动标注）本来就是按 CVAT 的 serverless
协议写的，后端按同一份契约实现 `/api/lambda/*` 就复用了全部 UI。

流程：任务页 → 操作 → 自动标注 → 选模型 → 映射表（同名标签自动填好）→ Annotate。
推理在 API 进程里跑，重活丢线程池，进度写 `requests` 表，页面 3 秒轮询。

- `GET /api/lambda/functions` 列出可用模型（`models` 表里 `status=ready` 且权重文件还在），
  `labels_v2` 取模型的类别名（训练时来自数据集的 classes）；`provider` 是卡片标签
  （系统自带 `AIHUB` / 用户上传＝上传者用户名），`owner.username` 给详情弹窗的
  「Created by …」用；
- `POST /api/lambda/requests` 带 `{type: annotate_task, task, function, mapping, threshold, cleanup}`；
  `cleanup=true` 会先删掉目标帧上的旧框再写新框；
- 映射表里没给到的类会退化成「同名匹配」，仍然对不上的类直接跳过（不瞎猜）。

### 导入自己的模型

「模型」页右上角 **+ → 导入模型**，选 `.onnx` 或 `.pt` 即可（训练产物和外部导出的权重都行）。
后端会把文件存到 `MODELS_ROOT`（默认 `server/data/models/`），并从权重元数据里读出
类别名——Ultralytics 导出 ONNX 时会把 `names` 写进 metadata，所以映射表能直接用。
卡片与详情弹窗的第一个标签显示 `provider`：**系统自带的是 `AIHUB`，用户上传的是上传者用户名**
——多人共用一套部署时，一眼看出这份权重是谁传的。导入后立刻出现在自动标注的模型下拉里，无需重启。

命令行等价写法：

```bash
curl -X POST http://127.0.0.1:8091/api/models \
  -H "Authorization: Bearer $TOKEN" \
  -F "file=@yolo11n.onnx" -F "name=我的模型" \
  -F "cover=@cover.png"
```

封面（`cover`，可选）就是模型页卡片那张图，建议 3:2、宽 720px 以上、≤8MB，
支持 png/jpg/webp。卡片按模型取图：`GET /api/models/{id}/preview`
有封面回 200 + 图片字节，没封面回 **204**（对齐 CVAT `functions/{id}/preview` 的语义），
前端退回灰底大图标的空占位。

`{id}` 两种写法都认：主键 `7`，或函数 id `segment-anything-2-0-7`。前端
`MLModel.id` 拿的是 `/api/lambda/functions` 下发的函数 id（字符串），所以卡片
实际请求的是后者——只认主键会让预览 422、永远显示占位。

导入后想换封面不用重传权重：

```bash
curl -X PUT http://127.0.0.1:8091/api/models/7/cover \
  -H "Authorization: Bearer $TOKEN" -F "cover=@cover.png"
curl -X DELETE http://127.0.0.1:8091/api/models/7/cover   # 清掉，退回空占位
```

封面文件落在 `COVERS_ROOT`（默认 `server/data/covers/`），数据库里只存文件名
（`{model_id}.{ext}`），所以库和盘分开搬家也不会串路径。

ONNX 推理走 onnxruntime（`uv pip install onnxruntime`），有 CUDA 时自动用
`CUDAExecutionProvider`；实测 640×640 单帧约 10ms。

交互式分割（SAM2）走 `POST /api/lambda/functions/{id}`：

- **交互式分割**（`kind=interactor`）：`{task, job, frame, obj_bbox, pos_points, neg_points}`
  → `{shapes:[{type:mask, points:RLE}]}`。图像编码按 (模型, 任务, 帧) 缓存，第二次点击起
  只跑解码器（实测往返 43~72ms，缓存命中解码 9ms）。

跟踪和 CVAT 一样**跑在浏览器端**，不是模型、也不注册 lambda 函数：

- 用 opencv.js 的 TrackerMIL（CPU），在「OpenCV」工具的 Tracking 页签里对选中框逐帧跟踪，
  实现见 `ui/src/utils/opencv-wrapper/annotations-actions/tracker-mil.ts`；
- 因此模型页只列真正的模型（当前就一个 SAM2），和 CVAT Online 的 `/models` 一致。
  卡片名沿用官方的 **Segment Anything 2.0**（provider 仍标 AIHUB，不冒充 cvat），
  底层权重是 Ultralytics 的 `sam2.1_t.pt`，与 CVAT 官方 SAM2 interactor 默认的
  `facebook/sam2.1-hiera-tiny` 同代（SAM 2.1）；没有封面图时按 CVAT 的空预览样式
  显示灰底大图标占位。
- 权重放在 `server/data/models/sam2.1_t.pt`（`MODELS_ROOT`，随数据目录一起挂卷）。
  仓库不收录权重（`server/data/` 被忽略），换机器或重建卷后执行一次：
  `cd server && uv run python -c "from ultralytics import SAM; SAM('data/models/sam2.1_t.pt')"`
- 服务启动时会幂等补种 `models` 表里的内置记录（`source=builtin`），所以
  `aihub init` 重建库之后卡片不会消失；权重不在时不插入记录，
  避免出现一张点了必报错的卡片。

### 局域网共享目录上传（server_files）

数据已经在共享盘 / NAS 上时，不必再经浏览器上传一遍（对齐 CVAT 的 `SHARE_ROOT`）：

```bash
# server/.env
SHARE_ROOT=\\192.168.1.10\datasets      # 或 /mnt/nas/datasets
```

建任务页 → 数据来源选「已连接的文件共享」→ 浏览目录 → 选目录（递归）或 zip → 提交。
服务端会把这些文件**复制**进本地内容寻址存储（等价 CVAT 的 `copy_data=true`），
所以 chunk 打包、SAM 取帧、数据集导出都不依赖共享盘在线。

- `GET /api/server/share?directory=/&search=` 只列一层，结构与 CVAT 一致（`type` = DIR/REG）；
- 所有路径先 `resolve` 再校验落在 `SHARE_ROOT` 内，`../` 与符号链接穿越都会被拒；
- 指向非图片（且不是 zip）时直接 400，不会静默创建一个 0 帧任务；
- 远程 URL / 云存储页签暂时隐藏，后端对应字段会返回明确的 400。


## 数据库与迁移

- 唯一事实来源：`server/app/models/*.py`（SQLAlchemy 2.0 async，17 张业务表）。
- 最近迁移：`7c1a2f4b9d31`（requests.output_path）、`3f8c1d2a6b04`（training_runs 的 project_id/message/时间戳）。
- 迁移：`uv run alembic revision --autogenerate` 生成、`uv run alembic upgrade head` 应用（已应用到 aihub_dev）。
- DDL 基线：`deploy/db/aihub-schema.sql`（由 `server/scripts/gen_ddl.py` 生成，与 ORM 一致）。

## 已实现 API（v1，前缀 /api）

| 模块 | 端点 | 说明 |
|---|---|---|
| auth | `POST /auth/register` `POST /auth/login` `POST /auth/logout` `GET /auth/me` | 注册/登录（JWT）/登出（清 `aihub_token` cookie）/当前用户 |
| users | `GET /users` `PATCH /users/{id}` | 管理员：用户列表 / 改角色 / 启停 / 重置口令 |
| projects | `GET/POST /projects` `GET/PATCH/DELETE /projects/{id}` | 项目 CRUD |
| tasks | `GET/POST /tasks` `GET/PATCH/DELETE /tasks/{id}` | 任务 CRUD |
| jobs | `GET /jobs` `GET/PATCH /jobs/{id}` | 作业查询/分配/状态；`stage` / `state` 按上游枚举校验（非法值 422，显式 null 同样 422） |
| labels | `GET/POST /labels` `DELETE /labels/{id}` | 标签树 + 属性 |
| guides / assets | `GET/POST /guides` `GET/PATCH/DELETE /guides/{id}` `POST /assets` `GET/DELETE /assets/{uuid}` | 标注指南（Markdown，项目/任务二选一）与指南图片；上传按**文件头魔数**判定类型（不信 Content-Type 与后缀，上限 10 MB），下载按检测出的真实类型回 `Content-Type` 并带 `X-Content-Type-Options: nosniff` + CSP |
| annotations | `GET/PUT /jobs/{id}/annotations` `PATCH /jobs/{id}/annotations?action=create\|update\|delete` | 标注快照读写 + 增量提交（写入前对作业行加 `FOR UPDATE`，与 CVAT 的 `select_for_update()` 等同） |
| issues | `GET/POST /issues` `PATCH/DELETE /issues/{id}` | 标注问题单（帧上的多边形 + resolved） |
| comments | `GET/POST /comments` | 问题单评论（只增不改不删，对齐上游 UI 无编辑/删除入口），支持 `job_id` / `issue_id` 过滤 |
| server(契约) | `GET /server/health/` `/server/about` `/server/annotation/formats` `/server/plugins` `/server/share` `/schema/` | 前端启动链路 + 能力探测；`/server/share` 列共享目录（见上节） |
| 兼容桩 | `GET /user-agreements` `/organizations` `/invitations` `/consensus/merges` `/lambda/requests` `/validation_layout` `/events` `/auth/access_tokens` | 按 CVAT 契约返回空结果（AIHUB 不做多租户 / 质量校验 / 分析 / Webhook） |
| datasets | `POST /{tasks|projects|jobs}/{id}/dataset/export` `POST /projects/{id}/dataset` `POST /{tasks|jobs}/{id}/annotations` | YOLO 数据集导出（Detect / Segment / OBB 三种格式）/ 导入 / 标注覆盖导入 |
| requests | `GET /requests` `/requests/{id}` `POST /requests/{id}/cancel` `GET /requests/{id}/download` | 长任务查询与产物下载（导入/导出/训练轮询） |
| trainings | `GET /trainings` `POST /trainings` `GET /trainings/{id}` `POST /trainings/{id}/cancel` `GET /trainings/{id}/log` `GET /trainings/{id}/weights` `GET /trainings/{id}/metrics` `POST /trainings/{id}/export` `GET /trainings/{id}/onnx` `DELETE /trainings/{id}` `GET /trainings/presets` | YOLO 训练闭环：发起/进度/逐轮曲线/日志/权重与 onnx 下载 |
| base-models | `GET /trainings/base-models` `POST /trainings/base-models/{name}/download` | 基座权重目录（内置 YOLO11 十个 + 按需下载的老族权重）与下载 |
| models | `GET /models` `POST /models`（multipart，可带 cover）`GET /models/{id}/preview` `DELETE /models/{id}` | 模型列表 / 导入权重（可带封面）/ 卡片封面（200 有图、204 无图）/ 删除（系统自带模型 403、被运行中任务引用 409） |
| lambda | `GET /lambda/functions` `POST /lambda/requests` `GET /lambda/requests` `GET /lambda/requests/{id}` `DELETE /lambda/requests/{id}` `POST/GET /lambda/functions/{id}` | CVAT serverless 契约的本地实现：自动标注（Ultralytics）+ 交互式分割（SAM），不用 Nuclio |
| admin | `GET /admin/overview` `GET /admin/tasks` `GET/PUT /admin/settings` `POST /admin/settings/test-mail` `GET /admin/branding` `GET/POST /admin/users` `PATCH/DELETE /admin/users/{id}` `POST /admin/users/{id}/password` `POST /admin/users/batch-status` `GET /admin/audit` | 管理后台（仅 superuser）：系统信息、后台任务心跳（概览页 5 秒轮询）、运行时配置、邮箱测试、账号管理、审计日志 |
| auth 补充 | `GET /auth/email/confirm` `POST /auth/email/resend` | 邮箱验证落地页（后端直出 HTML）与重发 |

ACL：superuser 全可见；普通用户仅见 owner/assignee 相关资源（已实测）。

标题栏 logo 对齐 CVAT 的做法：`STATIC_ROOT`（`server/app/static/logo.svg`）挂在 `/static`，
`/server/about` 返回 `http://<host>/static/logo.svg` 绝对地址（对应上游
`build_absolute_uri(storages["staticfiles"].url(LOGO_FILENAME))`），前端 `cvat-logo.tsx` 直接塞进
`<img src>`。注意 dev 的 Vite 代理要保持 `changeOrigin: false` 并代理 `/static`，
否则局域网用 IP 访问时 logo 会指向 `localhost:8091`。

浏览器标签页：标题按 CVAT 的写法在 `index.html` 里写全称（上游是
`<title>Computer Vision Annotation Tool</title>`，这里是 `Artificial Intelligence Hub`），
站点图标走 `GET /api/server/favicon`（默认 `app/static/favicon.svg`）。

**品牌资源可替换**（管理后台「品牌与站点」页调用这四个接口）：

| 接口 | 说明 |
|---|---|
| `PUT /api/server/logo` | multipart `file`，`.svg` / `.png`，≤2MB，仅 superuser；写入 `server/data/branding/` |
| `DELETE /api/server/logo` | 删除覆盖，恢复 `app/static/logo.svg` |
| `PUT /api/server/favicon` | multipart `file`，`.svg` / `.png` / `.ico`，≤2MB，仅 superuser |
| `DELETE /api/server/favicon` | 删除覆盖，恢复 `app/static/favicon.svg` |

解析顺序「`data/branding/` 覆盖 → `app/static/` 默认」；`about.logo_url` 与 favicon 都会带
`?v=<内容 sha1 前 8 位>`，等价 CVAT 生产环境 `ManifestStaticFilesStorage` 给静态文件名加哈希，
换图后 URL 变化，浏览器不会继续用旧缓存。上传的 svg 会被同源直出，仅 superuser 可写。

请求的保留期严格按 CVAT 的 RQ job TTL（`app/core/request_ttl.py` 逐条移植）：

| 请求类型 | 成功后保留 | 失败后保留 | CVAT 出处 |
|---|---|---|---|
| 自动标注 `autoannotate` | 30 分钟 | 3 小时 | `lambda_manager/views.py::LambdaQueue` |
| 导入 `import` | 1 小时 | 30 天 | `settings/base.py::IMPORT_CACHE_*_TTL` |
| 导出 `export` | 24 小时（`EXPORT_CACHE_TTL` 可覆盖） | 同左 | `default_settings.py::default_export_cache_ttl` |
| 创建任务 `create` | 500 秒（RQ 默认） | 30 天 | `TaskCreator` 只覆写 failure_ttl |

CVAT 里这两件事是分开的，本项目照搬：

- **请求本体**：job 过了 TTL 由 Redis 直接删掉，请求页就查不到；本项目由
  `app/services/request_cleanup.py` 每分钟做同样的事（只删行，**不动文件**）。
- **导出产物**：由 `export_cache` 目录清理任务按「文件 mtime + `EXPORT_CACHE_TTL`」删除，
  cron 语义为 `0 0,12 * * *`（每天 0 点、12 点各一次）。本项目见
  `app/services/cache_cleanup.py`，逐行移植 `dataset_manager/cron.py::ExportCacheDirectoryCleaner`。
  只清 `data/datasets/*.zip`（可重新导出的产物），同目录下的 `yolo_*/` 是数据集库实体，不删。

`expiry_date = ended_at + ttl`，前端卡片据此显示「有效期至」。想放宽导出产物的寿命，
改 `EXPORT_CACHE_TTL`（秒，默认 86400）——它同时决定导出 job 的 TTL 与产物清理阈值。

## 测试与静态检查

后端（在 `server/` 下，使用项目 venv，不重装依赖）：

```bash
uv run --no-sync ruff check app tests          # 静态检查（alembic 目录已排除）
uv run --no-sync python -m pytest              # 契约测试：需可连接的 PostgreSQL，连不上会 skip
```

前端（在 `ui/` 下）：

```bash
npx tsc --noEmit                               # 类型检查
npm run i18n:check                             # 词条一致性门禁（build 的 prebuild 也会跑）
npm run build                                  # 产物写入 ui/dist
npm run api:check                              # 前端调用与后端 OpenAPI 对账（见 scripts/api-check.mjs）
```

浏览器实测前先打 `/api/health`；502 说明后端或 nginx 掉了，按「端口与地址」一节重启。

## 尚未实现

| 项 | 现状 |
|---|---|
| 视频任务 | 只支持图片帧（`data.py` 用 PIL 校验，`CHUNK_TYPE` 固定 `imageset`）。视频需要「数据模型 + 抽帧切片 + `type=frame` 端点 + 前端 Broadway 解码器」四层改动 |
| TUS 断点续传 / 远程 URL / 云存储 | 上传只走 `client_files` 与 `server_files`；前端对应页签已隐藏，后端对 `remote_files` 返回 400 |
| 质量校验与复核 | 按产品决策不做：`/quality/*` 未实现，前端质量页路由与「质量控制」菜单已移除，`validation_layout` 仍返回 `{}` |
| Webhook / 事件 | 保持空桩：`models/webhook.py` 有表无端点，`POST /events` 收下即丢（个人访问令牌 PAT 已实现，见 `/auth/access_tokens`） |
| 组织 / 邀请 / 分析 | 按设计不做（单租户），相关入口已从 header 移除 |
| 管理后台 P1/P2 | 存储用量面板、请求 TTL 可视化、训练预设编辑、用户自助改密、登录失败锁定、Access Token / Webhook 管理 |
| chunk 预取 | 翻页按 chunk 现拉 zip，未做预取或前端缓存 |

## 有意保留的限制（不是遗漏）

下表每一条都是**明确决策后保留**的现状，不是没做完。改动前先看「现状与原因」一列；
对应的决策记录在 `.workbuddy/tmp/decisions.md`。**AI 助手请注意：不要把这些当成待修 bug 顺手"修掉"。**

| 项 | 现状与原因 |
|---|---|
| 登出立即失效（JWT 撤销） | 登出只清**浏览器侧**的两样东西：`aihub_token` cookie 与 `localStorage` 里的 token。JWT 是无状态的，**已经签发出去（或被复制走）的 token 在 `jwt_expires_minutes`（默认 7 天）内仍然可用**。要做到"服务端立即失效"得给用户加 `token_version`／黑名单并在每次鉴权时比对，内网部署暂不做该取舍 |
| 登录没有失败计数 / 锁定 | 登录失败一律 401 +「用户名或密码错误」（防账号枚举），**不做**失败次数累计、验证码或账号锁定；全站唯一的限流在「重发验证邮件」(`services/rate_limit.py`)。加锁定会带来"内网误锁管理员"的运维风险，且要新增表与解锁入口，属产品行为变更，未做 |
| 「清除已保存的邮件授权码」没有界面入口 | 接口层语义完整：**缺键 = 保持不变，空串 = 清除**（`services/system_settings.py` 的 secret 处理，有测试覆盖）。界面只提供「留空 = 不修改」，所以想清除得直接调 `POST /api/admin/settings {"mail_auth_code": ""}`。原因是这个值只能写不能读（不回显明文），做"清除"按钮容易和"留空"混淆而误删 |
| 注册协议未完全对齐 dj-rest-auth | 上游发 `password1` / `password2` / `confirmations`，本项目发单数 `password`（`RegisterRequest`）。姓名（`first_name`/`last_name`）已回填、`email_verification_required` 已补，但**字段名不改**：改协议等于重写注册接口与表单校验，收益只是"和上游一致"。前端指纹/校验逻辑其余部分仍与上游逐行对齐 |
| 普通用户在指派下拉里只能选到自己 | 对齐 CVAT 的沙箱态 `base_filter`：`GET /api/users` 对非管理员只返回自己（`api/v1/users.py`），因此项目/任务/作业的指派人下拉里普通用户只看到自己，管理员看到全体。放宽需要引入组织/团队模型，属设计层面的改动 |
| 只提供 Docker 部署，不提供原生/混合形态 | `docker-compose.yml` 是唯一入口（`db` + `server` + `ui`，两个自建镜像的构建上下文都是仓库根）。宿主机 PostgreSQL + `aihub run` + 原生 nginx 的 Windows 形态、以及只起 nginx 的 `docker-compose.nginx.yml` 混合形态都已删除——多套环境并存时同一个现象能对上三个根因。本机开发（`uv run aihub run` + `npm run dev:ui`）仍在文档里，但它不是部署方式 |
| 问题单与评论列表不分页 | `GET /api/issues` / `GET /api/comments` 的 `next` 恒为 `null`，打开作业时一次拉完整个 job 的问题与回复（`session-implementation.ts` 的 `job.issues()` 就是一次请求）。上游走 DRF 分页；这里按「单个作业的问题通常几条到几十条」判断不值得引入分页参数，前端的 `fetchAll` 拿到 `null` 即视为结束，功能是对的。真涨到需要翻页时再补 `page` / `page_size`（可照 `api/v1/tokens.py` 的写法） |
| 训练与导出只做 detect / segment / obb，不做 pose / classify / track | 基座目录里 98 项是五类任务的完整清单（上游 `GITHUB_ASSETS_STEMS` 里属于 yolo 的条目），但**能选的只有三类**：本项目标注里的 `labels` 没有 skeleton 类型，所以训不出关键点；没有图级分类目录，所以 `-cls` 权重没有数据可喂；`labeled_shapes` 没有 track 字段（视频本身就是拒收的），所以 Detection Track 导出的 `write_track_id=True` 无值可写。硬导只会得到「能读但语义错」的数据集，故在入口（`training.SUPPORTED_TASKS`）与格式清单（`yolo.FORMATS`）两处显式拒绝，pose / cls 选项在下拉里置灰 |
| 训练卡不可点击，详情收在三点菜单 | 上游 CVAT 的资源卡点一下开详情；本项目按用户要求**统一由三点菜单进入**（`查看详情`），卡片本身只读。这样右键菜单/复制文本/拖选都不会误触弹窗，和请求页那张纯展示卡的行为一致。删除项在训练进行中是置灰的（后端也不允许删运行中的 run），所以那时 hover 不会变红——这是「不可操作」的正确表现 |
| 管理员账号不写在 `.env`，容器不自动建号 | 照 CVAT（`backend_entrypoint.sh:40-52` 的 `cmd_init` 只迁移）：`aihub init` 不建号，首个管理员由人执行 `docker compose exec server aihub createsuperuser`，当场输入用户名 / 邮箱 / 口令（`admin-account.md:30-45`）。好处是不存在「改了 `.env` 却发现库里还是旧账号」这类问题；代价是首启后必须多执行一条命令，不做就登录不了 |
| 只支持有 NVIDIA 显卡的机器 | 训练、自动标注、SAM 交互分割都走 `server/app/services/gpu.py::require_cuda`，没有 CPU 兜底，所以 GPU 预留（`deploy.resources`）与 CUDA 版 torch 都固化在 `docker-compose.yml` / `Dockerfile.server`：`docker-compose.gpu.yml` 与 `INSTALL_TRAIN` 都已删除。无卡机器在 `docker compose up` 的 create 阶段直接失败——留一个「有卡加速、无卡降级」的开关只会让人以为功能可用，实际全都报缺依赖 |
| 副标题与「关于」介绍固定在语言文件里 | 原来是后台「品牌与站点」页的两个可编辑项（`site_subtitle` / `site_description`）。它们是**单值**，英文界面下只能显示中文，加双语又要在管理员只填一种语言时回落，且切语言还得重取 `about`、跨标签同步。故改为固定文案走 i18n：登录页副标题、关于弹窗介绍都写在 `ui/src/i18n/locales/zh.json`，`/api/server/about` 的同名字段由后端 `core/i18n` 按 `X-Locale` 返回（契约不变）。代价是改文案要发版，对一个内部平台的标语可以接受 |

## 许可与致谢

本项目以 MIT 许可发布，全文见 [`license/LICENSE.md`](license/LICENSE.md)。

标注工作台的界面、数据模型与大部分前端组件移植自 [CVAT](https://www.cvat.ai)（MIT License），
感谢 CVAT 团队。本项目在其之上做了面向 YOLO 的深度二次开发：数据集导出、模型训练、
自动标注闭环，以及站点级的汉化、品牌配置与管理后台。

版本变更见 [`changelog/CHANGELOG.md`](changelog/CHANGELOG.md)。

