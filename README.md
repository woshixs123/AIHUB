# AIHUB

图片标注与 YOLO 训练一体化平台（v0.0.2beta）。标注工作台的界面、数据模型与大部分前端组件移植自 [CVAT](https://github.com/cvat-ai/cvat)（参考基线 2.84.1-alpha），在其上补齐数据集导出、训练、自动标注与推理闭环，以及站点汉化、品牌配置和管理后台。

设计文档：[架构设计](./docs/AIHUB-架构设计.md) · [数据库设计](./docs/数据库设计.md) · [依赖版本清单](./docs/依赖版本清单.md) · [i18n 方案](./docs/i18n-plan.md)

> **硬件要求**：训练、自动标注、SAM 交互分割均走 CUDA，无 CPU 兜底。仅支持部署在装有 NVIDIA 显卡的机器上。

## 部署

三个容器即全部：`db`（PostgreSQL 18.4）+ `server`（FastAPI）+ `ui`（Nginx + 前端静态资源）。宿主机只需 Docker 与 NVIDIA 驱动，不安装 PostgreSQL / Python / Node / Nginx。Windows、WSL、Linux 流程一致。

### 1. 环境自检

```bash
docker version --format 'server={{.Server.Version}}'      # 必须显示 Server 版本
nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv,noheader
```

Docker Desktop 需开启 Settings → Resources → WSL Integration；Linux 原生 Docker 需先装 NVIDIA Container Toolkit：

```bash
sudo nvidia-ctk runtime configure --runtime=docker && sudo systemctl restart docker
docker run --rm --gpus all nvidia/cuda:12.4.0-base-ubuntu22.04 nvidia-smi
```

### 2. 准备配置

```bash
cp .env.example .env      # Windows: Copy-Item .env.example .env
```

`.env` 只需要六段：访问地址、数据库名、认证、数据目录、构建期源与代理、管理员命令备注。**必改的只有 `JWT_SECRET`**：

```bash
python -c "import secrets;print(secrets.token_urlsafe(48))"
```

`AIHUB_PUBLIC_IP` 填本机局域网 IP（如 `192.168.9.138`），它只用来打印访问地址、不影响监听；留空则自动探测出口网卡。本机裸跑用的连接串放 `server/.env`，不写进根 `.env`——`BUILD_HTTP_PROXY` 会被 compose 当构建参数传进镜像。

### 3. 构建并启动

```bash
docker compose up -d --build
```

`up -d` 不带 `--build` 只会复用已有镜像，首次部署必须带。建议按镜像分开构建，日志清晰、失败时只重跑出错的那一层：

```bash
docker compose build server    # 依赖层 + 内置权重层，耗时主要在这一次
docker compose build ui
docker compose up -d
```

首次构建 20–40 分钟，镜像约 22 GB（CUDA 运行库与 torch 占绝大部分）：

| 阶段 | 内容 | 首次耗时 |
|---|---|---|
| `db` | 拉取 `postgres:18.4-alpine` | 1–2 分钟 |
| `server` 依赖层 | CUDA 版 torch、ultralytics、opencv、onnxruntime（约 2.5–3 GB 下载） | 15–30 分钟 |
| `server` 权重层 | 内置模型 11 个权重（537 MB）下载到 `/app/builtin_models` | 3–10 分钟 |
| `ui` | npm 安装 + Vite 构建 → Nginx 镜像 | 3–8 分钟 |

构建期有两处需要外网：PyPI（默认官方源，国内可在 `.env` 里放开镜像源 `UV_INDEX`）与 GitHub Release（内置权重）。改后端代码不会触发依赖层与权重层重跑，只有 `server/pyproject.toml` / `uv.lock` / `server/builtin_models/manifest.txt` 变化才会。拉不动时在 `.env` 填 `BUILD_HTTP_PROXY=http://host.docker.internal:7890`（替换为实际代理）后重跑构建。

两类失败可直接定位，均为预期行为：

- `could not select device driver "" with capabilities: [[gpu]]`：WSL 内 `nvidia-smi` 不通，先修驱动透传。
- 权重层下载超时：GitHub 不可达，配置 `BUILD_HTTP_PROXY`；构建失败优先于产出缺模型的镜像。

### 4. 创建管理员

容器不会自动建号（对齐 CVAT），首个管理员需人工创建：

```bash
docker compose exec server aihub createsuperuser
```

管理员账号不写在 `.env`。改密码：`docker compose exec server aihub changepassword <用户名>`。

### 5. 访问与验证

浏览器打开 `http://<AIHUB_PUBLIC_IP>:<AIHUB_PUBLIC_PORT>`（默认 8080）。不知道填什么 IP 时先看 `doctor` 打印的「用户访问」：

```bash
docker compose ps                                        # 三个 Up，db/server 为 healthy
curl -s localhost:8080/api/health                        # {"status":"ok"}
docker compose exec server aihub doctor                  # 访问地址、内置模型 11/11、目录、数据库、端口
```

登录后应看到：模型页自带 **Segment Anything 2.0** 卡片，训练页基座模型下拉框中 YOLO11 十项为可用状态。

> `localhost` / `127.0.0.1` 被 Nginx 刻意返回 404，本机自测也用局域网 IP：邮件中的验证与重置链接按请求 Host 拼接，允许回环会生成只有本机能打开的链接。

### Windows 放行端口

防火墙按网络配置文件分表，默认只放行「公用」，专用网络下其他设备无法访问。管理员终端执行一次：

```powershell
.\scripts\allow-lan.ps1          # -Check 查看，-Remove 撤销
```

## 配置

配置真源是仓库根 `.env`，后端、`aihub` CLI 与 compose 都读取它。

| 项 | 说明 |
|---|---|
| 访问地址 | `AIHUB_PUBLIC_IP`（本机局域网 IP，仅用于打印访问地址）+ `AIHUB_PUBLIC_PORT`（宿主对外端口，默认 8080）。两者都不影响服务监听 |
| 数据目录 | 根 `.env` 里显式两行：`AIHUB_DATA_DIR=./server/data`、`AIHUB_SHARE_DIR=./server/share`，相对路径以仓库根为基准。备份即拷贝目录；生产建议改 `/srv/aihub/data` |
| 数据库 | `db` 使用 `POSTGRES_HOST_AUTH_METHOD: trust`，不发布 5432、仅 compose 网络内可达，`.env` 无需 `POSTGRES_PASSWORD`。数据在 named volume `aihub-db-data`，`down -v` 会清库，备份用 `pg_dump`；若该 volume 曾以口令初始化，`pg_hba.conf` 不会自动转 trust，需 `down -v` 重建或进容器修改 |
| 端口 | 对外仅 `AIHUB_PUBLIC_PORT`（默认 8080）。server 监听 8091，不发布到宿主，只有 `ui` 容器可连 |
| 磁盘回收 | 训练进入终态后自动删掉该次训练的导出目录（数据集 `manifest.json` 留一份到 `runs/run_<id>/`），图片按引用回收；兜底每 0/12 点跑一次。阈值 `STORAGE_ORPHAN_TTL_HOURS`（默认 24）与 `STORAGE_GC_GRACE_SECONDS`（默认 3600），手动执行 `aihub prune`（默认只预览，`--apply` 才删） |
| 构建源 | `UV_INDEX`（默认官方源，清华 / 阿里源已在 `.env.example` 里注释备选）只作用于 `docker compose build`；torch / torchvision 不受它影响，由 `server/pyproject.toml` 的 `pytorch-cu130` 显式索引钉死 |
| 迁移旧数据 | 全栈使用独立 postgres 容器，与宿主机数据库无关。搬运方式：宿主机 `pg_dump` → `docker compose exec -T db psql` |

## 内置模型

系统自带 11 个权重：SAM2 `sam2.1_t.pt`（魔棒交互分割）与 YOLO11 十个（n/s/m/l/x 的 detect 与 segment）。它们在**镜像构建期**写入 `/app/builtin_models`，运行期只读，与用户数据卷彻底分离。

```text
server/builtin_models/manifest.txt    # 清单（唯一真源）
server/builtin_models/covers/         # 出厂封面（webp）
```

| 场景 | 行为 |
|---|---|
| 构建 | `Dockerfile.server` 在依赖层之后按清单下载，与上游 CVAT 在 serverless 镜像里下载权重同构 |
| 运行 | 不联网、不下载，启动仅做只读体检；缺失时告警并出现在 `aihub doctor` |
| 清库 / 换机 | `down -v`、删除宿主 `server/data/`、更换数据目录都不影响内置模型 |
| 本机开发 | 裸跑前执行一次 `aihub fetch-builtin`，补齐到 `server/builtin_models/`（与镜像共用清单与下载器） |

其余基座权重（YOLO26 / 12 / v10 / v9 / v8 / v5）仍按需下载，落在数据卷 `server/data/models/`，在训练页下拉框中点击下载才拉取。用户导入的 `.pt` / `.onnx` 与管理员上传的封面同样只写数据卷。

## 日常运维

```bash
docker compose logs -f server
docker compose up -d --build server    # 只改后端
docker compose up -d --build ui        # 只改前端
docker compose down                    # 停止；数据在宿主目录与 db 卷中
docker compose down -v                 # 停止并清空数据库（数据目录不受影响）
```

磁盘占用主要来自训练产物与数据集导出目录，回收有两层：

```bash
docker compose exec server aihub prune           # 预览：会删什么、能释放多少（dry-run）
docker compose exec server aihub prune --apply   # 真正删除
```

训练结束后导出目录由后端自动清理（`runs/run_<id>/` 保留权重与日志）；`prune` 用来收历史遗留与孤儿，顺序是「导出目录 → 孤儿 run → 孤儿图片」——导出目录里是图片的硬链接，不先删它，图片的空间释放不出来。

## 功能

- **标注**：图片帧、CVAT 同款画布与工作流（框 / 多边形 / 点 / 线 / 掩码）、问题单与评论、标注指南、SAM2 交互式分割。
- **训练**：YOLO detect / segment / obb；独立子进程执行，不占用 Web 进程；提供曲线、日志、权重下载与 ONNX 导出。基座目录 98 项。
- **自动标注**：导入 `.pt` / `.onnx`，按 CVAT serverless 契约实现 `/api/lambda/*`，无需 Nuclio。
- **管理后台** `/admin`：系统信息、邮件服务、账号与权限、品牌资源、审计日志。
- **权限**：superuser 全量可见，普通用户仅见自己负责的资源；注册账号恒为 `user`。

API 全量清单以运行时 Swagger（`/docs`）与 OpenAPI（`/api/openapi.json`）为准，前后端契约对账见 `npm run api:check`。

## 项目结构

```text
Dockerfile.server / Dockerfile.ui / docker-compose.yml
server/                  FastAPI 后端与 aihub CLI
server/builtin_models/   内置权重清单与出厂封面（权重文件不入库）
ui/                      React + Vite（内部包 aihub-core / canvas / data）
deploy/ license/ changelog/ docs/ scripts/
```

## 本机开发

本机裸跑不是部署形态：

```bash
cd server && uv run aihub run      # 后端 8091，无 --reload，改代码需重启
npm run dev:ui                     # 前端 5173，/api 与 /static 代理到 8091
```

裸跑需要训练依赖时执行 `cd server && uv sync --extra train`（torch 由 `pyproject.toml` 的 `pytorch-cu130` 索引钉成 CUDA 版）。CLI 子命令：`init` / `run` / `createsuperuser` / `changepassword`（别名 `reset-password`）/ `fetch-builtin` / `doctor`。

提交前跑门禁：

```bash
cd server && uv run --no-sync ruff check app tests
cd server && uv run --no-sync python -m pytest
npm run typecheck
npm run build              # 含 i18n 校验（scripts/i18n-check.mjs）
npm run api:check          # 前后端接口对账
node scripts/gen-deps-doc.mjs   # 依赖变更后重生成 docs/依赖版本清单.md
```

## 范围与限制

以下条目为明确决策后的现状，不是未完成的缺陷。

| 项 | 现状 |
|---|---|
| 视频任务 | 仅图片帧；支持视频需数据模型、抽帧、frame 端点与前端解码器四层改动 |
| 上传方式 | 仅 `client_files` 与 `server_files`；TUS 断点续传、远程 URL、云存储入口已隐藏，后端返回 400 |
| 训练任务类型 | 仅 detect / segment / obb；无 skeleton 数据模型与图级分类，pose / cls 选项置灰 |
| 部署形态 | 仅 Docker；原生与混合形态已删除，本机裸跑仅用于开发 |
| 登出与登录 | 登出只清客户端 cookie 与 token，JWT 无状态，已签发 token 在有效期内仍可用；登录失败统一 401 且无计数锁定 |
| GPU | 仅 NVIDIA，无 CPU 兜底，无卡在 create 阶段失败 |
| 管理员账号 | 不写入 `.env`，`init` 不建号，首个管理员人工创建 |
| 组织 / 邀请 / 分析 / 质量校验 | 单租户设计，不做；`/quality/*` 无实现，组织与邀请入口已移除 |
| Webhook / 事件 | `POST /events` 接收后丢弃；PAT 已实现 |
| 副标题与「关于」 | 固定走 i18n，不随语言切换的可编辑单值已移除 |
| 普通用户指派范围 | `GET /users` 对非管理员只返回自己（对齐 CVAT 沙箱态），放宽需引入组织模型 |
| 管理后台路线图 | 存储用量、请求 TTL 可视化、训练预设编辑、用户自助改密、登录锁定、PAT / Webhook 管理 |

## 许可与致谢

本项目以 MIT 许可发布，全文见 [license/LICENSE.md](./license/LICENSE.md)，也可通过 `/api/server/license` 获取。标注工作台界面、数据模型与大部分前端组件移植自 [CVAT](https://github.com/cvat-ai/cvat)，感谢 CVAT 团队。版本变更见 [changelog/CHANGELOG.md](./changelog/CHANGELOG.md)。
