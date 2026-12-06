"""AIHUB 命令行：部署与运维的唯一入口（跨平台）。

为什么要有这个文件
------------------
CVAT 把部署动作放在 ``backend_entrypoint.sh``（bash）里，靠 ``cmd_init`` /
``cmd_run`` 两个子命令 + ``manage.py`` 完成；Windows 上既跑不了 bash，
也没有 ``createsuperuser`` 的交互体验。本项目用 Python 重写同一组语义：

    CVAT                                   AIHUB
    backend_entrypoint.sh init       →     aihub init
    backend_entrypoint.sh run server →     aihub run
    manage.py createsuperuser        →     aihub createsuperuser
    （上游没有，靠 Django admin 改）   →     aihub reset-password
    （上游没有）                        →     aihub doctor

子命令语义对齐 ``cmd_init()``：等数据库就绪 → 迁移。本项目另加两步：
建运行时目录、确保首个管理员存在（后者是 CVAT 要求人手工做的部分）。

所有交互都用 ``getpass``，密码不进 shell 历史、不回显。

关于数据库连接
--------------
CLI 里**不复用** ``app.db.base`` 的全局 engine。那个 engine 是给常驻服务用的，
连接池会绑定到第一个 ``asyncio.run`` 创建的事件循环；紧接着第二次 ``asyncio.run``
换了循环，asyncpg 在 Windows 的 ProactorEventLoop 上会直接抛
``AttributeError: 'NoneType' object has no attribute 'send'``。
这里每个动作都建自己的短命 engine（NullPool），用完即 dispose。
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import os
import secrets
import socket
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

# 允许 `python app/cli.py` 与 `uv run aihub` 两种调用方式。
# 与 app/core/config.py 同源：容器里装成 wheel 后 __file__ 指向 site-packages，
# 必须靠 AIHUB_BACKEND_DIR 指回 /app。
BACKEND_DIR = Path(os.environ.get("AIHUB_BACKEND_DIR") or Path(__file__).resolve().parent.parent)
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import PROJECT_ROOT, settings  # noqa: E402
from app.core.password import validate_password  # noqa: E402

ADMIN_ENV_USER = "AIHUB_ADMIN_USERNAME"
ADMIN_ENV_PASSWORD = "AIHUB_ADMIN_PASSWORD"


# --------------------------------------------------------------------------- 输出
def info(message: str) -> None:
    print(f"  {message}", flush=True)


def step(title: str) -> None:
    print(f"\n== {title}", flush=True)


def fail(message: str, code: int = 1) -> None:
    print(f"\n[失败] {message}", file=sys.stderr, flush=True)
    raise SystemExit(code)


# --------------------------------------------------------------------------- 数据库
@asynccontextmanager
async def db_session() -> AsyncIterator:
    """短命 engine + 会话（见模块开头的说明）。"""
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import NullPool

    engine = create_async_engine(settings.database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session:
            yield session
    finally:
        await engine.dispose()


def _mask_dsn(dsn: str) -> str:
    """把 DSN 里的口令换成 ***，用于日志与报错。"""
    if "@" not in dsn:
        return dsn
    head, tail = dsn.rsplit("@", 1)
    if "//" in head and ":" in head.split("//", 1)[1]:
        user = head.split("//", 1)[1].split(":", 1)[0]
        return f"{head.split('//', 1)[0]}//{user}:***@{tail}"
    return dsn


async def wait_for_db(timeout: float, interval: float = 2.0) -> None:
    """等数据库可连接（等价 ``wait-for-it $CVAT_POSTGRES_HOST:$PORT -t 0``）。"""
    import time

    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    deadline = time.monotonic() + timeout
    attempt = 0
    while True:
        attempt += 1
        engine = create_async_engine(settings.database_url, poolclass=NullPool)
        try:
            async with engine.connect() as conn:
                await conn.execute(text("select 1"))
            info(f"数据库已就绪（第 {attempt} 次尝试）")
            return
        except Exception as exc:  # noqa: BLE001 - 连接失败原因多种，全部视为未就绪
            if time.monotonic() >= deadline:
                fail(
                    f"数据库在 {timeout:.0f} 秒内不可用：{type(exc).__name__}: {exc}\n"
                    f"  连接串（已隐去口令）：{_mask_dsn(settings.database_url)}\n"
                    "  检查：PostgreSQL 是否启动、DATABASE_URL 是否正确"
                )
            info(f"数据库未就绪（第 {attempt} 次），{interval:.0f} 秒后重试…")
            await asyncio.sleep(interval)
        finally:
            await engine.dispose()


async def password_min_length() -> int:
    from app.services import system_settings

    async with db_session() as session:
        cfg = await system_settings.load(session)
    return int(cfg.get("password_min_length") or 8)


# --------------------------------------------------------------------------- 依赖探测
def check_redis(url: str, timeout: float = 3.0) -> tuple[bool, str]:
    """Redis 可达性。用 RESP 协议的 PING 探活，不引入 redis 客户端依赖。"""
    from urllib.parse import urlparse

    parsed = urlparse(url)
    host = parsed.hostname or "localhost"
    port = parsed.port or 6379
    target = f"{host}:{port}"
    try:
        with socket.create_connection((host, port), timeout) as sock:
            sock.sendall(b"PING\r\n")
            reply = sock.recv(64)
        return reply.strip() == b"+PONG", target
    except OSError as exc:
        return False, f"{target}（{type(exc).__name__}: {exc}）"


def port_in_use(host: str, port: int) -> bool:
    probe_host = "127.0.0.1" if host in {"0.0.0.0", "::"} else host
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex((probe_host, port)) == 0


# --------------------------------------------------------------------------- 迁移与目录
def run_migrations() -> None:
    """应用 Alembic 迁移（等价 ``django-admin migrate``）。

    必须在同步上下文调用：alembic/env.py 的 run_migrations_online() 自己会
    ``asyncio.run(...)``，套在已有事件循环里会报
    "asyncio.run() cannot be called from a running event loop"。
    """
    from alembic.config import Config

    from alembic import command

    ini = BACKEND_DIR / "alembic.ini"
    if not ini.exists():
        fail(f"找不到 {ini}，无法迁移")
    cfg = Config(str(ini))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    command.upgrade(cfg, "head")
    info("迁移已应用到最新版本（alembic upgrade head）")


def ensure_directories() -> None:
    """建运行时目录（CVAT 靠镜像里预建的 /home/django/data）。"""
    for label, raw in (
        ("图片存储", settings.data_root),
        ("共享目录", settings.share_root),
        ("导出数据集", settings.datasets_root),
        ("训练产物", settings.training_root),
        ("模型权重", settings.models_root),
        ("模型封面", settings.covers_root),
        ("品牌资源", settings.branding_root),
    ):
        path = Path(raw)
        try:
            path.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            fail(f"无法创建{label}目录 {path}：{exc}")
        info(f"{label}：{path}")


# --------------------------------------------------------------------------- 管理员
def prompt_password(min_length: int) -> str:
    if not sys.stdin.isatty():
        # 非交互（管道/CI）：交给调用方决定用环境变量还是随机口令
        return ""
    while True:
        first = getpass.getpass("  密码（输入时不回显）：")
        if not first:
            print("  密码不能为空")
            continue
        second = getpass.getpass("  再输一次：")
        if first != second:
            print("  两次输入不一致，请重新输入")
            continue
        try:
            validate_password(first, min_length)
        except ValueError as exc:
            print(f"  不通过：{exc}")
            continue
        return first


def resolve_credentials(
    username: str | None, password: str | None, min_length: int
) -> tuple[str, str, bool]:
    """按 参数 > 环境变量 > 交互 > 随机 的优先级定出用户名与口令。

    返回 (用户名, 口令, 是否随机生成)。随机生成时由调用方打印一次。
    """
    name = (username or os.environ.get(ADMIN_ENV_USER) or "").strip()
    if not name:
        default = "admin"
        if sys.stdin.isatty():
            raw = input(f"  管理员用户名 [{default}]：").strip()
            name = raw or default
        else:
            name = default

    raw_pwd = password or os.environ.get(ADMIN_ENV_PASSWORD) or ""
    if raw_pwd:
        try:
            validate_password(raw_pwd, min_length)
        except ValueError as exc:
            fail(f"管理员口令不符合要求：{exc}")
        return name, raw_pwd, False

    typed = prompt_password(min_length)
    if typed:
        return name, typed, False

    # 无人值守且没给口令：生成一个，打印一次
    return name, secrets.token_urlsafe(12), True


async def create_admin_record(username: str, password: str) -> bool:
    """建号；用户名已存在时返回 False（不覆盖口令，与 CVAT 的幂等脚本一致）。"""
    from sqlalchemy import select

    from app.core.security import hash_password
    from app.models import User

    async with db_session() as session:
        exists = await session.scalar(select(User).where(User.username == username))
        if exists is not None:
            info(f"账号 {username} 已存在（role={exists.role}），跳过；口令保持不变")
            return False
        session.add(
            User(
                username=username,
                password_hash=hash_password(password),
                role="superuser",
                is_active=True,
                is_email_verified=True,
            )
        )
        await session.commit()
    info(f"已创建超级管理员 {username}")
    return True


async def reset_password(username: str, password: str | None) -> None:
    """重置指定账号的口令。用于「初始管理员口令忘了」这一场景。"""
    from sqlalchemy import select

    from app.core.security import hash_password
    from app.models import User

    min_length = await password_min_length()

    async with db_session() as session:
        user = await session.scalar(select(User).where(User.username == username))
        if user is None:
            fail(f"账号 {username} 不存在。用 `aihub doctor` 查看现有账号")

        new_password = password
        if new_password:
            try:
                validate_password(new_password, min_length)
            except ValueError as exc:
                fail(f"新口令不符合要求：{exc}")
        else:
            new_password = prompt_password(min_length)
            if not new_password:
                fail(
                    "当前不是交互终端，无法读取口令。\n"
                    "  请在交互式终端运行，或用 --stdin 从管道读取。"
                )

        user.password_hash = hash_password(new_password)
        await session.commit()
    info(f"{username} 的口令已更新")
    info("该账号已签发的登录令牌在到期前仍然有效（无状态 JWT）；如需全部失效请更换 JWT_SECRET")


# --------------------------------------------------------------------------- 子命令
async def _prepare_async(args: argparse.Namespace) -> None:
    step("1/4 检查依赖")
    info(f"配置真源：{PROJECT_ROOT / '.env'}")
    await wait_for_db(args.timeout)
    ok, detail = check_redis(settings.redis_url)
    if ok:
        info(f"Redis 已就绪：{detail}")
    else:
        # Redis 只用于进度队列，不阻断启动（对齐上游：worker 才强依赖）
        info(f"[注意] Redis 不可用：{detail}")
        info("       不阻断启动，训练/导出进度会退化为数据库轮询")


async def _admin_async(args: argparse.Namespace) -> int:
    min_length = await password_min_length()
    username, password, generated = resolve_credentials(args.username, args.password, min_length)
    created = await create_admin_record(username, password)
    if created and generated:
        print("\n  自动生成的口令（仅显示这一次，请立即保存）：")
        print(f"    用户名：{username}")
        print(f"    口令：  {password}\n")
    elif created:
        info("口令就是刚才输入的那个；忘记时用 `aihub reset-password <用户名>` 重置")
    return 0


def cmd_init(args: argparse.Namespace) -> int:
    # 第 1 段异步：等数据库 + 探 Redis
    asyncio.run(_prepare_async(args))

    # 同步：目录与迁移（alembic 内部自己起 loop，必须在异步之外调用）
    step("2/4 准备目录")
    ensure_directories()

    step("3/4 应用迁移")
    run_migrations()

    step("4/4 首个管理员")
    if args.no_admin:
        info("已指定 --no-admin，跳过建号")
        return 0
    # 第 2 段异步：读密码策略 + 建号（独立 engine，不跨 loop 复用）
    return asyncio.run(_admin_async(args))


def cmd_createsuperuser(args: argparse.Namespace) -> int:
    step("创建超级管理员")
    asyncio.run(wait_for_db(args.timeout))
    return asyncio.run(_admin_async(args))


def cmd_reset_password(args: argparse.Namespace) -> int:
    step(f"重置口令：{args.username}")
    asyncio.run(wait_for_db(args.timeout))
    password = sys.stdin.readline().strip() if args.stdin else args.password
    if args.stdin and not password:
        fail("从标准输入没读到内容")
    asyncio.run(reset_password(args.username, password))
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    import uvicorn

    host = args.host or settings.aihub_host
    port = args.port or settings.aihub_port
    reload = args.reload
    workers = args.workers or settings.aihub_workers

    if reload and workers > 1:
        info("[注意] --reload 只支持单进程，已把 workers 降为 1")
        workers = 1
    if port_in_use(host, port):
        fail(f"{host}:{port} 已被占用。换 --port，或先停掉占用进程（`aihub doctor` 可查）")

    # uvicorn 的 worker 子进程要能 import app，工作目录必须在 backend/
    os.chdir(BACKEND_DIR)

    info(f"监听 http://{host}:{port}  workers={workers}  reload={reload}")
    info(f"OpenAPI 文档 http://{host}:{port}{settings.api_prefix}/docs")
    print(flush=True)

    uvicorn.run(
        "app.main:app",
        host=host,
        port=port,
        workers=workers,
        reload=reload,
        log_level="debug" if settings.debug else "info",
    )
    return 0


def cmd_doctor(_: argparse.Namespace) -> int:
    """环境自检：一条命令回答「为什么起不来」。"""
    step("配置")
    root_env = PROJECT_ROOT / ".env"
    backend_env = BACKEND_DIR / ".env"
    info(f"仓库根 .env：{'存在' if root_env.exists() else '不存在（用默认值）'}  {root_env}")
    info(f"backend/.env：{'存在' if backend_env.exists() else '不存在'}  {backend_env}")
    info(f"数据库（已隐去口令）：{_mask_dsn(settings.database_url)}")
    info(f"Redis：{settings.redis_url}")
    info(f"监听：{settings.aihub_host}:{settings.aihub_port}  workers={settings.aihub_workers}")
    info(f"数据目录：{settings.data_root}")

    step("连通性")
    ok_db, db_detail = asyncio.run(_probe_db())
    print(f"  {'[ok]  ' if ok_db else '[失败]'} 数据库：{db_detail}")
    ok_redis, redis_detail = check_redis(settings.redis_url)
    print(f"  {'[ok]  ' if ok_redis else '[失败]'} Redis：{redis_detail}")
    if not ok_redis:
        print("         不阻断启动：训练/导出进度会退化为数据库轮询")

    step("目录可写")
    for label, raw in (("数据", settings.data_root), ("导出", settings.datasets_root)):
        path = Path(raw)
        try:
            path.mkdir(parents=True, exist_ok=True)
            probe = path / ".aihub-write-probe"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
            print(f"  [ok]   {label}：{path}")
        except OSError as exc:
            print(f"  [失败] {label}：{path}（{exc}）")

    step("端口")
    busy = port_in_use(settings.aihub_host, settings.aihub_port)
    print(f"  {'[占用]' if busy else '[空闲]'} {settings.aihub_host}:{settings.aihub_port}")
    if busy:
        print("         若是本服务在跑，属正常；否则用 --port 换一个")

    if ok_db:
        step("账号")
        rows = asyncio.run(_account_summary())
        admins = [name for name, role in rows if role == "superuser"]
        print(f"  账号总数：{len(rows)}，超级管理员：{len(admins)} 个 {admins}")
        if not admins:
            print("  [注意] 没有超级管理员，执行：aihub init")
    return 0


async def _probe_db() -> tuple[bool, str]:
    from sqlalchemy import text

    try:
        async with db_session() as session:
            version = await session.scalar(text("select version()"))
            current = await session.scalar(text("select current_database()"))
        short = str(version).split(" on ")[0] if version else "未知版本"
        return True, f"{current} @ {short}"
    except Exception as exc:  # noqa: BLE001
        return False, f"{type(exc).__name__}: {exc}"


async def _account_summary() -> list[tuple[str, str]]:
    from sqlalchemy import select

    from app.models import User

    try:
        async with db_session() as session:
            result = await session.execute(select(User.username, User.role))
            return [(row[0], row[1]) for row in result.all()]
    except Exception:  # noqa: BLE001 - 表可能尚未迁移
        return []


# --------------------------------------------------------------------------- 入口
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="aihub",
        description="AIHUB 部署与运维命令（Windows / Linux / macOS 与容器内一致）",
    )
    parser.add_argument("--version", action="version", version=settings.app_name)
    sub = parser.add_subparsers(dest="command", metavar="<命令>")

    p_init = sub.add_parser("init", help="初始化：等数据库、建目录、迁移、创建首个管理员")
    p_init.add_argument("--username", help="管理员用户名（默认取 AIHUB_ADMIN_USERNAME，否则交互询问）")
    p_init.add_argument("--password", help="管理员口令（不推荐：会进 shell 历史；建议交互输入）")
    p_init.add_argument("--no-admin", action="store_true", help="只迁移，不创建管理员")
    p_init.add_argument("--timeout", type=float, default=60.0, help="等待数据库的秒数（默认 60）")
    p_init.set_defaults(func=cmd_init)

    p_run = sub.add_parser("run", help="启动后端服务（等价 CVAT 的 run server）")
    p_run.add_argument("--host", help="监听地址（默认取 AIHUB_HOST）")
    p_run.add_argument("--port", type=int, help="监听端口（默认取 AIHUB_PORT）")
    p_run.add_argument("--workers", type=int, help="进程数（默认取 AIHUB_WORKERS）")
    p_run.add_argument("--reload", action="store_true", help="代码变更自动重载（仅开发用）")
    p_run.set_defaults(func=cmd_run)

    p_super = sub.add_parser(
        "createsuperuser", help="创建超级管理员（等价 manage.py createsuperuser）"
    )
    p_super.add_argument("--username")
    p_super.add_argument("--password")
    p_super.add_argument("--timeout", type=float, default=60.0)
    p_super.set_defaults(func=cmd_createsuperuser)

    p_reset = sub.add_parser("reset-password", help="重置指定账号口令（忘记管理员口令时用）")
    p_reset.add_argument("username", help="要重置的账号名")
    p_reset.add_argument("--password", help="新口令（不推荐；建议留空走交互输入）")
    p_reset.add_argument("--stdin", action="store_true", help="从标准输入读口令（脚本/容器用）")
    p_reset.add_argument("--timeout", type=float, default=60.0)
    p_reset.set_defaults(func=cmd_reset_password)

    p_doctor = sub.add_parser("doctor", help="环境自检：配置、连通性、目录、端口、账号")
    p_doctor.set_defaults(func=cmd_doctor)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 1
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
