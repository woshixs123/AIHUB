"""Cookie-authenticated SSE. No request-scoped session survives a yield."""

import asyncio
import time
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

from app.api.deps import COOKIE_NAME, get_current_user
from app.api.v1 import admin, trainings
from app.core.security import decode_token
from app.db.base import async_session_factory
from app.services.streams import Subscription, encode, fingerprint, hub
from app.services.system_monitor import monitor

router = APIRouter(tags=["streams"])


async def authorize(request, topic, run_id, initial=False):
    async with async_session_factory() as db:
        user = await get_current_user(request, None, db)
        if topic == "system" and user.role != "superuser":
            raise HTTPException(403)
        snapshot = None
        project_id = None
        finished = False
        if topic == "trainings" and initial:
            snapshot = await trainings.active_trainings(db, user)
        if run_id is not None:
            run = await trainings._get_visible_run(db, user, run_id)
            project_id = run.project_id
            finished = run.status in ("failed", "finished")
        return user.id, user.role == "superuser", finished, snapshot, project_id


def frame(prefix, sequence, data):
    return f"id: {prefix}-{sequence}\ndata: ".encode() + data + b"\n\n"


async def open_stream(request, topic, run_id=None):
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        raise HTTPException(401)
    try:
        claims = decode_token(token)
        expires = int(claims["exp"])
        if claims.get("scope"):
            raise ValueError
    except Exception as error:
        raise HTTPException(401) from error
    uid, is_admin, _, _, project_id = await authorize(request, topic, run_id)
    if not hub.ready:
        raise HTTPException(503)
    sub = Subscription(topic, uid, is_admin, fingerprint(token), run_id)

    sub.project_id = project_id

    async def events():
        prefix = uuid4().hex
        seq = 0
        try:
            hub.subscribe(sub)
            # Register before reading the initial snapshot so a commit cannot
            # fall into the gap between the snapshot and the subscription.
            check_uid, check_admin, finished, snapshot, sub.project_id = await authorize(
                request, topic, run_id, True
            )
            if (check_uid, check_admin) != (uid, is_admin) or sub.closed or not hub.ready:
                return
            if finished:
                reader = hub.readers[run_id]
                reader.finished = True
                reader.wake.set()
            yield frame(prefix, seq, encode("snapshot", user_id=uid, snapshot=snapshot))
            clock = time.monotonic
            check_at = heartbeat = clock() + 15
            sample_at = clock() if topic == "system" else float("inf")
            while True:
                now = clock()
                if time.time() >= expires:
                    sub.close()
                if now >= check_at and not sub.closed:
                    current, admin_role, _, _, sub.project_id = await authorize(
                        request, topic, run_id
                    )
                    if (current, admin_role) != (uid, is_admin):
                        sub.close()
                    check_at = now + 15
                if sub.closed:
                    yield frame(prefix, seq + 1, await sub.receive())
                    return
                if now >= heartbeat:
                    yield b": heartbeat\n\n"
                    heartbeat = now + 15
                if now >= sample_at:
                    seq += 1
                    yield frame(
                        prefix,
                        seq,
                        encode(
                            "system", metrics=monitor.snapshot(), tasks=admin._background_tasks()
                        ),
                    )
                    sample_at = now + 2
                timeout = min(min(check_at, heartbeat, sample_at) - clock(), expires - time.time())
                try:
                    data = await asyncio.wait_for(sub.receive(), max(0.001, timeout))
                except TimeoutError:
                    continue
                if time.time() >= expires:
                    yield frame(prefix, seq + 1, encode("revoked"))
                    return
                seq += 1
                yield frame(prefix, seq, data)
                if sub.closed or data == encode("end"):
                    return
        except HTTPException:
            yield frame(prefix, seq + 1, encode("revoked"))
        finally:
            hub.remove(sub)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "private, no-cache, no-store, no-transform",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/stream/system")
async def system(request: Request):
    return await open_stream(request, "system")


@router.get("/stream/trainings")
async def trainings_stream(request: Request):
    return await open_stream(request, "trainings")


@router.get("/trainings/{run_id}/logs/stream")
async def log_stream(run_id: int, request: Request):
    return await open_stream(request, "log", run_id)
