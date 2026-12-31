"""AIHUB 命令行：部署与运维的唯一入口（跨平台）。

为什么要有这个文件
------------------
CVAT 把部署动作放在 ``backend_entrypoint.sh``（bash）里，靠 ``cmd_init`` /
``cmd_run`` 两个子命令 + ``manage.py`` 完成；Windows 上既跑不了 bash，
也没有 ``createsuperuser`` / ``changepassword`` 的交互体验。本项目用 Python
重写同一组语义：

    CVAT                                   AIHUB
    backend_entrypoint.sh init       →     aihub init（只迁移，不建号）
    backend_entrypoint.sh run server →     aihub run
    manage.py createsuperuser        →     aihub createsuperuser（用户名 / 邮箱 / 口令）
    manage.py changepassword <user>  →     aihub changepassword（reset-password 是别名）
    （上游没有，靠 Django admin 改）   →     aihub doctor

子命令语义严格对齐 ``cmd_init()``：等数据库就绪 → 迁移。本项目另加「建运行时目录」
一步；**管理员不在这里建**——CVAT 的 init 同样不建，首个管理员由人执行
``createsuperuser``（site/content/en/docs/administration/community/basics/
admin-account.md:30-45）。这样「谁、用什么名字、绑什么邮箱」由人当场决定，
不需要在 .env 里维护一套会被改乱的账号配置。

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
import re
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
from app.core.i18n import LocalizedError  # noqa: E402
from app.core.password import validate_password  # noqa: E402

# 对应 Django `createsuperuser --noinput` 读的那组环境变量（上游是 DJANGO_SUPERUSER_*）。
# 只给 CI / 无人值守脚本用；常规部署（docker compose exec -it）走交互。
SUPERUSER_ENV_USER = "AIHUB_SUPERUSER_USERNAME"
SUPERUSER_ENV_EMAIL = "AIHUB_SUPERUSER_EMAIL"
SUPERUSER_ENV_PASSWORD = "AIHUB_SUPERUSER_PASSWORD"

# 用户名/邮箱长度上限，与 models/user.py 的列定义一致。
USERNAME_MAX_LENGTH = 64
EMAIL_MAX_LENGTH = 255
# Django 的 createsuperuser 允许空邮箱；本项目 users.email 是 unique，所以空值必须
# 落成 NULL（否则第二个空邮箱会撞唯一约束）。校验比 Django 的 EmailValidator 简，
# 只拦「明显不是邮箱」的输入——管理员账号的邮箱不参与投递，过严没必要。
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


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
def port_in_use(host: str, port: int) -> bool:
    probe_host = "127.0.0.1" if host in {"0.0.0.0", "::"} else host
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex((probe_host, port)) == 0


def in_container() -> bool:
    """Docker 会给容器写入 /.dockerenv；本机裸跑没有这个文件。

    用来区分「用户该访问哪个端口」：容器里后端监听 8091 但不对外，用户访问的是
    ui(nginx) 在宿主发布的 AIHUB_PUBLIC_PORT；裸跑时直接就是后端自己的端口。
    """
    return Path("/.dockerenv").exists()


def lan_ip() -> str:
    """探测本机在局域网里的 IPv4（只用于打印地址，不参与绑定或鉴权）。

    先解析本机主机名——Windows / 桌面 Linux 上它就指向主网卡地址；解析不到再让
    内核按默认路由选出口地址（不真的发包）。后一种在有 WSL / Docker 虚拟网卡的
    机器上可能选中虚拟网段，所以放在兜底位置。
    """
    try:
        ip = socket.gethostbyname(socket.gethostname())
        if not ip.startswith("127."):
            return ip
    except OSError:
        pass
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 53))
            return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def access_url(port: int | None = None) -> str | None:
    """用户实际该打开的地址；无法给出可信地址时返回 None。

    Nginx 把 Host 为 localhost / 127.0.0.1 的请求直接回 404（邮件链接按请求 Host
    拼接，允许回环会生成只有本机能打开的链接），所以打印局域网 IP，不回环地址。

    容器里未配 AIHUB_PUBLIC_IP 时不做探测：容器看到的只有 compose 网段（172.x），
    对用户没有意义，宁可提示去填，也不要打印一个连不上的地址。
    """
    ip = (settings.aihub_public_ip or "").strip()
    if not ip:
        if in_container():
            return None
        ip = lan_ip()
    if settings.aihub_public_port or in_container():
        return f"http://{ip}:{settings.aihub_public_port or 8080}"
    return f"http://{ip}:{port or settings.aihub_port}"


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

    # 内置权重目录由镜像提供，这里**不创建**：空目录会把「镜像没烘好」掩盖成
    # 「模型下载失败」，而这正是这次改造要暴露的问题。
    builtin = Path(settings.builtin_models_root)
    if builtin.is_dir():
        info(f"内置模型：{builtin}")
    else:
        info(f"内置模型目录不存在：{builtin}（本机执行 aihub fetch-builtin 补齐）")


# --------------------------------------------------------------------------- 管理员
# 这一组函数照 Django 的 createsuperuser / changepassword 实现：
#   https://docs.djangoproject.com/en/5.0/ref/django-admin/#createsuperuser
# 差异只有两处，都因为本项目的模型更严：用户名/邮箱都查唯一（Django 的 email 不唯一），
# 空邮箱落 NULL（Django 存空串）。
def _read_line(prompt: str, *, secret: bool = False) -> str:
    """读一行输入。

    抽成独立函数是为了测试能替换掉真实的 stdin / getpass：用例把返回值排成队列，
    就能复现「输错了重问」这条路径，不必伪造 TTY。
    """
    return getpass.getpass(prompt) if secret else input(prompt)


def prompt_password(min_length: int) -> str:
    """两次输入 + 强度校验（Django createsuperuser / changepassword 同款）。"""
    while True:
        first = _read_line("  Password: ", secret=True)
        if not first:
            print("  口令不能为空")
            continue
        second = _read_line("  Password (again): ", secret=True)
        if first != second:
            print("  两次输入不一致，请重新输入")
            continue
        try:
            validate_password(first, min_length)
        except LocalizedError as exc:
            # validate_password 抛的是 LocalizedError（继承 Exception，不是 ValueError）——
            # 旧代码写 except ValueError，口令不达标时会直接甩 traceback。
            print(f"  不通过：{exc}")
            continue
        return first


def _check_password(value: str, min_length: int) -> None:
    try:
        validate_password(value, min_length)
    except LocalizedError as exc:
        fail(f"口令不符合要求：{exc}")


async def _taken(*, username: str | None = None, email: str | None = None) -> bool:
    """用户名或邮箱是否已被占用。

    邮箱按小写比对：注册与登录都先 ``lower()``（见 api/v1/auth.py），库里可能存着
    历史大小写不同的值，用 lower 比较才不会漏判。
    """
    from sqlalchemy import func, select

    from app.models import User

    async with db_session() as session:
        if username is not None:
            hit = await session.scalar(select(User.id).where(User.username == username))
        else:
            assert email is not None
            hit = await session.scalar(
                select(User.id).where(func.lower(User.email) == email.lower())
            )
    return hit is not None


async def prompt_unique_username(initial: str | None, *, interactive: bool = True) -> str:
    """收用户名：空 / 超长 / 已占用就重问。

    ``initial`` 非空（命令行给了 --username）时只查一次，占用直接失败——参数化的
    调用不该被静默改成另一个名字。交互输入的才反复重问。
    ``interactive=False``（--noinput 或非终端）时不再提问，缺值直接失败。
    """
    given = initial is not None
    candidate = initial
    while True:
        if candidate is None:
            if not interactive:
                fail(f"非交互模式下必须提供用户名（--username 或 {SUPERUSER_ENV_USER}）")
            candidate = _read_line("  Username: ").strip()
            if not candidate:
                print("  用户名不能为空")
                continue
            if len(candidate) > USERNAME_MAX_LENGTH:
                print(f"  用户名最长 {USERNAME_MAX_LENGTH} 个字符")
                continue
        if not await _taken(username=candidate):
            return candidate
        if given:
            fail(f"用户名 {candidate} 已被占用")
        print(f"  用户名 {candidate} 已被占用，换一个")
        candidate = None


async def prompt_unique_email(initial: str | None, *, interactive: bool = True) -> str | None:
    """收邮箱：可留空（落 NULL）、格式错或已占用就重问。

    ``interactive=False`` 时缺值就是「明确留空」，返回 None（Django 的 --noinput
    也是这个语义：没给 DJANGO_SUPERUSER_EMAIL 就当空邮箱）。
    """
    given = initial is not None
    candidate = initial
    while True:
        if candidate is None:
            if not interactive:
                return None
            candidate = _read_line("  Email address: ").strip()
        if not candidate:
            return None
        if len(candidate) > EMAIL_MAX_LENGTH or not EMAIL_RE.match(candidate):
            if given:
                fail(f"邮箱格式不正确：{candidate}")
            print("  邮箱格式不正确（示例：name@example.com），直接回车可留空")
            candidate = None
            continue
        if not await _taken(email=candidate):
            return candidate
        if given:
            fail(f"邮箱 {candidate} 已被占用")
        print(f"  邮箱 {candidate} 已被占用，换一个")
        candidate = None


def resolve_password(
    initial: str | None,
    min_length: int,
    *,
    noinput: bool = False,
    interactive: bool | None = None,
) -> str:
    """口令来源：--password > 环境变量（--noinput / 非终端）> 交互输入。

    ``interactive`` 只给测试注入用，None 表示看 ``sys.stdin.isatty()``。
    非交互又没给口令时**直接失败**——不做「随机生成并打印」，那段口令只会丢在日志里。
    """
    if initial:
        _check_password(initial, min_length)
        return initial

    from_env = (os.environ.get(SUPERUSER_ENV_PASSWORD) or "").strip()
    if noinput or not (sys.stdin.isatty() if interactive is None else interactive):
        if not from_env:
            fail(
                "非交互模式下必须提供口令：--password，"
                f"或环境变量 {SUPERUSER_ENV_PASSWORD}"
            )
        _check_password(from_env, min_length)
        return from_env

    return prompt_password(min_length)


async def create_admin_record(username: str, email: str | None, password: str) -> None:
    """建号。

    用户名/邮箱在收集阶段已经查过；这里再查一次只为兜住并发（两个人同时建同名账号时，
    前一查会同时通过）。Django 的 createsuperuser 遇到已存在的用户名是直接报错，
    这里同语义。
    """
    from sqlalchemy import select

    from app.core.security import hash_password
    from app.models import User

    async with db_session() as session:
        if await session.scalar(select(User.id).where(User.username == username)):
            fail(f"用户名 {username} 已被占用")
        session.add(
            User(
                username=username,
                email=email,
                password_hash=hash_password(password),
                role="superuser",
                is_active=True,
                is_email_verified=True,
            )
        )
        await session.commit()
    if email:
        info(f"已创建超级管理员 {username}（{email}）")
    else:
        info(f"已创建超级管理员 {username}（未填邮箱）")


async def change_password(username: str, password: str | None) -> None:
    """改口令（等价 ``manage.py changepassword <username>``）。"""
    from sqlalchemy import select

    from app.core.security import hash_password
    from app.models import User

    min_length = await password_min_length()

    async with db_session() as session:
        user = await session.scalar(select(User).where(User.username == username))
        if user is None:
            fail(f"账号 {username} 不存在。用 `aihub doctor` 查看现有账号")

        if password:
            _check_password(password, min_length)
            new_password = password
        else:
            if not sys.stdin.isatty():
                fail(
                    "当前不是交互终端，无法读取口令。\n"
                    "  请在交互式终端运行，或用 --stdin 从管道读取。"
                )
            info(f"修改账号 {username} 的口令")
            new_password = prompt_password(min_length)

        user.password_hash = hash_password(new_password)
        await session.commit()
    info(f"{username} 的口令已更新")
    info("该账号已签发的登录令牌在到期前仍然有效（无状态 JWT）；如需全部失效请更换 JWT_SECRET")


# --------------------------------------------------------------------------- 子命令
async def _prepare_async(args: argparse.Namespace) -> None:
    step("1/3 检查依赖")
    info(f"配置真源：{PROJECT_ROOT / '.env'}")
    await wait_for_db(args.timeout)


async def _create_superuser_async(
    args: argparse.Namespace, *, interactive: bool | None = None
) -> int:
    """收集用户名 / 邮箱 / 口令并建号（顺序照 Django：Username → Email → Password）。"""
    min_length = await password_min_length()

    if args.noinput:
        initial_user = (os.environ.get(SUPERUSER_ENV_USER) or "").strip() or None
        initial_email = (os.environ.get(SUPERUSER_ENV_EMAIL) or "").strip() or None
        if initial_user is None:
            fail(f"--noinput 需要环境变量 {SUPERUSER_ENV_USER}")
    else:
        initial_user = (args.username or "").strip() or None
        initial_email = (args.email or "").strip() or None

    can_prompt = (sys.stdin.isatty() if interactive is None else interactive) and not args.noinput
    username = await prompt_unique_username(initial_user, interactive=can_prompt)
    email = await prompt_unique_email(initial_email, interactive=can_prompt)
    password = resolve_password(
        args.password, min_length, noinput=bool(args.noinput), interactive=interactive
    )
    await create_admin_record(username, email, password)
    return 0


def cmd_init(args: argparse.Namespace) -> int:
    # 第 1 段异步：等数据库（内部打印 1/3）
    asyncio.run(_prepare_async(args))

    # 同步：目录与迁移（alembic 内部自己起 loop，必须在异步之外调用）
    step("2/3 准备目录")
    ensure_directories()

    step("3/3 应用迁移")
    run_migrations()

    # 不建管理员：与 CVAT 的 cmd_init() 一致（backend_entrypoint.sh:40-52）
    info("初始化完成。首个管理员请执行：aihub createsuperuser")
    return 0


def cmd_createsuperuser(args: argparse.Namespace) -> int:
    step("创建超级管理员")
    asyncio.run(wait_for_db(args.timeout))
    return asyncio.run(_create_superuser_async(args))


def cmd_changepassword(args: argparse.Namespace) -> int:
    step(f"修改口令：{args.username}")
    asyncio.run(wait_for_db(args.timeout))
    password = sys.stdin.readline().strip() if args.stdin else args.password
    if args.stdin and not password:
        fail("从标准输入没读到内容")
    asyncio.run(change_password(args.username, password))
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    import uvicorn

    host = args.host or settings.aihub_host
    port = args.port or settings.aihub_port
    reload = args.reload
    workers = args.workers or settings.aihub_workers
    if workers != 1:
        raise SystemExit("YOLO 自动标注要求 AIHUB_WORKERS=1")

    if port_in_use(host, port):
        fail(f"{host}:{port} 已被占用。换 --port，或先停掉占用进程（`aihub doctor` 可查）")

    # uvicorn 的 worker 子进程要能 import app，工作目录必须在 server/
    os.chdir(BACKEND_DIR)

    if not args.quiet:
        info(f"监听 http://{host}:{port}  workers={workers}  reload={reload}")
        info(f"OpenAPI 文档 http://{host}:{port}{settings.api_prefix}/docs")
        url = access_url(None if in_container() else port)
        if url:
            info(f"用户访问 {url}")
        print(flush=True)

    uvicorn.run(
        "app.main:app",
        host=host,
        port=port,
        workers=workers,
        reload=reload,
        log_level="warning" if args.quiet else ("debug" if settings.debug else "info"),
    )
    return 0


def cmd_doctor(_: argparse.Namespace) -> int:
    """环境自检：一条命令回答「为什么起不来」。"""
    step("配置")
    root_env = PROJECT_ROOT / ".env"
    backend_env = BACKEND_DIR / ".env"
    info(f"仓库根 .env：{'存在' if root_env.exists() else '不存在（用默认值）'}  {root_env}")
    info(f"server/.env：{'存在' if backend_env.exists() else '不存在'}  {backend_env}")
    info(f"数据库（已隐去口令）：{_mask_dsn(settings.database_url)}")
    info(f"监听：{settings.aihub_host}:{settings.aihub_port}  workers={settings.aihub_workers}")
    info(f"数据目录：{settings.data_root}")
    # 用户实际打开的地址：容器里是 ui(nginx) 的对外端口，Windows 原生 nginx 也使用对外端口。
    url = access_url()
    if url:
        info(f"用户访问：{url}（localhost / 127.0.0.1 被 Nginx 刻意拒绝）")
    else:
        info("用户访问：未填 AIHUB_PUBLIC_IP，容器内无法判断本机局域网 IP，请补上再查看")

    step("连通性")
    ok_db, db_detail = asyncio.run(_probe_db())
    print(f"  {'[ok]  ' if ok_db else '[失败]'} 数据库：{db_detail}")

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

    step("磁盘布局")
    for level, message in disk_layout_notes():
        print(f"  [{level}] {message}")

    step("内置模型（镜像层）")
    # 只读检查：内置权重应由镜像构建期写好；本机开发用 aihub fetch-builtin 补。
    # 这里不自动下载——运行期往数据卷写系统权重正是这次改造要消除的行为。
    from app.services import model_paths
    from app.services.builtin_fetch import read_manifest

    root = model_paths.builtin_root()
    manifest = model_paths.builtin_manifest()
    names = read_manifest(manifest) if manifest.is_file() else []
    missing = [n for n in names if model_paths.resolve_weights(n) is None]
    total = sum(
        p.stat().st_size
        for n in names
        if (p := model_paths.builtin_weights(n)).is_file()
    )
    print(
        f"  目录：{root}（清单 {len(names)} 个，已就位 {len(names) - len(missing)} 个，"
        f"{total / 1048576:.0f} MB）"
    )
    for name in missing:
        print(f"  [缺失] {name}")
    if missing or not names:
        print("         补齐：aihub fetch-builtin（本机）／重建镜像（容器）")
    # 老部署的用户数据目录里会留一份同名权重（改造前写进去的），已不再被使用：
    # 只是提示，不自动删——那是宿主机上别人的文件
    stale = [
        n
        for n in names
        if (model_paths.user_weights(n)).is_file()
        and model_paths.builtin_weights(n).is_file()
    ]
    if stale:
        print(f"  [提示] 用户数据目录里有 {len(stale)} 个与内置同名的旧权重，已不再使用，可删除")

    if ok_db:
        step("账号")
        rows = asyncio.run(_account_summary())
        admins = [name for name, role in rows if role == "superuser"]
        print(f"  账号总数：{len(rows)}，超级管理员：{len(admins)} 个 {admins}")
        if not admins:
            print("  [注意] 没有超级管理员，执行：aihub createsuperuser")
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
def cmd_fetch_builtin(args: argparse.Namespace) -> int:
    """把内置权重补齐到镜像层目录（本机开发用）。

    容器里不需要这条：Dockerfile.server 在独立阶段用同一个下载器
    （services/builtin_fetch.py）把权重写进 /app/builtin_models。所以「开发机一套、
    镜像另一套」的分叉不存在——共用清单与下载实现。
    """
    from dotenv import dotenv_values

    from app.services import base_models, model_paths

    # 只在手动补齐内置权重的 CLI 进程设置构建代理，正常服务不加载它。
    env = dotenv_values(PROJECT_ROOT / ".env", encoding="utf-8-sig")
    proxy = os.environ.get("BUILD_HTTP_PROXY", env.get("BUILD_HTTP_PROXY"))
    if proxy:
        os.environ.update(HTTP_PROXY=proxy, HTTPS_PROXY=proxy, http_proxy=proxy, https_proxy=proxy)

    step("内置模型")
    info(f"清单：{model_paths.builtin_manifest()}")
    info(f"目标目录：{model_paths.builtin_root()}")
    try:
        done = base_models.fetch_builtin(force=args.force)
    except base_models.BaseModelError as exc:
        fail(f"{exc.key}：{exc.params}")
        return 1
    except RuntimeError as exc:  # 网络/校验失败
        fail(str(exc))
        return 1
    info(f"完成：本次新下载 {len(done)} 个")
    return 0


def disk_layout_notes() -> list[tuple[str, str]]:
    """磁盘布局体检结果，返回 [(级别, 文案)]。

    导出目录里的图片是**硬链接**（services/yolo.py::_link_or_copy）。跨文件系统时
    ``os.link`` 会失败并静默退化为 ``copy2``：功能正常，但每训练一次就多一份图片，
    空间随训练次数线性增长，而且删掉导出目录也释放不回来。所以这里比较两个目录的
    ``st_dev``：同一个设备号才说明硬链接真的生效。

    级别沿用 doctor 现有约定：``[ok]`` / ``[失败]`` / ``[占用]`` / ``[提示]``；
    跨盘是「能跑但会浪费空间」，用 ``[注意]``（= 警告）。
    """
    notes: list[tuple[str, str]] = []
    for label, root in (
        ("数据目录", settings.data_root),
        ("导出目录", settings.datasets_root),
    ):
        if not Path(root).is_dir():
            notes.append(("缺失", f"{label}：{root}（执行 aihub init 建目录）"))
    try:
        data_dev = os.stat(settings.data_root).st_dev
        datasets_dev = os.stat(settings.datasets_root).st_dev
    except OSError:
        notes.append(("注意", "目录不可读，跳过同文件系统检查"))
        return notes
    if data_dev == datasets_dev:
        notes.append(("ok", "数据与导出在同一文件系统：导出走硬链接，不额外占空间"))
    else:
        notes.append(
            (
                "注意",
                "数据与导出不在同一文件系统"
                f"（dev {data_dev} ≠ {datasets_dev}）："
                "硬链接会退化为复制，空间会随训练次数线性增长",
            )
        )
        notes.append(
            ("注意", "修法：让导出目录与数据目录同盘（容器里两者都在 /app/data 下，无需处理）")
        )
    return notes


def cmd_prune(args: argparse.Namespace) -> int:
    """回收磁盘：历史导出目录 → 孤儿 run 目录 → 孤儿图片（默认 dry-run）。

    与定时任务（services/cache_cleanup.py 每天 0/12 点）共用
    ``services/reclaim.py::run_reclaim``，所以「命令行看到会删什么」就是
    「定时任务会删什么」。
    """
    from app.services import reclaim

    apply = bool(getattr(args, "apply", False))
    step("磁盘回收" + ("（apply，真正删除）" if apply else "（dry-run，不删任何文件）"))
    info(f"导出目录：{settings.datasets_root}")
    info(f"训练产物：{settings.training_root}")
    info(f"图片目录：{Path(settings.data_root) / 'images'}")
    info(
        f"阈值：孤儿目录 {settings.storage_orphan_ttl_hours} 小时未变动才删、"
        f"图片宽限期 {settings.storage_gc_grace_seconds} 秒"
    )
    try:
        summary = asyncio.run(reclaim.run_reclaim(apply=apply))
    except Exception as exc:  # noqa: BLE001 - 数据库不可用等，直接报错退出
        fail(f"回收失败（未删除任何文件）：{type(exc).__name__}: {exc}")
        return 1

    if summary.error:
        # 图片 GC 在 DB 查询失败时整轮放弃：其它两类仍按规则执行，这里如实说明
        print(f"  [注意] 图片回收已跳过：{summary.error}")
    for label, items in (
        ("历史导出目录", summary.export_dirs),
        ("孤儿 run 目录", summary.run_dirs),
        ("孤儿图片", summary.images),
    ):
        print(f"  {label}：{len(items)} 个，{_human_bytes(sum(i.size for i in items))}")
        for item in items[:20]:
            note = f"（{item.note}）" if item.note else ""
            print(f"    {item.path}{note}  {_human_bytes(item.size)}")
        if len(items) > 20:
            print(f"    … 其余 {len(items) - 20} 个省略")
    dataset_bytes = sum(i.size for i in summary.datasets)
    print(f"  孤儿数据集行：{len(summary.datasets)} 条，{_human_bytes(dataset_bytes)}")
    for item in summary.datasets[:20]:
        where = str(item.path) if item.path is not None else "（无导出目录）"
        note = f"（{item.note}）" if item.note else ""
        total = item.actual_size or item.size
        detail = f"共 {_human_bytes(total)}"
        if item.files:
            detail += f" / {item.files} 文件"
        if item.size != total:
            detail += f"，实际可释放 {_human_bytes(item.size)}"
        print(
            f"    dataset #{item.dataset_id} {item.name} "
            f"[{item.source_type}/{item.source_id}]  {where}{note}  {detail}"
        )
    if len(summary.datasets) > 20:
        print(f"    … 其余 {len(summary.datasets) - 20} 条省略")
    print(
        f"  合计：{summary.total_count} 项，"
        f"{_human_bytes(summary.total_bytes)}"
        + ("（已删除）" if apply else "（预计可释放）")
    )
    if not apply:
        info("以上是预计值：硬链接只有 link count 归零才真正释放，导出目录会先删，图片随后才算。")
        info("确认后执行 aihub prune --apply")
    elif summary.total_count == 0:
        info("没有可回收的内容")
    return 0


def _human_bytes(size: int) -> str:
    value = float(max(0, size))
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} B" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} GB"


async def _detach_weights_async(apply: bool) -> object:
    """``aihub models detach-weights`` 的异步主体（单测可直接 await）。"""
    from app.services import weights as weights_service

    async with db_session() as session:
        return await weights_service.detach_weights(session, apply=apply)


def cmd_detach_weights(args: argparse.Namespace) -> int:
    """把落在训练 run_<id>/ 目录内的模型权重复制到 models_root 并改路径。

    默认 dry-run；``--apply`` 才真正复制并更新数据库。与 ``aihub prune`` 同思路：
    先看清单确认，再执行。
    """
    apply = bool(getattr(args, "apply", False))
    step("模型权重脱钩" + ("（apply，真正复制并更新路径）" if apply else "（dry-run，不改库、不写文件）"))
    info(f"模型权重目录：{settings.models_root}")
    info(f"训练产物目录：{settings.training_root}")
    try:
        summary = asyncio.run(_detach_weights_async(apply))
    except Exception as exc:  # noqa: BLE001 - 数据库不可用等，直接报错退出
        fail(f"脱钩失败（未修改任何记录）：{type(exc).__name__}: {exc}")
        return 1

    if not summary.items:
        info("没有落在 run_<id>/ 目录内的模型权重，无需处理")
        return 0
    print_detach_summary(summary, apply)
    return 0


def print_detach_summary(summary, apply: bool) -> None:
    """打印 ``detach-weights`` 的逐条清单与汇总（独立出来便于单测直接调用）。"""
    for item in summary.items:
        print(
            f"  model #{item.model_id}  {item.name}  "
            f"training_run_id={item.training_run_id if item.training_run_id is not None else '-'}"
            f"  动作={item.action}",
            flush=True,
        )
        print(
            f"    源：{item.source}（{'存在' if item.source_exists else '缺失'}，"
            f"{_human_bytes(item.size)}）"
        )
        print(f"    目标：{item.target}")
        if item.note:
            print(f"    说明：{item.note}")

    counts = summary.action_counts()
    print(
        "  汇总："
        + "，".join(f"{action} {count} 条" for action, count in sorted(counts.items()))
    )
    if summary.missing:
        print(f"  [注意] 源文件缺失 {len(summary.missing)} 条（标 skip-missing，数据库未改动）")
    if apply:
        info(f"完成：已处理 {summary.changed} 条，未处理 {len(summary.items) - summary.changed} 条")
    else:
        info("以上是预览：确认后执行 aihub models detach-weights --apply")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="aihub",
        description="AIHUB 部署与运维命令（Windows / Linux / macOS 与容器内一致）",
    )
    parser.add_argument("--version", action="version", version=settings.app_name)
    sub = parser.add_subparsers(dest="command", metavar="<命令>")

    p_init = sub.add_parser("init", help="初始化：等数据库、建目录、迁移（不建管理员）")
    p_init.add_argument("--timeout", type=float, default=60.0, help="等待数据库的秒数（默认 60）")
    p_init.set_defaults(func=cmd_init)

    p_run = sub.add_parser("run", help="启动后端服务（等价 CVAT 的 run server）")
    p_run.add_argument("--host", help="监听地址（默认取 AIHUB_HOST）")
    p_run.add_argument("--port", type=int, help="监听端口（默认取 AIHUB_PORT）")
    p_run.add_argument("--workers", type=int, help="进程数（默认取 AIHUB_WORKERS）")
    p_run.add_argument("--reload", action="store_true", help="代码变更自动重载（仅开发用）")
    p_run.add_argument(
        "--quiet", action="store_true", help="省略启动信息和访问日志，保留警告和错误"
    )
    p_run.set_defaults(func=cmd_run)

    p_super = sub.add_parser(
        "createsuperuser", help="创建超级管理员（等价 manage.py createsuperuser）"
    )
    p_super.add_argument("--username", help="用户名（不给则交互提问）")
    p_super.add_argument("--email", help="邮箱（不给则交互提问；可直接留空）")
    p_super.add_argument("--password", help="口令（不推荐：会进 shell 历史；建议留空走交互）")
    p_super.add_argument(
        "--noinput",
        action="store_true",
        help=(
            "不交互，从环境变量读取（等价 Django 的 --noinput）："
            f"{SUPERUSER_ENV_USER} / {SUPERUSER_ENV_EMAIL} / {SUPERUSER_ENV_PASSWORD}"
        ),
    )
    p_super.add_argument("--timeout", type=float, default=60.0)
    p_super.set_defaults(func=cmd_createsuperuser)

    # changepassword 是 Django 的命令名；reset-password 是上一版的名字，
    # 保留成别名，免得 README/脚本里的旧命令突然失效。
    for name, help_text in (
        ("changepassword", "修改账号口令（等价 manage.py changepassword）"),
        ("reset-password", "重置账号口令（changepassword 的别名）"),
    ):
        p_change = sub.add_parser(name, help=help_text)
        p_change.add_argument("username", help="要改口令的账号名")
        p_change.add_argument("--password", help="新口令（不推荐；建议留空走交互输入）")
        p_change.add_argument("--stdin", action="store_true", help="从标准输入读口令（脚本/容器用）")
        p_change.add_argument("--timeout", type=float, default=60.0)
        p_change.set_defaults(func=cmd_changepassword)

    p_doctor = sub.add_parser("doctor", help="环境自检：配置、连通性、目录、端口、账号")
    p_doctor.set_defaults(func=cmd_doctor)

    # 内置权重（SAM2 + YOLO11 十个）在容器里由镜像构建期烘入；本机开发跑这一条补齐。
    # 与 Dockerfile 共用 services/builtin_fetch.py 与 builtin_models/manifest.txt，
    # 不存在「开发机一套、镜像另一套」的分叉。
    p_fetch = sub.add_parser(
        "fetch-builtin", help="补齐系统内置模型权重（本机开发用；容器里由镜像提供）"
    )
    p_fetch.add_argument("--force", action="store_true", help="已存在的也重新下载")
    p_fetch.set_defaults(func=cmd_fetch_builtin)

    # 磁盘回收：默认 dry-run，只有显式 --apply 才删（误删不可回滚，宁可多点一步）
    p_prune = sub.add_parser(
        "prune", help="回收磁盘：历史导出目录、孤儿 run 目录、孤儿图片（默认只预览）"
    )
    p_prune.add_argument("--apply", action="store_true", help="真正删除（不加则只打印计划）")
    p_prune.set_defaults(func=cmd_prune)

    # 模型维护：权重脱钩（默认 dry-run，确认后 --apply）
    p_models = sub.add_parser("models", help="模型权重维护命令")
    models_sub = p_models.add_subparsers(dest="models_command", metavar="<子命令>")
    p_detach = models_sub.add_parser(
        "detach-weights",
        help="把落在训练 run_<id>/ 内的模型权重复制到 models_root 并改路径（默认只预览）",
    )
    p_detach.add_argument(
        "--apply", action="store_true", help="真正复制并更新数据库（不加则只打印计划）"
    )
    p_detach.set_defaults(func=cmd_detach_weights)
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
