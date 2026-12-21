# 更新日志

本项目遵循[语义化版本](https://semver.org/lang/zh-CN/)，格式参考
[Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)。

## [0.0.20beta] - 2026-12-21

- 训练详情复用项目页的导航、标题编辑和创建信息。训练信息分两列展示，下方可切换整卡峰值、曲线和日志。日志支持深浅背景切换，并过滤终端控制符。下载、取消和删除统一放在右上角的操作菜单。
- 训练发起人和管理员可修改训练名称，其他打开的训练页面同步更新。
- 训练卡片和详情页支持指派用户。训练成功后向被指派人发送一次完成通知，需配置系统邮箱和收件人邮箱。指派不改变访问权限。
- 后台任务显示最近耗时、释放空间和调度计划。内存、显存和磁盘峰值显示峰值时刻的已用和总容量。

升级时需执行数据库迁移，已有训练默认未指派。

## [0.0.19beta] - 2026-12-20

- 同一项目最多允许一个排队中或运行中的训练，不同项目按全局 FIFO 排队。项目选择器显示训练占用状态并支持限量搜索。
- 每个项目默认永久保留最近五条已结束训练。超限时删除数据库记录和对应的 `run_<id>` 目录。清理由独立的 `TRAINING_RETENTION_ENABLED` 控制，不受 `STORAGE_CLEANUP_APPLY` 影响。取消且未启动的排队记录优先回收。
- 用户独立导入的模型保存在单独目录，不受训练历史回收影响。数据库迁移为项目名称搜索启用 `pg_trgm`，并约束每个项目的活跃训练数量。

升级前请暂停新训练提交。迁移会在任一项目已有多条 `queued` 或 `running` 记录时停止并保留队列。部署后超出保留数量的已结束训练记录与训练产物会被删除，若要先检查历史内容，可设置 `TRAINING_RETENTION_ENABLED=false` 部署后再决定启用。已清理的训练产物只能从备份恢复。

## [0.0.18beta] - 2026-12-18

- 支持多个管理员提交训练，任务按入队顺序逐个执行，开始准备时读取最新标注。升级前请先等待正在运行的训练结束。
- 修复从项目页发起训练时未完整恢复全局参数的问题，记住保留空标签图片的选择。
- 训练进度和日志支持实时推送，优化日志轮转、训练守护和存储回收。后台系统信息增加资源环形图、近两分钟趋势与峰值切换。
- 暂时隐藏模型页的导入按钮。

## [0.0.17beta] - 2026-12-18（紧急修复）

- 修复项目数据集及任务、作业标注导入时把 YOLO 分割轮廓误读为检测框的问题。导入时请选择对应的检测、分割或旋转框格式。旧版误导入的轮廓需从原始标注包重新导入。
- 验证集优先覆盖稀有类别，每类至少保留一张训练图。新建训练可选择保留空标签图片，默认勾选。已保存标注可直接用于训练，无需把作业设为已完成。

## [0.0.16beta] - 2026-12-17

- 打开作业时加载标注工作台和画布，查看指南和训练曲线时再加载对应组件。切换项目、任务、作业等列表时提前计算卡片高度，减少闪动。
- 合并前端与三个子包的类型检查，原生和 Docker 构建均可复用 TypeScript 增量缓存。迁移 Sass 模块语法，清理除法弃用警告。
- 原生启动默认显示阶段耗时和访问地址，失败时输出对应步骤的详细日志。使用 `python run.py --verbose` 查看完整日志。

## [0.0.15beta] - 2026-12-17

- 标注工作台点击保存或按 Ctrl+S 后，成功提示保留两秒。删除标注确认框每次打开时重置选项，按作业帧范围限制输入并拦截倒序范围。
- 后台请求计数、请求列表和自动标注接口按相同的有效期过滤。排队请求取消后移除，运行中的请求取消时记录结束时间。每分钟批量删除到期记录，保留运行中的请求和导出文件。

## [0.0.14beta] - 2026-12-17

- 删除训练时重试清理临时导出，保留其他训练仍在引用的数据。后台按现存训练统计训练数据集，返回浏览器标签时刷新概览，磁盘容量明确标注为数据目录所在文件系统的可用空间。

- Windows、Linux 和 WSL 原生部署统一运行 `python run.py`。启动器同步依赖，按需构建前端，执行数据库迁移，启动 FastAPI 和 Nginx，检查首页和接口后打印访问地址。按 Ctrl+C 停止。
- Python 取代 `scripts/deploy.ps1` 和 `scripts/nginx-windows.ps1`。Nginx 直接托管 `ui/dist`，配置、日志和临时文件位于 `.cache/native-nginx`，保留系统原有配置。
- 原生和 Docker 配置模板分别改名为 `.env.native.example` 和 `.env.docker.example`。已有根目录 `.env` 可继续使用，Nginx 在 PATH 中时可留空 `NGINX_HOME`。

## [0.0.13beta] - 2026-12-17

- 精简 Docker 和 Windows 配置模板，保留密钥生成、管理员初始化和改密命令。
- Windows 原生部署从根 .env 读取 nginx 对外端口与后端地址，开发代理和命令行显示同步更新。生成 nginx 配置失败时恢复原文件。

## [0.0.12beta] - 2026-12-17

- 标注工作台更新魔法棒图标，支持键盘打开 AI 辅助。按可用模型展示交互分割、自动标注和跟踪页签，模型列表更新后按 ID 保留有效选择。
- SAM 掩码预览增加随缩放调整的轮廓线。矩形绘制改用两点、四点分段按钮。
- 按图层排序时，侧栏显示各层对象数量，支持折叠和展开列表、显示和隐藏该层筛选出的对象，修复第 0 层标题缺失。

对照 CVAT v2.86.0（`ee5330a`）同步以下修复。

- 列表筛选校验字段、数值范围和日期。`in` 用 `[字段, 数组]` 判断集合成员，用 `[搜索词, 字段]` 判断文本包含。参数顺序错误时返回 422。
- 项目导入 YOLO 压缩包时解码图片，跳过损坏的文件，并在请求记录里显示数量和首个出错路径。全部图片损坏时回滚新任务和标签。
- 单帧与批量自动标注保留检测器返回的遮挡标记。未提供时默认无遮挡。
- 标注撤销或重做失败后保留该步历史，允许重试。

## [0.0.11beta] - 2026-12-17

- 创建任务的上传入口仅显示图片与 ZIP。批量创建时每个文件单独生成一个任务。
- 适配 CVAT 的 TUS 分块上传，修复超过 2 MiB 的文件无法上传和大小文件混传时预定义顺序错乱的问题。完成请求支持重试。
- 本地与共享目录的 ZIP 统一扫描多层目录，保留相对路径，支持可选 JSONL 排序清单。导入结果显示图片、跳过文件、内嵌压缩包和作业数。
- 检查压缩包路径、文件数量、解压大小、图片可读性和存储余量。YOLO 标注无法唯一匹配同名图片时提示错误。
- 无数据库迁移。支持范围、限制与回滚步骤见[验证报告](0.0.11beta-validation.md)。

## [0.0.10beta] - 2026-12-16

- 创建项目与独立任务时校验并提交尚未确认的标签，支持连续添加、返回与模型批量导入，阻止不支持的骨架结构。
- 上传结束时应用排序、起止帧、步长、图像质量、分段、重叠及分块配置，补齐中文说明与问题跟踪器。
- 支持按范围读取原图与压缩分块，缓存默认上限 2 GiB，剩余空间低于 10 GiB 时跳过写入。
- 列表请求去重，详情与标注首屏并行加载，统一卡片点击和批量选择。
- 升级需执行 Alembic 迁移 ab10d6749001。旧任务继续使用原有作业布局与 36 帧分块。

## [0.0.9beta] - 2026-12-16

### 修复

- Docker 构建时将项目版本与第三方依赖分开。仅升版时复用后端训练依赖、内置模型和前端 npm 依赖层，安装与打包保留真实版本。
- uv 和 npm 使用独立的 BuildKit 缓存，避免把 uv 下载缓存随虚拟环境一起打入镜像。更新磁盘占用与缓存回收说明。

## [0.0.8beta] - 2026-12-16

### 新增

- 新增 Windows 原生运行方式（不依赖 Docker）：本机 PostgreSQL + 解压版 nginx +
  `uv run aihub run`，配置模板为 `.env.windows.example`。
- `scripts/nginx-windows.ps1` 支持从仓库根 `.env` 读取 `NGINX_HOME`（`-NginxHome` 优先，
  不再读取系统环境变量），处理 BOM / CRLF / 引号并校验替换锚点。
- 文档更新：README 新增「Windows 原生运行」一节，部署形态改为 Docker 与 Windows
  原生并列；`.env.windows.example` 说明与 Docker 配置的差异；同步架构设计文档。

## [0.0.7beta] - 2026-12-16

### 修复 / 变更

- 修复项目 / 任务标签无法保存：项目创建、项目更新、独立任务创建与更新支持
  携带 `labels` 在**同一事务**内增删改标签（对齐 CVAT `LabelSerializer`），
  标签校验失败整体回滚，不再出现接口 200 但标签没落库。支持按 `id` 更新、
  `deleted=true` 删除，以及同一请求里「删旧名并新增同名」。
- 新增 `PATCH /api/labels/{id}`：可修改标签名称、颜色、类型、属性（属性支持
  按 `id` 更新、`deleted=true` 删除与新增）；属性字段不可变项、候选值限制、
  默认值与重名校验对齐 CVAT，非法输入返回 400。
- 属性 `values` 兼容前端 `string[]` 与字符串，统一按**换行**分隔落库并输出
  （修正原 `AttributeOut` 按逗号拆分、与 CVAT / 备份导入不一致的问题）；
  备份导入里的数组或字符串也统一转换。缺失颜色时按标签名自动生成默认色。
- 标签变化后同步刷新父项目 / 任务及子任务、作业的 `updated_at`
  （对齐 CVAT `update_child_objects_on_labels_update`）。
- 行为变化：`POST /api/labels` 与 `DELETE /api/labels/{id}` 补上项目 / 任务
  可见性校验，不可见或无权限返回 **404**（与 `get_visible_project` /
  `get_visible_task` 口径一致）。项目内任务的 `labels` 字段按 CVAT 口径处理：
  创建时与 `project_id` 同时提供返回 400，更新时忽略并记 warning。
- 删除标签时其属性及已有标注（`labeled_shapes` / `labeled_tags`）按现有外键
  `ON DELETE CASCADE` 一并删除。

## [0.0.6beta] - 2026-12-16

### 变更

- 预览图缩略图改为**按对象编号**各存一份（`previews/project/{id}.jpg`、
  `previews/task/{id}.jpg`、`previews/job/{id}.jpg`），不再按图片内容哈希跨对象共享；
  首次请求时用当前首帧生成 256×256 JPEG（q82）并原子落盘，之后不再刷新，
  图片替换/首帧变化不影响已保存缩略图；旧哈希缩略图（`previews/{xx}/{key}_256.jpg`）
  不再读取也不再生成，需手动清理。
- 预览响应 `Cache-Control` 改为 `private, no-cache`，保留 `ETag` / `Last-Modified`，
  并补齐 `If-None-Match` / `If-Modified-Since` 条件请求返回 304（对齐 CVAT 语义）：
  URL 固定无版本号时，浏览器每次使用前向服务端校验，首帧变化可立刻拿到新图。
- 作业预览首帧查询补上 `frame <= stop_frame` 上界；项目/任务/作业删除成功后
  尽力删除各自的缩略图文件（在线程池执行，失败只记 warning，不影响删除接口）；
  对象编号复用产生的过期缩略图按文件 mtime 与对象 `created_at` 比较后重新生成。
- 空项目/空任务/无图任务预览仍返回 404（`preview.empty`）且不产生文件，权限校验
  保持在响应与 304 判定之前。

## [0.0.5beta] - 2026-12-16

### 变更

- 训练并发改为**全局同时只允许一个**（不再按项目各限一个）：单机单卡下所有训练
  子进程都固定使用 GPU 0，跨项目并发会争显存。`POST /api/trainings` 检查所有
  `queued/running` 训练，错误文案同步改为全局口径；新增迁移 `a3d9f1c7e502` 的
  部分唯一索引 `uq_training_runs_single_active`（`status IN ('queued','running')`
  的行最多一条）兜底并发创建竞态，冲突时同样转成「已有进行中的训练」错误。
- 预览图增加 256×256 JPEG 缩略图与磁盘缓存（对齐 CVAT `prepare_preview_image`
  + `MediaCache`）：首帧原图缩放后缓存到 `{data_root}/previews/{sha[:2]}/{sha}_256.jpg`
  并原子落盘，后续请求直接命中；响应带 `Cache-Control: private, max-age=86400`。
  坏图生成失败时退回原图，不影响列表预览。
- 训练列表 `GET /api/trainings` 接入统一 `list_query` 契约：支持
  `page` / `page_size`（默认 10、上限 500）、`search`、JSONLogic `filter`、`sort`
  （默认 `-id`），`count` 为过滤后总数；训练页改为按当前页向服务端查询，搜索 /
  筛选 / 排序 / 分页只在当前页与总数上交互，不再全量拉取后在内存里切片。

## [0.0.4beta] - 2026-12-16

### 修复

- `server` 容器设置 `ipc: host`（对齐 Ultralytics 官方 Docker 文档）：PyTorch
  DataLoader 多进程通过共享内存传递 batch 张量，Docker 默认 `/dev/shm` 仅 64MB，
  `workers=4`、`imgsz=1024` 训练在 epoch 开始时失败并报
  `RuntimeError: unable to allocate shared memory(shm) ... No space left on device (28)`。
  共享宿主机 IPC 命名空间后直接使用宿主机 `/dev/shm`，不再受容器 64MB 限制；
  无需重建镜像，重建 `server` 容器即生效。

## [0.0.3beta] - 2026-12-16

### 变更

- 多任务项目导出修复：图片与标签统一落在 `images|labels/{train,val}` 下，
  跨任务用 `task{id}_` 文件名前缀区分，不再写进 `images/task{id}/...` 子目录，
  修复 ultralytics 按 `data.yaml` 找不到 `images/val` 导致训练立即失败的问题。
- 打开站点默认跳转到项目页（`/projects`）；项目卡片与项目详情页的三点菜单在
  「备份项目」下方新增「项目训练」，跳转新建训练页并自动选中当前项目。
- 运行时容器设置 `TORCH_DISABLE_NATIVE_JIT=1`，关闭 PyTorch 2.14 的原生 Triton
  JIT 算子（如 `bmm_outer_product`），回退到常规 ATen/CUDA 实现，避免 slim
  运行镜像因缺少 C 编译器在训练反向传播时报错。
- 补齐 `PATCH /api/jobs/{id}/data/meta` 与 `PATCH /api/tasks/{id}/data/meta`，
  并将删除帧保存到 `tasks.deleted_frames`（新迁移 `f7c2b9e4a813`）。修复保存标注时
  前端先提交删除帧 meta 却收到 405，进而把整次保存误报为「无法保存标注 Method
  Not Allowed」的问题；导出/推理取样时跳过删除帧（对齐 CVAT）。
- README 补充 Docker 构建缓存建议（`builder.gc.defaultKeepStorage` 调至 100GB）。

## [0.0.2beta] - 2026-12-15

### 变更

- 项目 / 任务 / 作业列表接口补齐 CVAT 查询契约（`server/app/api/list_query.py`）：
  支持 `page` / `page_size`（默认 10、上限 500）、`search`、JSONLogic `filter`、
  `sort`（`-` 前缀降序、默认 `-id`）。修复列表全量返回导致的切换卡顿、
  「N 条/页」不生效，以及项目详情页任务分页误用全局任务总数（显示 55 页）的问题。
- 磁盘回收补齐三条线（`services/reclaim.py`，定时任务与 `aihub prune` 共用）：
  训练进入终态后删除该次训练的导出目录并删掉 `datasets` 行（`manifest.json` 留一份到
  `runs/run_<id>/`，权重、日志、曲线不动）；孤儿导出目录与孤儿 `run_<id>/` 按 TTL
  兜底清理；`data/images` 下无 `assets` 引用的图片按宽限期回收。顺序固定为
  「导出目录 → 孤儿 run → 图片」，因为导出目录里的 `images/` 是图片的硬链接，
  不先删它，图片占的空间释放不出来。新增 `aihub prune`（默认 dry-run，`--apply` 才删）。
- `DELETE /trainings/{id}` 改为同时删除 `runs/run_<id>/`；训练仍在跑时返回 409。
- 硬链接跨盘退化不再静默：`_link_or_copy` 首次回退打一条带 src/dst/errno 的 warning，
  导出结束再打一条「N 张图复制、约 X MB」的汇总；`aihub doctor` 新增「磁盘布局」，
  比较数据目录与导出目录的 `st_dev`，不同则提示空间会随训练次数线性增长。
- `storage.save_image` 去重命中时刷新文件 mtime，避免「老文件被重新引用」时被图片
  GC 抢在 `assets` 行落库之前删掉。
- 根 `.env` 收敛为六段（访问地址 / 数据库 / 认证 / 数据目录 / 构建期源与代理 /
  管理员命令备注），必改项只剩 `JWT_SECRET`。新增 `AIHUB_PUBLIC_IP` 与
  `AIHUB_PUBLIC_PORT`：`aihub doctor` 与启动日志打印可直接点开的访问地址，
  不用再自己猜本机 IP；数据目录改为显式两行 `AIHUB_DATA_DIR` / `AIHUB_SHARE_DIR`。
  构建期 PyPI 源改由 `UV_INDEX` 控制（默认官方源，清华 / 阿里源在模板里注释备选，
  放开对应行即可切换），
  torch 仍由 `pyproject.toml` 的 `pytorch-cu130` 显式索引钉死。
- 系统内置模型（SAM2 `sam2.1_t.pt` + YOLO11 十个权重与出厂封面）改为**镜像构建期**
  写入 `/app/builtin_models`，与用户数据卷分离：`docker compose down -v`、换数据
  目录、清空宿主 `server/data/` 不再丢系统模型，开发机上系统权重与自测模型也不再
  混在同一目录。运行期不再下载内置权重，只做只读体检；本机裸跑用
  `aihub fetch-builtin` 补齐。新增清单 `server/builtin_models/manifest.txt` 为唯一
  真源，镜像与本机共用同一个下载器。

## [0.0.1] - 2026-12-13

首个可用版本。标注工作台、数据模型与前端组件移植自
[CVAT](https://www.cvat.ai)（MIT License，见 `license/LICENSE.md`），
在其之上做了面向 YOLO 的深度二次开发。

### 新增

- **标注工作台**：从 CVAT 移植的标注界面，支持矩形、多边形、折线、点、椭圆、
  旋转框与 mask；快捷键、撤销重做、属性面板、问题跟踪器（issue）齐备。
- **AI 工具（魔法棒）**：`Prompting` 页签接 SAM 2.0 交互式分割，
  `Auto-labeling` 页签接任意检测器模型做单帧推理。
- **自动标注**：任务页可对整个任务批量跑检测器，落库形状随模型任务类型变化。
- **数据集导出**：YOLO 1.0 三种格式（Detection / Segmentation / Oriented Bounding
  Boxes），按标签自动生成 `data.yaml`、`classes.txt`、`labels/` 与 `manifest`。
- **模型训练**：YOLO11 全家族基座（detect / segment / pose / obb / classify 共 98 项，
  内置 detect + segment 十个常用权重），支持多标签迭代分层划分验证集、
  训练曲线、日志、下载 `.pt`、导出 `.onnx`。
- **模型管理**：导入 `.pt` / `.onnx` 权重自动识别任务类型与类别名；内置模型与
  用户模型分开展示，支持封面替换。
- **管理后台**（`/admin`，独立入口）：站点名称与 logo / favicon、邮件服务、
  注册开关、用户与角色、审计日志、系统概览。
- **界面中英双语**：全站 i18n，含资源页与标注页筛选器的查询构建器文案。

### 变更

- 部署统一为 Docker Compose 三容器（`db` + `server` + `ui`），GPU 与训练依赖
  固化在主 compose，删除独立的 GPU 覆盖文件与 `INSTALL_TRAIN` 开关；
  不提供 CPU 兜底，训练与推理都要求 NVIDIA 显卡。
- 管理员账号改用命令行创建与改密：`aihub createsuperuser` / `aihub changepassword`，
  `.env` 不再保存管理员口令。
- 训练完成不再自动把权重注册到模型页，避免模型列表被训练产物灌满。
- 登录页副标题与「关于」介绍改为固定文案随界面语言切换，后台不再提供
  「副标题」「站点描述」两个编辑项；`/api/server/about` 的两个字段改为按
  `X-Locale` 返回对应译文。
- 顶栏隐藏仓库与指南图标，「关于」弹窗只保留 CVAT 官网链接。

### 修复

- 训练页首次打开 504：`import torch` 在事件循环线程里冷启动 20~90 秒，
  改为线程池执行并放宽 nginx 超时。
- 标注页 AI 工具选检测器时报「这个模型不是交互式分割模型」：单帧端点改为按
  `kind` 分派 detector / interactor。
- 分割权重被当作检测器：推理不再写死 `task="detect"`，改为按权重自身任务出形状，
  批量自动标注也不再一律写矩形。
- OBB 导出只认 `rectangle`，导致多边形标注导出 0 框；改为多边形最小面积旋转框。
- 权限对齐上游 rego：问题跟踪器的可见与删除、指派对象的读写规则。
