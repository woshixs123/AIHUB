"""Run only against an empty disposable benchmark database with migrations applied."""

import asyncio
import tempfile
import time
from pathlib import Path

import httpx
import psutil
from fastapi import FastAPI
from sqlalchemy import event, text

from app.api.deps import get_current_user
from app.api.v1 import annotations, projects, trainings
from app.core.config import settings
from app.db.base import engine
from app.models import User


async def main():
    if not settings.database_url.endswith("/bench") or engine.url.host != "127.0.0.1":
        raise RuntimeError("Use a disposable local database named bench")
    async with engine.begin() as db:
        if not await db.scalar(text("select count(*) from projects")):
            for sql in [
                "insert into projects(name) select 'p'||i from generate_series(1,70) i",
                "insert into tasks(project_id,name,size) select id,name,3000 from projects",
                "insert into jobs(task_id,start_frame,stop_frame) select id,0,2999 from tasks",
                """insert into assets(task_id,frame,name,rel_path,sha256)
                select id,i,i||'.jpg','images/'||id||'/'||i||'.jpg',md5(id||':'||i)||md5(i::text)
                from tasks cross join generate_series(0,2999) i""",
                """insert into training_runs(project_id,name,status,weights_ref)
                select id, name||i, 'finished','x.pt' from projects cross join generate_series(1,5) i""",
            ]:
                await db.execute(text(sql))
        job_ids = (await db.scalars(text("select id from jobs order by id limit 10"))).all()
        run = await db.scalar(text("select max(id) from training_runs"))
    app = FastAPI()
    for router in (annotations.router, trainings.router, projects.router):
        app.include_router(router)

    async def admin():
        return User(id=1, username="benchmark", role="superuser")

    app.dependency_overrides[get_current_user] = admin
    queries = 0

    @event.listens_for(engine.sync_engine, "before_cursor_execute")
    def sql(*_):
        nonlocal queries
        queries += 1

    with tempfile.TemporaryDirectory() as tmp:
        settings.training_root = tmp
        log = Path(tmp) / f"run_{run}" / "train.log"
        log.parent.mkdir()
        with log.open("wb") as f:
            block = (b"x" * 127 + b"\n") * 8192
            for _ in range(100):
                f.write(block)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:

            async def sample(i, path):
                t = time.perf_counter()
                res = await (
                    client.put(
                        f"/jobs/{job_ids[i]}/annotations",
                        json={"shapes": [], "tracks": [], "tags": []},
                    )
                    if path == "save"
                    else client.get(path)
                )
                assert res.status_code == 200, (res.status_code, res.text[:200])
                return (time.perf_counter() - t) * 1000

            async def monitor():
                while True:
                    t = time.perf_counter()
                    await asyncio.sleep(0.01)
                    lag.append((time.perf_counter() - t - 0.01) * 1000)
                    rss.append(proc.memory_info().rss)

            proc = psutil.Process()
            await asyncio.gather(*(sample(i, "/projects") for i in range(10)))
            for path in ["/trainings", "/projects", "save", f"/trainings/{run}/log"]:
                queries = 0
                lag, rss = [], []
                mon = asyncio.create_task(monitor())
                io = proc.io_counters()
                cpu = proc.cpu_times()
                durations = []
                for _ in range(2):
                    durations.extend(await asyncio.gather(*(sample(i, path) for i in range(10))))
                await asyncio.sleep(0.02)
                mon.cancel()
                after = proc.cpu_times()
                print(
                    path,
                    dict(
                        p95_ms=round(sorted(durations)[18], 1),
                        queries=queries,
                        max_lag_ms=round(max(lag), 1),
                        rss_mb=max(rss) // 1048576,
                        cpu_s=round(after.user + after.system - cpu.user - cpu.system, 2),
                        read_bytes=proc.io_counters().read_bytes - io.read_bytes,
                        write_bytes=proc.io_counters().write_bytes - io.write_bytes,
                    ),
                    flush=True,
                )
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
