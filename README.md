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

首次构建需要下载 CUDA 运行库、torch 与内置权重。后续可以继续使用上面的命令，也可先执行 `docker compose build server ui`，再执行 `docker compose up -d`。只执行 build 不会切换运行中的容器。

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
| 数据目录 | 两种部署均使用 `AIHUB_DATA_DIR=./server/data`、`AIHUB_SHARE_DIR=./server/share`，相对仓库根目录解析。原生旧配置 `DATA_ROOT`、`SHARE_ROOT` 仍相对 `server/` 解析，新变量优先 |
| 数据库 | Docker：trust 免密，不发布 5432；数据在 named volume，`docker compose down -v` 会清库，备份用 `pg_dump`；原生：`DATABASE_URL` 指向本机 PostgreSQL |
| Python 源 | 默认官方 PyPI，可设置 `UV_INDEX` 切换。torch 和 torchvision 使用单独的 PyTorch cu130 源 |
| 构建代理 | `BUILD_HTTP_PROXY` 可选。原生示例为 `http://127.0.0.1:7890`，Docker Desktop 示例为 `http://host.docker.internal:7890`。仅使用代理时保持 `UV_INDEX` 注释 |
| 业务设置 | 注册、上传、缓存、时区和训练保留策略使用相同的变量与默认值。未配置时关闭自助注册，`AIHUB_WORKERS` 需为 1 |
| 旧数据迁移 | 独立 postgres 容器，与宿主库无关：宿主 `pg_dump` → `docker compose exec -T db psql` |

原生部署由 `run.py` 启动。`NGINX_HOME` 指向 Nginx 安装目录，`AIHUB_HOST` 和 `AIHUB_PORT` 控制后端监听，`DATABASE_URL` 指向本机或外部 PostgreSQL。Compose 通过服务名 `server:8091`、`db:5432` 通信，宿主机只发布 UI 端口，Nginx 随 UI 镜像提供。

`run.py` 只把构建代理传给 uv 同步和 npm 安装、构建。手动 `aihub fetch-builtin` 也会读取代理。应用运行时不会自动启用该构建代理。原生换源时在临时目录重新解析并核对包名和版本，保留仓库锁文件。已有 `.env` 不会随模板更新，升级时按需补齐选项。旧的自定义数据目录请先核对路径再切换，新设置下训练、数据集、模型、封面、标注指南和品牌文件默认跟随数据根目录。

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

### 自动标注与分割导出

在任务或标注工作台选择 yolo11n-seg.pt 后，同名掩码标签默认输出可用画笔编辑的 Mask。需要多边形时启用转换，混合类型任务请先核对跳过的映射。用户删除的映射不会因转换开关恢复，切换模型会重新匹配。

感兴趣区域以原图像素填写左上角 x、y 和宽高，接口使用左上角和右下角坐标，右、下边界不包含在内。工作台还可以框选，SAM 提示点和框须位于区域内。清空即恢复整图。整任务对所有有效帧使用同一像素范围，超出任一帧边界时拒绝启动。局部识别禁止清理已有标注。分类模型不支持此功能。

YOLO 分割导出和训练使用同一转换逻辑。Mask 仅在导出时解码，各有效外轮廓单独生成一行。YOLO 平面多边形无法保留孔洞。请查看 manifest.json 的 stats.conversion 和 warnings，核对实例数、拆分、孔洞及跳过原因。损坏的 Mask 或非空标注整帧转换失败会停止导出。真实背景图仍由 include_empty 控制。

### 接口检查说明

许可证和分语言的分页更新日志均纳入 OpenAPI。接口检查仍会列出四条训练路径。训练详情通过动态拼接路径调用日志续读 <code>/log/tail</code> 和实时事件流 <code>/logs/stream</code>，静态检查无法完整识别。<code>/log</code> 提供纯文本日志，<code>POST /export</code> 保留 ONNX 导出兼容接口，当前前端通过 <code>GET /onnx</code> 下载。

### 0.1.4beta 训练与升级

升级前请备份 PostgreSQL 和数据目录。在维护窗口使用原生入口执行正常初始化迁移，或在 server 目录中使用项目虚拟环境执行 `python -m alembic upgrade head`。迁移 `d13000000008` 扩展标签与标注类型，保存骨架定义并级联删除关键点。存在骨架记录时迁移会拒绝降级，回退时应恢复升级前的一致备份。

