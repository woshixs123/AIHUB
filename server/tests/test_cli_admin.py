"""管理员命令的交互契约（照 Django ``createsuperuser`` / ``changepassword``）。

被测的是 `cli.py` 里的收集逻辑，不启动真实进程：

- ``cli._read_line`` 换成按队列返回的假函数，用来复现「输错了重问」；
- ``cli.db_session`` 换成 conftest 的 savepoint 会话，用例结束整体回滚，不留脏数据。

对应 CVAT 的依据：``site/content/en/docs/administration/community/basics/
admin-account.md:30-45``（手动执行 createsuperuser，依次填 username / email /
password）与 ``.github/workflows/main.yml:403``（--noinput + 环境变量）。
"""

from __future__ import annotations

import argparse
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import cli
from app.core.security import hash_password, verify_password
from app.models import User

PASSWORD = "Str0ng-Pass-123"


def _args(**kwargs: object) -> argparse.Namespace:
    base: dict[str, object] = {
        "username": None,
        "email": None,
        "password": None,
        "noinput": False,
        "timeout": 1.0,
    }
    base.update(kwargs)
    return argparse.Namespace(**base)


def _unique(prefix: str = "t") -> str:
    return f"{prefix}{uuid.uuid4().hex[:10]}"


def _feed(monkeypatch: pytest.MonkeyPatch, values: list[str]) -> None:
    """把交互输入排成队列；多问一次就会断言失败（说明有重问逻辑漏了）。"""
    queue = list(values)

    def fake_read(prompt: str, *, secret: bool = False) -> str:
        assert queue, f"输入队列已空，但 CLI 仍在提问：{prompt}"
        return queue.pop(0)

    monkeypatch.setattr(cli, "_read_line", fake_read)


@pytest.fixture
async def cli_db(monkeypatch: pytest.MonkeyPatch, db_session: AsyncSession) -> AsyncSession:
    """让 CLI 的事务走测试会话（SAVEPOINT），用例结束整体回滚。"""

    @asynccontextmanager
    async def fake_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    monkeypatch.setattr(cli, "db_session", fake_session)
    return db_session


