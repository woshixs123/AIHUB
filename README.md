# AIHUB

图片标注 + YOLO 训练一体化平台。界面、数据模型与大部分前端组件移植自 [CVAT](https://www.cvat.ai)（MIT，参考版本 2.84.1-alpha），在其之上做了数据集导出、YOLO 训练与自动标注闭环，以及站点级汉化、品牌配置和管理后台。

详细设计见 [架构设计](./docs/AIHUB-架构设计.md)、[数据库设计](./docs/数据库设计.md)、[依赖版本清单](./docs/依赖版本清单.md)、[i18n 计划](./docs/i18n-plan.md)。

**只部署在有 NVIDIA 显卡的机器上**：训练、自动标注、SAM 交互分割全部走 CUDA，没有 CPU 兜底。

## 快速部署

三个容器就是全部：`db`（PostgreSQL）+ `server`（FastAPI）+ `ui`（nginx 托管前端）。宿主机只需 Docker 和 NVIDIA 驱动，不用装 PostgreSQL / Python / Node / nginx。跨平台（Windows / WSL / Linux）同一套流程。

**1. 准备配置**

```bash
cp .env.example .env          # Windows: Copy-Item .env.example .env
# 编辑 .env，把 JWT_SECRET 换成随机串：
#   python -c "import secrets;print(secrets.token_urlsafe(48))"
```

**2. 起全栈**

```bash
docker compose up -d --build
```

首次构建 20–40 分钟（CUDA 版 torch 等 AI 依赖约 4–5 GB，另加系统内置模型权重 536 MB），
之后依赖层与内置权重层都命中缓存。

**3. 建首个管理员**

容器不会自动建号（对齐 CVAT），必须手工执行一次，交互填用户名 / 邮箱（可留空）/ 口令：

```bash
docker compose exec server aihub createsuperuser
```

**4. 访问**

`http://<局域网IP>:8080`（端口由 `AIHUB_PUBLIC_PORT` 决定，默认 8080）。

> `localhost` / `127.0.0.1` 被 nginx 刻意挡成 404，本机自测也要用局域网 IP——邮件里的验证/重置链接按请求 Host 拼接，允许回环会发出"只有本机能打开"的链接。

### 内置模型（烘在镜像里，不进数据卷）

系统自带 11 个权重——SAM2 `sam2.1_t.pt`（魔棒交互分割）+ YOLO11 十个（n/s/m/l/x 的
detect 与 segment）——由**镜像构建期**下载到 `/app/builtin_models`，运行期只读：

```bash
server/builtin_models/manifest.txt   # 清单（唯一真源，含 SAM）
server/builtin_models/*.pt           # 权重：镜像里 /app/builtin_models
server/builtin_models/covers/*.webp  # 出厂封面
```

| 行为 | 说明 |
|---|---|
| 构建 | `Dockerfile.server` 在依赖层之后逐个下载（与上游 CVAT 在 serverless 镜像里 `curl` 权重同构）。**需能访问 github.com**；拉不到就构建失败，不会产出"少一半模型"的镜像。改后端代码不会触发重下，只有清单变化才重跑这一层 |
| 运行 | 不联网、不下载。启动只做一次 `stat` 体检，缺了打警告（`aihub doctor` 也能看到），不会偷偷写进 `AIHUB_DATA_DIR` |
| 升级/清库 | `docker compose down -v`、换数据目录、删宿主 `server/data/` 都不会影响内置模型——它属于镜像层 |
| 本机开发 | 裸跑（`uv run aihub run`）时执行一次 `aihub fetch-builtin`，把权重补到 `server/builtin_models/`（与镜像共用同一份清单和下载器；`*.pt` 均不入库） |
| 体积 | 11 个权重约 536 MB，镜像相应变大（首次构建本来就要 20–40 分钟） |

> 其余基座权重（YOLO26 / 12 / v10 / v9 / v8 / v5）仍按需下载，落在 `server/data/models/`
> （用户数据卷），训练页下拉框点「下载」才会拉。

### GPU 前置（缺一不可）

| 平台 | 要做什么 |
|---|---|
| Windows + Docker Desktop | 装最新 NVIDIA 驱动即可，WSL2 自带 CUDA 直通，不需要 Container Toolkit |
| Linux / WSL 原生 Docker | 装 NVIDIA Container Toolkit，然后 `sudo nvidia-ctk runtime configure --runtime=docker && sudo systemctl restart docker` |

先验证卡在容器里可见，再部署：

```bash
docker run --rm --gpus all nvidia/cuda:12.4.0-base-ubuntu22.04 nvidia-smi
docker compose exec server \
  python -c "from app.services.gpu import cuda_name, is_cuda_available; print(is_cuda_available(), cuda_name())"
```

无卡机器在 create 阶段直接报 `could not select device driver "" with capabilities: [[gpu]]`，三个容器一起起不来。这是有意的：GPU 预留与 AI 依赖都固化在 `docker-compose.yml` / `Dockerfile.server`，没有开关（原 `docker-compose.gpu.yml` 与 `INSTALL_TRAIN` 已删除），留"有卡加速、无卡降级"只会让人以为功能可用、实际全报缺依赖。

### Windows 宿主放行 8080

防火墙按**网络配置文件**分表，弹窗默认只勾"公用"，专用网络下别的设备就连不上。管理员终端执行一次（按端口放行，与监听进程无关）：

```powershell
.\scripts\allow-lan.ps1          # -Check 查看现状，-Remove 撤销
```

验证：`Get-NetConnectionProfile` 看当前网络类型，另一台机器打开 `http://<本机IP>:8080/api/health` 返回 `{"status":"ok"}` 即通。

### 日常运维

```bash
docker compose logs -f server
docker compose up -d --build server    # 只改了后端，只重建 server（db/ui 不动，依赖层命中缓存）
docker compose up -d --build ui        # 只改了前端
docker compose exec server aihub changepassword admin
docker compose down                    # 停，数据在宿主数据目录与 db 卷里，不会丢
```

## 配置

配置真源是**仓库根 `.env`**，后端、`aihub` CLI、`docker compose` 都读它。

| 文件 | 用途 |
|---|---|
| `.env`（gitignore） | **只放部署项**：对外端口、数据库名、`JWT_SECRET`、注册开关、构建代理。从 `.env.example` 复制 |
| `server/.env`（gitignore） | **只放本机裸跑项**：本机数据库连接串、监听地址。部署时不要创建/复制，见下方说明 |

> 本机开发用的数据库地址、代理等**不要写进根 `.env`**：compose 会把 `BUILD_HTTP_PROXY` 作为构建参数传给镜像，在 WSL/Linux 上若指向 Windows 本机的 Clash 地址（`host.docker.internal:7890`），uv 会卡在拉包。根 `.env` 保持纯部署配置，本机项放 `server/.env`。

- **数据库免密**：`db` 用 `POSTGRES_HOST_AUTH_METHOD: trust`（对齐上游 CVAT），不发布 5432、只在 compose 网络内可达，`.env` 不需要 `POSTGRES_PASSWORD`。旧 volume 若用口令初始化过，`pg_hba.conf` 不会自动变 trust，需 `down -v` 重建（清库）或进容器改。
- **数据位置**：`server/data` 是宿主目录 bind mount（容器内恒 `/app/data`），默认 `./server/data`，`down` 甚至 `down -v` 都不动它，备份就是拷目录。要换位置（Linux 生产建议 `/srv/aihub/data`）在 `.env` 里写 `AIHUB_DATA_DIR` / `AIHUB_SHARE_DIR`。数据库在 named volume `aihub-db-data`，`down -v` 会清库，备份用 `pg_dump`。
- **迁移数据**：全栈用独立的 postgres 容器，与宿主机那套库无关。要把现有数据搬进去：`pg_dump` 宿主机库 → `docker compose exec -T db psql` 灌进容器库，否则打开是空系统。
- **国内拉不到 PyPI** 才在 `.env` 设 `BUILD_HTTP_PROXY`（镜像源已内置）。
- 对外端口改 `AIHUB_PUBLIC_PORT`；后端 8091 不发布到宿主，只有 `ui` 容器能连。

## 功能概览

- **标注**：图片帧 + CVAT 同款画布与标注工作流（框/多边形/点/线/掩码）、问题单与评论、标注指南、SAM2 交互式分割（魔棒）。
- **训练**：YOLO detect / segment / obb，独立子进程跑、不占用 Web 进程；曲线/日志/权重下载、导出 onnx。基座目录 98 项，内置 YOLO11 十个权重。
- **自动标注**：导入 `.pt` / `.onnx` 权重给整个任务打框，按 CVAT serverless 契约实现 `/api/lambda/*`，不需要 Nuclio。
- **管理后台 `/admin`**：系统信息、邮件服务、账号与权限、品牌资源、审计日志；用户菜单另开标签页进入。
- **权限**：superuser 全可见，普通用户只见自己负责的资源；注册账号一律 `user`，不能自助提权；管理员账号不写在 `.env`。

功能的实现取舍见文末两张限制表；API 全量清单以运行时的 Swagger（`/docs`）与 OpenAPI（`/api/openapi.json`）为准，前端调用对账见 `scripts/api-check.mjs`。

## 本机开发（不是部署形态）

```bash
cd server && uv run aihub run      # 后端 8091（无 --reload，改代码要重启）
npm run dev:ui                     # 前端 5173，/api 与 /static 代理到 8091
```

裸跑要装训练依赖时：`cd server && uv sync --extra train`（torch 由 pyproject 的 `pytorch-cu130` 索引钉成 CUDA 版，PyPI 的 Windows 轮子是 CPU-only）。CLI：`aihub init` / `run` / `createsuperuser` / `changepassword`（别名 `reset-password`）/ `doctor`。

检查：

```bash
uv run --no-sync ruff check app tests       # server/ 下，静态检查
uv run --no-sync python -m pytest           # server/ 下，契约测试（连不上 PG 会 skip）
npx tsc --noEmit                            # ui/ 下，类型检查
npm run build                               # 根目录下，构建 + i18n 门禁
npm run api:check                           # 根目录下，前端调用与后端 OpenAPI 对账
```

## 尚未实现

| 项 | 现状 |
|---|---|
| 视频任务 | 只支持图片帧；视频需要数据模型 + 抽帧 + frame 端点 + 前端解码器四层改动 |
| TUS 断点续传 / 远程 URL / 云存储 | 上传只走 `client_files` 与 `server_files`，对应页签已隐藏，后端返回 400 |
| 质量校验与复核 | 按产品决策不做，`/quality/*` 未实现 |
| Webhook / 事件 | 空桩，`POST /events` 收下即丢（个人访问令牌 PAT 已实现） |
| 组织 / 邀请 / 分析 | 按设计不做（单租户），入口已从 header 移除 |
| 管理后台 P1/P2 | 存储用量、请求 TTL 可视化、训练预设编辑、用户自助改密、登录锁定、PAT/Webhook 管理 |
| chunk 预取 | 翻页按 chunk 现拉 zip，未做预取或前端缓存 |

## 有意保留的限制（不是遗漏）

每条都是**明确决策后保留**的现状，不是没做完。**AI 助手请勿把这些当成待修 bug 顺手"修掉"**；决策过程见 `docs/`，结论如下表。

| 项 | 现状与原因 |
|---|---|
| 登出不立即失效 | 只清浏览器侧 cookie 与 token；JWT 无状态，已签发的 token 在有效期内仍可用。要服务端立即失效得加 `token_version`／黑名单 |
| 登录无失败计数 / 锁定 | 失败一律 401 同文案（防账号枚举），不做累计/验证码/锁定；避免内网误锁管理员 |
| 清除邮件授权码无界面入口 | 接口语义完整（缺键=不变，空串=清除），但值只写不读，做"清除"按钮易和"留空"混淆而误删 |
| 注册协议未完全对齐 dj-rest-auth | 发单数 `password` 而非 `password1`/`password2`；改字段名等于重写接口，收益仅是"和上游一致" |
| 普通用户指派下拉只见自己 | `GET /users` 对非管理员只返回自己（对齐 CVAT 沙箱态），放宽需引入组织/团队模型 |
| 只提供 Docker 部署 | 原生/混合形态已删——多套环境并存时同一现象能对上三个根因；本机裸跑是开发方式，不是部署 |
| 问题单与评论列表不分页 | 单个作业的问题通常几条到几十条，不值得引入分页参数；`next` 恒为 `null` 是预期行为 |
| 训练/导出只做 detect / segment / obb | 没有 skeleton 类型（训不出关键点）、没有图级分类目录、`labeled_shapes` 无 track 字段；硬导只会得到"能读但语义错"的数据集，pose/cls 选项置灰 |
| 训练卡不可点击 | 详情统一收在三点菜单，卡片本身只读；避免误触弹窗，与请求页卡片行为一致 |
| 管理员账号不写在 `.env` | 照 CVAT，`init` 不建号，首个管理员人工执行 `createsuperuser`；代价是首启后必须多执行一条命令 |
| 只支持 NVIDIA 显卡 | 无 CPU 兜底，GPU 预留与 CUDA 依赖固化，无卡在 create 阶段直接失败（见上文 GPU 一节） |
| 副标题与"关于"介绍固定走 i18n | 原来是可编辑单值，双语切换要回落且跨标签同步；改为固定文案，代价是改标语要发版 |

## 许可与致谢

本项目以 MIT 许可发布，全文见 [`license/LICENSE.md`](license/LICENSE.md)。标注工作台的界面、数据模型与大部分前端组件移植自 CVAT，感谢 CVAT 团队。版本变更见 [`changelog/CHANGELOG.md`](changelog/CHANGELOG.md)。