| 训练任务 | 数据来源 | 结果 |
|---|---|---|
| Detect | 矩形及可转换几何 | Box mAP |
| Segment | Mask、Polygon 等有效轮廓 | Mask mAP |
| OBB | 旋转框及可转换轮廓 | OBB mAP |
| Classification | 每张图片一个图级 Tag | Top-1、Top-5 |
| Pose | 二维 Skeleton 和关键点 | Pose 及 Box mAP |

在项目中创建标签并完成标注，再从创建训练页选择对应基座，缺失的基座可按需下载。分类使用 `train/000000/a.jpg`、`val/000000/b.jpg` 等类别目录，`labels.json` 和 `.ndjson.yaml` 保存类别名称。每类至少两张内容不同的图片，同内容分到同一子集。未打 Tag 的图片跳过，不同类别冲突会阻止训练。默认输入尺寸 224。

姿态标注从“添加骨架”进入，可以在画布上自定义关键点，也可以用左侧的 SVG 上传按钮导入 [COCO 17 点模板](docs/coco-17.svg)。标准 COCO 点名和顺序会自动匹配左右翻转关系。自定义骨架可在“JSON 编辑”中设置 `flip_idx`。按子标签顺序写入 `class cx cy w h x1 y1 v1 ...`，坐标归一化，可见、遮挡、缺失分别为 2、1、0。data.yaml 使用 `kpt_shape: [17, 3]` 等实际维度。左右翻转索引从 0 开始并且必须双向对应，缺少映射时禁用翻转。训练要求各类别的点名、点序与翻转关系一致。自定义模型请核对关键点映射。暂不支持视频跟踪、三维或多标签分类训练。

训练临时目录优先使用同卷硬链接。链接失败时右上角警告一次并自动复制受影响的图片，读写失败则停止。详情中的额外容量按复制字节统计，文件管理器列出的逻辑大小可能重复计入硬链接。训练进程退出后回收临时数据集，保留运行记录和清单。后台图片总数按任务帧统计，排除删除帧。

### Docker 构建缓存

详见 [镜像更新、逐层缓存和本机对照实验](./docs/Docker构建缓存排查.md)。

首次切换构建方式需要建立新缓存。之后执行原有命令即可。后端使用 uv 对仓库锁文件做离线一致性检查，只导出运行和 train 依赖。只有生产输入、目标平台、基础镜像、安装脚本等相关条件变化或缓存失效，才需要重新安装。构建工具独立固定版本，应用使用真实版本打包。只改代码、版本、Ruff 或 pytest 配置不会改变生产清单。

Docker 使用构建 Secret 读取可选的 Python 下载源 UV_INDEX，留空默认官方 PyPI。代理由 Compose 预定义构建参数传递。切换等价源不会主动刷新已命中的层，缺少兼容且哈希匹配的 wheel 时才从所选源下载。torch 与 torchvision 继续使用官方 cu130 文件。11 个内置权重按来源和 SHA256 独立缓存，原生补齐命令使用相同校验清单。前端保留 npm 安装所需字段、生命周期脚本和锁文件完整性信息，构建阶段恢复真实版本。

用以下命令检查依赖步骤是否显示 `CACHED`，并查看磁盘占用。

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

在「关于」中点击「许可与开源致谢」可查看许可条款（[中文](./license/LICENSE.cn.md) / [English](./license/LICENSE.en.md)），点击「更新日志」可分页阅读历史版本（[中文](./changelog/CHANGELOG.cn.md) / [English](./changelog/CHANGELOG.en.md)）。两个页面默认跟随站点语言，可在标题右侧单独切换中英文。

前端构建随静态站点提供 `ui/dist/license/index.txt` 和去重后的许可文件。标有 `shared terms` 的条目使用通用条款，分发前需核对上游的版权和附加声明。Python 依赖保留安装包内的许可材料，Ultralytics 的 AGPL-3.0 全文位于其 `.dist-info/licenses/LICENSE`。单独分发源码或制品时，请随附适用的许可全文、版权及 NOTICE 声明。