async def test_creates_superuser_with_username_email_password(
    cli_db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    name, mail = _unique(), f"{_unique()}@example.com"
    _feed(monkeypatch, [name, mail, PASSWORD, PASSWORD])

    assert await cli._create_superuser_async(_args(), interactive=True) == 0

    user = await cli_db.scalar(select(User).where(User.username == name))
    assert user is not None
    assert user.role == "superuser"
    assert user.email == mail
    assert user.is_active is True
    assert user.is_email_verified is True
    assert verify_password(PASSWORD, user.password_hash)


async def test_reprompts_when_username_is_taken(
    cli_db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    taken = _unique()
    cli_db.add(User(username=taken, password_hash=hash_password(PASSWORD)))
    await cli_db.flush()

    name, mail = _unique(), f"{_unique()}@example.com"
    # 第一次输入已占用的名字 → 应重问，而不是失败或静默换名
    _feed(monkeypatch, [taken, name, mail, PASSWORD, PASSWORD])

    assert await cli._create_superuser_async(_args(), interactive=True) == 0
    assert await cli_db.scalar(select(User).where(User.username == name)) is not None


async def test_given_username_taken_fails_instead_of_renaming(
    cli_db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """--username 是参数化的调用：占用时直接失败，不该悄悄换成别的名字。"""
    taken = _unique()
    cli_db.add(User(username=taken, password_hash=hash_password(PASSWORD)))
    await cli_db.flush()

    _feed(monkeypatch, [])
    with pytest.raises(SystemExit):
        await cli._create_superuser_async(
            _args(username=taken, password=PASSWORD), interactive=True
        )


async def test_reprompts_when_email_is_taken(
    cli_db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    taken_mail = f"{_unique()}@example.com"
    cli_db.add(
        User(username=_unique(), email=taken_mail, password_hash=hash_password(PASSWORD))
    )
    await cli_db.flush()

    name, mail = _unique(), f"{_unique()}@example.com"
    _feed(monkeypatch, [name, taken_mail, mail, PASSWORD, PASSWORD])

    assert await cli._create_superuser_async(_args(), interactive=True) == 0
    user = await cli_db.scalar(select(User).where(User.username == name))
    assert user is not None and user.email == mail


async def test_reprompts_on_invalid_email(
    cli_db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    name, mail = _unique(), f"{_unique()}@example.com"
    _feed(monkeypatch, [name, "not-an-email", mail, PASSWORD, PASSWORD])

    assert await cli._create_superuser_async(_args(), interactive=True) == 0
    user = await cli_db.scalar(select(User).where(User.username == name))
    assert user is not None and user.email == mail


async def test_empty_email_is_stored_as_null(
    cli_db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """空邮箱必须落 NULL：users.email 是 unique，存空串会让第二个空邮箱撞约束。"""
    name = _unique()
    _feed(monkeypatch, [name, "", PASSWORD, PASSWORD])

    assert await cli._create_superuser_async(_args(), interactive=True) == 0
    user = await cli_db.scalar(select(User).where(User.username == name))
    assert user is not None and user.email is None


async def test_reprompts_when_passwords_differ(
    cli_db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    name, mail = _unique(), f"{_unique()}@example.com"
    _feed(monkeypatch, [name, mail, PASSWORD, "Different-Pass-1", PASSWORD, PASSWORD])

    assert await cli._create_superuser_async(_args(), interactive=True) == 0
    user = await cli_db.scalar(select(User).where(User.username == name))
    assert user is not None and verify_password(PASSWORD, user.password_hash)


async def test_reprompts_when_password_is_too_short(
    cli_db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    name, mail = _unique(), f"{_unique()}@example.com"
    _feed(monkeypatch, [name, mail, "short", "short", PASSWORD, PASSWORD])

    assert await cli._create_superuser_async(_args(), interactive=True) == 0
    assert await cli_db.scalar(select(User).where(User.username == name)) is not None


async def test_noinput_reads_environment_variables(
    cli_db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    name, mail = _unique(), f"{_unique()}@example.com"
    monkeypatch.setenv(cli.SUPERUSER_ENV_USER, name)
    monkeypatch.setenv(cli.SUPERUSER_ENV_EMAIL, mail)
    monkeypatch.setenv(cli.SUPERUSER_ENV_PASSWORD, PASSWORD)
    _feed(monkeypatch, [])  # 一个输入都不该读

    assert await cli._create_superuser_async(_args(noinput=True)) == 0
    user = await cli_db.scalar(select(User).where(User.username == name))
    assert user is not None and user.email == mail


async def test_noinput_without_password_fails(
    monkeypatch: pytest.MonkeyPatch, cli_db: AsyncSession
) -> None:
    monkeypatch.setenv(cli.SUPERUSER_ENV_USER, _unique())
    monkeypatch.delenv(cli.SUPERUSER_ENV_PASSWORD, raising=False)
    _feed(monkeypatch, [])

    with pytest.raises(SystemExit):
        await cli._create_superuser_async(_args(noinput=True))


async def test_noinput_without_username_fails(
    monkeypatch: pytest.MonkeyPatch, cli_db: AsyncSession
) -> None:
    monkeypatch.delenv(cli.SUPERUSER_ENV_USER, raising=False)
    monkeypatch.setenv(cli.SUPERUSER_ENV_PASSWORD, PASSWORD)
    _feed(monkeypatch, [])

    with pytest.raises(SystemExit):
        await cli._create_superuser_async(_args(noinput=True))


async def test_changepassword_updates_only_the_hash(
    cli_db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    name, mail = _unique(), f"{_unique()}@example.com"
    cli_db.add(
        User(
            username=name,
            email=mail,
            password_hash=hash_password(PASSWORD),
            role="superuser",
        )
    )
    await cli_db.flush()

    new_password = "An0ther-Pass-456"
    await cli.change_password(name, new_password)

    user = await cli_db.scalar(select(User).where(User.username == name))
    assert user is not None
    assert user.email == mail  # 其他字段不动
    assert user.role == "superuser"
    assert verify_password(new_password, user.password_hash)
    assert not verify_password(PASSWORD, user.password_hash)


def test_reset_password_is_an_alias_of_changepassword() -> None:
    """旧命令名不能失效：README 与既有脚本里出现过 reset-password。"""
    parser = cli.build_parser()
    assert parser.parse_args(["changepassword", "admin"]).func is cli.cmd_changepassword
    assert parser.parse_args(["reset-password", "admin"]).func is cli.cmd_changepassword


def test_init_no_longer_creates_admin() -> None:
    """init 与 CVAT 的 cmd_init 一致：只迁移，不建号，也不收管理员参数。"""
    parser = cli.build_parser()
    args = parser.parse_args(["init"])
    assert not hasattr(args, "username")
    assert not hasattr(args, "password")
    assert args.func is cli.cmd_init
