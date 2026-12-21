"""Bounded, process-local SSE fanout. PostgreSQL sends identifiers after commit."""

import asyncio
import hashlib
import json
import logging
from contextlib import suppress

import asyncpg
from sqlalchemy import select, text
from sqlalchemy.engine import make_url

from app.core.config import settings
from app.db.base import async_session_factory
from app.models import Project, TrainingRun, User
from app.services import training
from app.services.training_log import tail_log

logger = logging.getLogger(__name__)
CHANNEL = "aihub_events"
MAX_BYTES = 512 * 1024
TERMINAL = {"finished", "failed", "cancelled", "deleted"}


def encode(kind, **data):
    return json.dumps({"kind": kind, **data}, ensure_ascii=False, separators=(",", ":")).encode()


class Subscription:
    def __init__(self, topic, uid, admin, cookie, run_id=None):
        self.topic, self.uid, self.admin, self.cookie, self.run_id = (
            topic,
            uid,
            admin,
            cookie,
            run_id,
        )
        self.queue = asyncio.Queue(maxsize=10)
        self.pending = 0
        self.closed = False
        self.project_id = None

    def send(self, data):
        if self.closed:
            return
        if self.queue.full() or self.pending + len(data) > MAX_BYTES:
            while not self.queue.empty():
                self.queue.get_nowait()
            self.pending = 0
            # Lost terminal messages, too, are reconciled from a fresh snapshot.
            if data == encode("end"):
                self.send(encode("resync"))
            else:
                data = encode("resync")
        self.queue.put_nowait(data)
        self.pending += len(data)

    async def receive(self):
        data = await self.queue.get()
        self.pending -= len(data)
        return data

    def close(self, kind="revoked"):
        if self.closed:
            return
        while not self.queue.empty():
            self.queue.get_nowait()
        self.pending = 0
        self.send(encode(kind))
        self.closed = True


class LogReader:
    def __init__(self, run_id):
        self.run_id = run_id
        self.clients = set()
        self.wake = asyncio.Event()
        self.finished = False
        self.task = asyncio.create_task(self.run())

    def publish(self, data):
        for sub in self.clients:
            sub.send(data)

    async def run(self):
        path = training.run_dir(self.run_id) / "train.log"
        offset = generation = None
        try:
            while self.clients:
                self.wake.clear()
                final = self.finished
                result = await asyncio.to_thread(tail_log, path, offset, generation)
                if result["text"] or result["reset"] and result["generation"] != generation:
                    self.publish(encode("log", start=offset, **result))
                offset, generation = result["offset"], result["generation"]
                if result["has_more"]:
                    continue
                if final:
                    self.publish(encode("end"))
                    return
                with suppress(TimeoutError):
                    await asyncio.wait_for(self.wake.wait(), 1)
        except Exception:
            logger.exception("Log stream failed for %s", self.run_id)
            for sub in self.clients:
                sub.close("retry")


class Hub:
    def __init__(self):
        self.clients = set()
        self.readers = {}
        self.ready = False

    def subscribe(self, sub, finished=False):
        self.clients.add(sub)
        if sub.run_id is not None:
            reader = self.readers.get(sub.run_id)
            if not reader or reader.task.done():
                reader = self.readers[sub.run_id] = LogReader(sub.run_id)
            else:
                sub.send(encode("resync"))
            reader.clients.add(sub)
            if finished:
                reader.finished = True
                reader.wake.set()

    def remove(self, sub):
        self.clients.discard(sub)
        reader = self.readers.get(sub.run_id)
        if reader and sub in reader.clients:
            reader.clients.remove(sub)
            if not reader.clients:
                self.readers.pop(sub.run_id)
                reader.task.cancel()

    def invalidate(self, kind="retry"):
        for sub in self.clients:
            sub.close(kind)

    def logout(self, digest):
        for sub in self.clients:
            if sub.cookie == digest:
                sub.close()

    async def dispatch(self, msg):
        from app.api.v1.trainings import _run_json

        kind = msg["kind"]
        if kind == "logout":
            self.logout(msg["cookie"])
            return
        ident = msg["id"]
        if kind in ("users", "projects"):
            for sub in self.clients:
                if kind == "users" and sub.uid == ident:
                    sub.close()
                elif kind == "projects":
                    if sub.topic == "log" and sub.project_id == ident and not sub.admin:
                        if sub.uid not in msg["current"]:
                            sub.close()
                    elif sub.topic == "trainings" and (
                        sub.admin or sub.uid in msg["previous"] or sub.uid in msg["current"]
                    ):
                        sub.send(encode("resync"))
            return
        reader = self.readers.get(ident)
        if reader and kind in TERMINAL:
            if kind == "deleted":
                for sub in reader.clients:
                    sub.close("deleted")
            else:
                reader.finished = True
                reader.wake.set()
        if not any(c.topic == "trainings" for c in self.clients):
            return
        async with async_session_factory() as db:
            if kind == "deleted":
                project_id, owner = msg["project"], msg["owner"]
                data = encode(kind, id=ident)
            else:
                row = (await db.execute(
                    select(TrainingRun, User.username)
                    .outerjoin(User, User.id == TrainingRun.assignee_id)
                    .where(TrainingRun.id == ident)
                )).first()
                if not row:
                    return  # the delete notification follows
                run, assignee = row
                project_id, owner = run.project_id, run.owner_id
                data = encode(
                    kind, id=ident, run=_run_json(run, assignee_name=assignee),
                    version=run.updated_at.isoformat(),
                )
            audience = {owner}
            if project_id:
                project = await db.get(Project, project_id)
                if project:
                    audience.update((project.owner_id, project.assignee_id))
        for sub in self.clients:
            if sub.topic == "trainings" and (sub.admin or sub.uid in audience):
                sub.send(data)

    async def listen(self):
        url = make_url(settings.database_url).set(drivername="postgresql")
        while True:
            conn = None
            signals = asyncio.Queue(maxsize=512)

            def notify(_conn, _pid, _channel, payload, signals=signals):
                if signals.full():
                    self.invalidate()
                else:
                    signals.put_nowait(payload)

            try:
                conn = await asyncpg.connect(
                    url.render_as_string(hide_password=False), timeout=5, command_timeout=5
                )
                await conn.add_listener(CHANNEL, notify)
                conn.add_termination_listener(
                    lambda _, notify=notify: notify(None, None, None, None)
                )
                self.ready = True
                while True:
                    try:
                        raw = await asyncio.wait_for(signals.get(), 30)
                    except TimeoutError:
                        await conn.execute("SELECT 1")
                        continue
                    if raw is None or conn.is_closed():
                        break
                    msg = json.loads(raw)
                    if msg["kind"] in ("created", "cancelled", "finished", "failed"):
                        training.wakeup.set()
                    if self.clients:
                        await self.dispatch(msg)
            except Exception:
                logger.exception("SSE listener interrupted")
            finally:
                self.ready = False
                self.invalidate()
                if conn:
                    with suppress(Exception):
                        await conn.close(timeout=3)
            await asyncio.sleep(2)


hub = Hub()


def fingerprint(token):
    return hashlib.sha256(token.encode()).hexdigest()


async def disconnect_cookie(token):
    digest = fingerprint(token)
    hub.logout(digest)
    try:
        async with async_session_factory() as db:
            await db.execute(
                text("SELECT pg_notify('aihub_events', :msg)"),
                {"msg": encode("logout", cookie=digest).decode()},
            )
            await db.commit()
    except Exception:
        logger.exception("Could not relay stream logout")
