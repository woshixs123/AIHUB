"""Live stream isolation, bounded queues, shared reading and commit signals."""

import asyncio
import json

from fastapi.testclient import TestClient
from sqlalchemy import text

from app.main import app
from app.services import streams
from app.services.streams import Hub, Subscription, encode


def test_cookie_required_even_with_token_query():
    client = TestClient(app)
    for url in ("stream/system", "stream/trainings", "trainings/1/logs/stream"):
        assert client.get("/api/" + url + "?token=invalid").status_code == 401


async def test_backpressure_resync_and_revocation_preempt_pending():
    sub = Subscription("trainings", 5, False, "a")
    for i in range(10):
        sub.send(encode("progress", id=i))
    sub.send(encode("deleted", id=1))
    assert json.loads(await sub.receive())["kind"] == "resync"
    sub.send(b"a" * (streams.MAX_BYTES + 1))
    assert json.loads(await sub.receive())["kind"] == "resync"
    sub.send(encode("progress"))
    sub.close()
    assert json.loads(await sub.receive())["kind"] == "revoked"
    assert sub.pending == 0 and sub.queue.empty()


async def test_shared_reader_final_drain_and_cleanup(tmp_path, monkeypatch):
    monkeypatch.setattr(streams.training, "run_dir", lambda _: tmp_path)
    path = tmp_path / "train.log"
    path.write_bytes(b"first\n")
    hub = Hub()
    clients = [Subscription("log", i, False, str(i), 15) for i in range(10)]
    for client in clients:
        hub.subscribe(client)
    reader = hub.readers[15]

    async def get(sub):
        while True:
            packet = json.loads(await asyncio.wait_for(sub.receive(), 2))
            if packet["kind"] != "resync":
                return packet

    for client in clients:
        assert (await get(client))["text"] == "first\n"
    with path.open("ab") as log:
        log.write("完成\n".encode())
    await hub.dispatch({"kind": "finished", "id": 15})
    for client in clients:
        assert (await get(client))["text"] == "完成\n"
        assert (await get(client))["kind"] == "end"
        hub.remove(client)
    assert reader.task.done() and not hub.readers and not hub.clients


async def test_cookie_logout_does_not_close_other_sessions():
    hub = Hub()
    a, b = [Subscription("trainings", 5, False, key) for key in ("one", "two")]
    hub.subscribe(a)
    hub.subscribe(b)
    await hub.dispatch({"kind": "logout", "cookie": "one"})
    assert a.closed and not b.closed


async def test_notifications_follow_commit_and_skip_rollback(pg_engine):
    import asyncpg
    from sqlalchemy.engine import make_url

    from app.core.config import settings

    url = make_url(settings.database_url).set(drivername="postgresql")
    conn = await asyncpg.connect(url.render_as_string(hide_password=False))
    events = asyncio.Queue()
    try:
        await conn.add_listener(
            streams.CHANNEL, lambda *args: events.put_nowait(json.loads(args[-1]))
        )
        async with pg_engine.connect() as db:
            sql = text(
                "INSERT INTO training_runs(name,status) VALUES ('phase3 notification test','finished') RETURNING id"
            )
            rolled_back = await db.scalar(sql)
            await db.rollback()
            row = await db.scalar(sql)
            await db.execute(
                text("UPDATE training_runs SET name='renamed', assignee_id=NULL WHERE id=:id"),
                {"id": row},
            )
            await db.execute(text("DELETE FROM training_runs WHERE id=:id"), {"id": row})
            await db.commit()
            received = []
            async with asyncio.timeout(5):
                while len(received) < 3:
                    event = await events.get()
                    assert event["id"] != rolled_back
                    if event["id"] == row:
                        received.append(event["kind"])
            assert received == ["created", "updated", "deleted"]
    finally:
        await conn.close()


async def test_slow_log_client_gets_catch_up_before_end():
    sub = Subscription("log", 1, False, "session", 1)
    for i in range(10):
        sub.send(encode("log", offset=i))
    sub.send(encode("end"))
    assert await sub.receive() == encode("resync")
    assert await sub.receive() == encode("end")
    assert sub.pending == 0


async def test_project_change_only_affects_relevant_subscribers():
    hub = Hub()
    member = Subscription("log", 10, False, "m", 25)
    member.project_id = 5
    unrelated = Subscription("log", 10, False, "m", 26)
    unrelated.project_id = 6
    admin = Subscription("log", 1, True, "a", 25)
    admin.project_id = 5
    new_member = Subscription("trainings", 11, False, "n")
    hub.clients.update([member, unrelated, admin, new_member])
    await hub.dispatch({"kind": "projects", "id": 5, "previous": [1, 10], "current": [1, 11]})
    assert member.closed and await member.receive() == encode("revoked")
    assert unrelated.queue.empty() and admin.queue.empty()
    assert await new_member.receive() == encode("resync")
