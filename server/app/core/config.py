"""AIHUB 后端配置（pydantic-settings）。

配置真源是**仓库根目录的 .env**；``server/.env`` 保留兼容（根目录文件优先）。
所有配置项也都可直接用环境变量覆盖，容器部署即走环境变量。

路径一律基于 ``__file__`` 推导，不用 ``Path.cwd()``：这样从 server/、仓库根、
Docker 容器（WORKDIR=/app）任何一处启动，数据都落在同一个物理位置。
（CVAT 同理：settings/base.py 的 BASE_DIR 由 __file__ 推导，不受启动目录影响。）
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# server/ 与仓库根，供路径默认值与 CLI 复用。
#
# 为什么允许环境变量覆盖：容器里用 `uv pip install --no-deps .` 把 app 装成 wheel 进
# site-packages，此时 __file__ 指向 /app/.venv/lib/python3.12/site-packages/app/…，
# 往上推得到的是虚拟环境目录，而不是 /app。所以镜像里显式设 AIHUB_BACKEND_DIR=/app。
# 本地开发是 editable 安装，__file__ 就在源码里，推导结果天然正确。
BACKEND_DIR = Path(
    os.environ.get("AIHUB_BACKEND_DIR") or Path(__file__).resolve().parent.parent.parent
)
PROJECT_ROOT = BACKEND_DIR.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        # 元组按顺序读取、后者覆盖前者：根 .env 是真源，server/.env 作兼容兜底。
        env_file=(BACKEND_DIR / ".env", PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8-sig",
        extra="ignore",
    )

    # ---- 应用 ----
    app_name: str = "AIHUB"
    api_prefix: str = "/api"
    debug: bool = False

    # ---- 监听地址（对应 CVAT 的 uvicorn 启动参数；上游写死在 supervisord）----
    # 默认 0.0.0.0：本项目的部署形态是「nginx 在前、后端在后」，
    # 原生 Windows/Linux 上 nginx 从另一处（容器或本机另一个进程）访问 8091，
    # 绑回环会连不上，所以默认放开所有网卡。8091 不对公网开放靠防火墙与 nginx 层控制。
    # 想收回回环：把 .env 的 AIHUB_HOST 改回 127.0.0.1（容器里也一样，Dockerfile 已设 0.0.0.0）。
    aihub_host: str = "0.0.0.0"
    aihub_port: int = Field(8091, ge=1, le=65535)
    aihub_workers: int = 1
    yolo_max_models: int = Field(2, ge=1, le=2)
    yolo_idle_seconds: int = Field(1200, ge=1)
    yolo_queue_size: int = Field(8, ge=1)
    yolo_queue_timeout: float = Field(5, gt=0)
    yolo_results_mib: int = Field(512, ge=1)
    sam_max_cached_frames: int = Field(30, ge=0)
    sam_cache_max_mib: int = Field(500, ge=0)
    sam_cache_ttl_seconds: int = Field(1200, ge=1)
    training_retention_enabled: bool = True
    training_retention_count: int = Field(5, ge=1)
    storage_cleanup_apply: bool = False
    business_timezone: str = "Asia/Shanghai"

    # ---- 对外访问地址（只影响打印，不影响监听）----
    # 用户真正打开浏览器用的端口不是 aihub_port：容器里后端监听 8091，由 ui(nginx)
    # 反代并在宿主发布 AIHUB_PUBLIC_PORT。所以把「给用户看的地址」单独拿出来，
    # 由 `aihub doctor` 与启动日志打印成一句可点开的 URL。
    #   aihub_public_ip    本机局域网 IP（如 192.168.9.138）；留空则自动探测出口网卡
    #   aihub_public_port  宿主对外端口；0 表示未配置，容器里按 8080 兜底
    aihub_public_ip: str = ""
    aihub_public_port: int = Field(0, ge=0, le=65535)

    # ---- 数据库（PostgreSQL）----
    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/aihub_dev"

    # ---- 本地图片存储（局域网：图片单份、内容寻址去重）----
    # 物理布局：{data_root}/images/{sha256[:2]}/{sha256}.{ext}
    upload_max_bytes: int = 21474836480
    upload_image_bytes: int = 536870912
    upload_zip_bytes: int = 53687091200
    upload_zip_members: int = 200000
    upload_min_free_bytes: int = 10737418240
    upload_ttl_hours: int = 24
    chunk_cache_bytes: int = 2 * 1024**3
    chunk_cache_min_free_bytes: int = 10 * 1024**3
    # Compose 在宿主机展开这两个路径，原生部署在这里按相同基准展开。
    aihub_data_dir: str | None = None
    aihub_share_dir: str | None = None
    data_root: str = str(BACKEND_DIR / "data")

    # ---- 局域网共享目录（对齐 CVAT 的 SHARE_ROOT）----
    # 建任务时可直接选服务器/共享盘上已有的图片，不必先经浏览器逐张上传。
    # 后端只读取该目录内的文件，所有路径都做 resolve + 前缀校验，防目录穿越。
    # 目录不存在时按「未启用」处理：/server/share 返回空列表。
    share_root: str = str(BACKEND_DIR / "share")

    # ---- 请求生命周期（对齐 CVAT 的 EXPORT_CACHE_TTL，单位秒）----
    # CVAT: cvat/apps/engine/default_settings.py default_export_cache_ttl = 60 * 60 * 24
    # 环境变量 EXPORT_CACHE_TTL 可覆盖（CVAT 对应 CVAT_EXPORT_CACHE_TTL）。
    export_cache_ttl: int = 60 * 60 * 24

    # ---- 数据集 / 训练产物 ----
    datasets_root: str = str(BACKEND_DIR / "data" / "datasets")  # YOLO 导出（仅 txt）
    training_root: str = str(BACKEND_DIR / "data" / "runs")  # 训练产物（weights/日志）
    # 用户数据：导入的权重（ONNX / pt）与按需下载的非内置基座权重都落这里，
    # 它会随 compose 的数据卷映射到宿主机（AIHUB_DATA_DIR）。
    models_root: str = str(BACKEND_DIR / "data" / "models")
    covers_root: str = str(BACKEND_DIR / "data" / "covers")  # 模型卡片封面图（可被管理员替换）

    # ---- 磁盘回收（services/reclaim.py；定时任务与 aihub prune 共用）----
    # storage_orphan_ttl_hours：孤儿导出目录 / 孤儿 run 目录「多久没被碰过才删」。
    #   留 24h 是给「训练刚结束、子进程还在收尾」「有人手工进去看文件」留缓冲。
    # storage_gc_grace_seconds：图片文件 mtime 距今不足这么多秒就不动。
    #   覆盖的是「文件已落盘、assets 行还没提交」那段窗口——宁可少删，不能删错。
    # 两者都可以用同名大写环境变量覆盖（STORAGE_ORPHAN_TTL_HOURS / STORAGE_GC_GRACE_SECONDS）。
    storage_orphan_ttl_hours: int = 24
    storage_gc_grace_seconds: int = 3600

    # 系统自带权重（SAM2 + YOLO11 十个）：**烘在镜像里**，不随用户数据卷走。
    # 对齐上游 CVAT：内置模型在 serverless 镜像构建期就把权重下到 /opt/nuclio 下
    # （cvat-src/serverless/pytorch/facebookresearch/sam/nuclio/function.yaml:51-56），
    # 运行时只读，与用户上传的权重物理隔离——否则 `down -v` / 换机器 / 清宿主目录
    # 会把系统模型一起弄丢，开发机上也没法区分「系统权重」和「我在测的模型」。
    # 镜像里由 Dockerfile.server 在依赖层之后执行 builtin_fetch 写好；
    # 本机开发执行 `aihub fetch-builtin` 补到 server/builtin_models（同样 gitignore）。
    builtin_models_root: str = str(BACKEND_DIR / "builtin_models")

    # ---- 标注指南资源（对齐 CVAT 的 ASSETS_ROOT 与 ASSET_* 系列配置）----
    # CVAT: settings/base.py ASSETS_ROOT = DATA_ROOT / "assets"；
    # ASSET_MAX_SIZE_MB = 10，ASSET_SUPPORTED_TYPES 含 pdf，ASSET_MAX_COUNT_PER_GUIDE = 150。
    # 本项目不支持 pdf 预览，只收图片；单个指南的图片数上限沿用上游 150。
    guides_root: str = str(BACKEND_DIR / "data" / "guides")
    asset_max_size_mb: int = 10
    # 逗号分隔，便于环境变量覆盖；解析见 asset_allowed_mimes 属性
    asset_allowed_types: str = "image/png,image/jpeg,image/gif,image/webp"
    asset_max_count_per_guide: int = 150

    # ---- 静态资源（对齐 CVAT 的 STATIC_ROOT = BASE_DIR / "static"）----
    # 放 logo（LOGO_FILENAME）与站点图标（favicon）。由 main.py 挂到 /static，
    # /server/about 返回绝对 URL 供前端 <img src> 直接引用
    # （对应 CVAT: request.build_absolute_uri(storages["staticfiles"].url(LOGO_FILENAME))）。
    static_root: str = str(Path(__file__).resolve().parent.parent / "static")
    logo_filename: str = "logo.svg"  # CVAT: cvat/settings/base.py LOGO_FILENAME = "logo.svg"
    # 站点图标（浏览器标签页）：CVAT 里是构建产物 cvat-ui/dist/favicon.ico，没有配置项；
    # 这里落成静态文件，交给 /api/server/favicon 解析，便于管理后台替换。
    favicon_filename: str = "favicon.svg"

    # ---- 品牌覆盖（AIHUB 新增：管理后台替换 logo / favicon）----
    # 上传文件写到这里（不进版本库），解析顺序「覆盖 → static 默认值」。
    # 对应 CVAT 里 LOGO_FILENAME 指向的那个静态文件，只是换成了可运行时替换。
    branding_root: str = str(BACKEND_DIR / "data" / "branding")

    # ---- 认证 ----
    jwt_secret: str = "change-me-in-production"
    jwt_algorithm: str = "HS256"
    jwt_expires_minutes: int = 60 * 24 * 7  # 7 天
    # 是否允许自助注册。关闭后 /api/auth/register 返回 403，前端登录页也不再
    # 显示「注册账号」入口（cvat-ui 按 OpenAPI schema 里有没有该路由来判断）。
    allow_registration: bool = False
    # 登录下发的 aihub_token cookie 是否带 Secure。
    # 内网多为 http 直接访问（IP:8080），带 Secure 浏览器会拒收 cookie，
    # 所以默认 False；将来前置 https 再置 AIHUB_COOKIE_SECURE=true。
    # 下发（set_cookie）与清除（delete_cookie）必须读同一个值，否则两边属性不一致。
    cookie_secure: bool = False

    # ---- 个人访问令牌（PAT，对齐 CVAT cvat/apps/access_tokens/）----
    # 上游默认值：MAX_ACCESS_TOKENS_PER_USER=50、
    # ACCESS_TOKEN_LAST_USE_UPDATE_MIN_INTERVAL=2 小时。本项目按产品决策收紧：
    # 每人 20 条、last_used 最快 1 分钟写一次（局域网人少，1 分钟够省写入）。
    access_token_max_per_user: int = 20
    access_token_last_use_interval_seconds: int = 60

    @model_validator(mode="before")
    @classmethod
    def _native_directories(cls, values):
        # 保留旧 DATA_ROOT / SHARE_ROOT 的 server 相对语义和既有子目录布局。
        # 新目录配置将整个数据树放到同一个根下，显式指定的子目录仍然优先。
        if isinstance(values, dict):
            values = values.copy()
            if directory := values.get("aihub_data_dir"):
                root = (PROJECT_ROOT / Path(directory).expanduser()).resolve()
                values["data_root"] = str(root)
                for name, subdir in (
                    ("datasets_root", "datasets"), ("training_root", "runs"),
                    ("models_root", "models"), ("covers_root", "covers"),
                    ("guides_root", "guides"), ("branding_root", "branding"),
                ):
                    values.setdefault(name, str(root / subdir))
            if directory := values.get("aihub_share_dir"):
                values["share_root"] = str((PROJECT_ROOT / Path(directory).expanduser()).resolve())
        return values

    @field_validator(
        "data_root",
        "share_root",
        "datasets_root",
        "training_root",
        "models_root",
        "covers_root",
        "builtin_models_root",
        "branding_root",
        "guides_root",
    )
    @classmethod
    def _resolve_relative_path(cls, value: str) -> str:
        """相对路径按 server/ 解析，而不是按进程 cwd。

        旧版原生模板里写的是 ``DATA_ROOT=./data``。若直接交给 Path，从仓库根
        或容器里启动就会指向不同目录，图片会被写到两个地方。这里统一钉到 server/，
        与改动前的默认值（server/data）保持一致。
        """
        path = Path(value).expanduser()
        return str(path if path.is_absolute() else (BACKEND_DIR / path).resolve())

    @property
    def images_root(self) -> Path:
        return Path(self.data_root) / "images"

    @property
    def builtin_covers_root(self) -> Path:
        """内置模型封面目录（镜像层）。

        不单开配置项：它是 `builtin_models_root` 的子目录，跟权重一起由镜像提供，
        分开配只会多一个能被改坏的开关。
        """
        return Path(self.builtin_models_root) / "covers"

    @property
    def asset_allowed_mimes(self) -> set[str]:
        """允许的图片 MIME 集合（配置为逗号分隔字符串，便于 .env 覆盖）。"""
        return {item.strip() for item in self.asset_allowed_types.split(",") if item.strip()}

    @property
    def assets_root(self) -> Path:
        """指南图片的物理根目录（对齐 CVAT ASSETS_ROOT）。"""
        return Path(self.guides_root)


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
