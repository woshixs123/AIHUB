"""测试共用夹具：一个「用完就回滚」的异步会话 + 可连接的 PostgreSQL。

为什么需要它：本项目的接口测试既要覆盖权限、级联删除、唯一约束这类只有真库才能
验证的行为，又不能往开发库里留脏数据。做法是把会话绑在一个外层事务上，并让
SQLAlchemy 用 SAVEPOINT 承接被测代码里的 ``commit()``
（``join_transaction_mode="create_savepoint"``）—— 路线里所有 commit 只释放
savepoint，测试结束整体 rollback，数据与自增序列之外的痕迹都消失。

连不上库时 ``pytest.skip`` 而不是失败：这些是契约测试，不该因为本机没起 PG 就
把整个套件弄红。
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from app.core.config import settings


@pytest.fixture
async def pg_engine() -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(settings.database_url)
    try:
        async with engine.connect():
            pass
    except Exception as exc:  # noqa: BLE001 - 环境缺库时跳过而不是失败
        await engine.dispose()
        pytest.skip(f"需要可连接的 PostgreSQL：{exc}")
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
async def db_session(pg_engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    conn = await pg_engine.connect()
    trans = await conn.begin()
    session = AsyncSession(
        bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False
    )
    try:
        yield session
    finally:
        await session.close()
        await trans.rollback()
        await conn.close()
