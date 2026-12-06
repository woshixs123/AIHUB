"""AIHUB 后端配置（pydantic-settings）。

所有配置项均可通过环境变量或 backend/.env 覆盖。
局域网部署：图片本地保存，DATA_ROOT 指向共享盘 / NAS 挂载点。
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ---- 应用 ----
    app_name: str = "AIHUB"
    api_prefix: str = "/api"
    debug: bool = False

    # ---- 数据库（PostgreSQL）----
    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/aihub_dev"

    # ---- 本地图片存储（局域网：图片单份、内容寻址去重）----
    # 物理布局：{data_root}/images/{sha256[:2]}/{sha256}.{ext}
    data_root: str = str(Path.cwd() / "data")

    # ---- 局域网共享目录（对齐 CVAT 的 SHARE_ROOT）----
    # 建任务时可直接选服务器/共享盘上已有的图片，不必先经浏览器逐张上传。
    # 后端只读取该目录内的文件，所有路径都做 resolve + 前缀校验，防目录穿越。
    # 目录不存在时按「未启用」处理：/server/share 返回空列表。
    share_root: str = str(Path.cwd() / "share")

    # ---- 请求生命周期（对齐 CVAT 的 EXPORT_CACHE_TTL，单位秒）----
    # CVAT: cvat/apps/engine/default_settings.py default_export_cache_ttl = 60 * 60 * 24
    # 环境变量 EXPORT_CACHE_TTL 可覆盖（CVAT 对应 CVAT_EXPORT_CACHE_TTL）。
    export_cache_ttl: int = 60 * 60 * 24

    # ---- 数据集 / 训练产物 ----
    datasets_root: str = str(Path.cwd() / "data" / "datasets")  # YOLO 导出（仅 txt）
    training_root: str = str(Path.cwd() / "data" / "runs")  # 训练产物（weights/日志）
    models_root: str = str(Path.cwd() / "data" / "models")  # 导入的 ONNX / 预置权重
    covers_root: str = str(Path.cwd() / "data" / "covers")  # 模型卡片封面图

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
    branding_root: str = str(Path.cwd() / "data" / "branding")

    # ---- 认证 ----
    jwt_secret: str = "change-me-in-production"
    jwt_algorithm: str = "HS256"
    jwt_expires_minutes: int = 60 * 24 * 7  # 7 天
    # 是否允许自助注册。关闭后 /api/auth/register 返回 403，前端登录页也不再
    # 显示「注册账号」入口（cvat-ui 按 OpenAPI schema 里有没有该路由来判断）。
    allow_registration: bool = True

    # ---- 任务队列（Redis，P1 训练/导入导出用）----
    redis_url: str = "redis://localhost:6379/0"

    @property
    def images_root(self) -> Path:
        return Path(self.data_root) / "images"


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
