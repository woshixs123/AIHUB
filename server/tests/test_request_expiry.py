"""请求过期后应立即从所有读取入口消失，清理循环只删除已到期的终态记录。"""

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.api.v1 import admin, lambda_api, server
from app.core import request_ttl
from app.db import base
from app.models import Request
from app.services.request_cleanup import RequestCleaner


def make_request(status, ended_at=None):
    return Request(action="autoannotate", target_type="task", target_id=1, status=status, ended_at=ended_at)


async def test_expiry_boundary(db_session):
    now = datetime.now(UTC)
    items = []
    for action, success, failure in [
        ("autoannotate", 1800, 10800),
        ("import", 3600, 2592000),
        ("create", 500, 31536000),
        ("export", request_ttl.settings.export_cache_ttl, request_ttl.settings.export_cache_ttl),
    ]:
        for status, seconds in [("finished", success), ("failed", failure)]:
            for offset in (0, 1):
                end = now - timedelta(seconds=seconds) + timedelta(microseconds=offset)
                row = make_request(status, end)
                row.action = action
                items.append(row)
                assert request_ttl.is_expired(action, status, end, now) == (offset == 0)
    db_session.add_all(items)
    await db_session.flush()
    expired = await db_session.scalars(select(Request.id).where(request_ttl.expired_condition(now)))
    ids = set(expired)
    assert [item.id in ids for item in items] == [True, False] * 8


async def test_cleanup_and_visibility(db_session, monkeypatch):
    @asynccontextmanager
    async def session():
        yield db_session

    monkeypatch.setattr(base, "async_session_factory", session)
    user = SimpleNamespace(role="superuser", id=1)
    before = (await admin._counts(db_session))["requests"]
    old = datetime.now(UTC) - timedelta(hours=1)
    expired = make_request("finished", old)
    active = make_request("started")
    failed = make_request("failed", old)
    db_session.add_all([expired, active, failed])
    await db_session.flush()
    assert (await admin._counts(db_session))["requests"] == before + 2
    for api in (server, lambda_api):
        with pytest.raises(HTTPException) as err:
            await api.get_request(expired.id, db_session, user)
        assert err.value.status_code == 404
    assert await RequestCleaner().cron_cleanup() >= 1
    ids = set(await db_session.scalars(select(Request.id)))
    assert expired.id not in ids and {active.id, failed.id} <= ids
    assert (await admin._counts(db_session))["requests"] == before + 2


@pytest.mark.parametrize("api", [server, lambda_api])
async def test_cancel(db_session, api):
    queued = make_request("queued")
    running = make_request("started")
    db_session.add_all([queued, running])
    await db_session.flush()
    for row in (queued, running):
        await api.cancel_request(row.id, db_session, SimpleNamespace(role="superuser", id=1))
    assert queued.status == "canceled" and queued.ended_at is not None
    await api.cancel_request(queued.id, db_session, SimpleNamespace(role="superuser", id=1))
    assert running.status == "started" and running.cancel_requested_at is not None
