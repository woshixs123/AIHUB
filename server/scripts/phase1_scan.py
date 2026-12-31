"""Exercise the production scanner against benchmark SHA rows, without touching user files."""

import asyncio
import hashlib
from unittest.mock import patch

from sqlalchemy import text

from app.db.base import async_session_factory, engine
from app.services import maintenance


async def main():
    if engine.url.host != "127.0.0.1" or engine.url.database != "bench":
        raise ValueError("Run only in a disposable local bench database")
    async with async_session_factory() as db:
        assert await db.scalar(text("select count(*) from assets")) == 210000
        await db.execute(
            text(
                "insert into cleanup_schedule(name,next_run) values ('image_scan',now()) on conflict do nothing"
            )
        )
        await db.commit()
        keys = sorted(
            (
                hashlib.md5(f"{task}:{i}".encode(), usedforsecurity=False).hexdigest()
                + hashlib.md5(str(i).encode(), usedforsecurity=False).hexdigest()
            )
            for task in range(1, 71)
            for i in range(3000)
        )
        pairs = [(f"images/{sha[:2]}/{sha}.jpg", sha) for sha in keys]

        def generated(cursor):
            pos = (
                0 if cursor is None else next(i + 1 for i, x in enumerate(pairs) if x[0] == cursor)
            )
            for i in range(pos, len(pairs), 500):
                yield pairs[i : i + 500]

        original = maintenance.reclaim._collect_referenced

        async def start_training(session, shas):
            result = await original(session, shas)
            await session.execute(
                text("insert into training_runs(name,status) values ('pause-test','running')")
            )
            return result

        with patch.object(maintenance, "batches", generated):
            with patch.object(maintenance.reclaim, "_collect_referenced", start_training):
                assert await maintenance.scan(db, None) == (500, True)
            resume = await db.scalar(
                text("select cursor_key from cleanup_schedule where name='image_scan'")
            )
            assert resume == pairs[499][0]
            await db.execute(text("delete from training_runs where name='pause-test'"))
            await db.commit()
            assert await maintenance.scan(db, resume) == (209500, False)
            assert (
                await db.scalar(text("select count(*) from cleanup_work where kind='image'")) == 0
            )
        print("210000 references, 420 batches, pause/resume OK")
        await db.execute(
            text("""insert into requests(action,target_type,target_id,status,ended_at)
            select 'export','project',1,'finished',now()-i*interval '1 second' from generate_series(1,90000)i""")
        )
        await db.execute(text("analyze requests"))
        for line in await db.scalars(
            text("""explain select id from requests where action='export'
             and status='finished' and ended_at<=now()-interval '24 hours' order by ended_at limit 1000""")
        ):
            print(line)
        await db.rollback()
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
