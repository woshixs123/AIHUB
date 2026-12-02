"""API 冒烟测试：注册 → 登录 → 项目/任务/标签 → 清理。

用法：uv run python scripts/smoke_test.py
针对真实 aihub_dev 库运行，全部在单个事件循环内完成（与 uvicorn 一致），结束后清理测试数据。
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx
from sqlalchemy import delete

from app.db.base import async_session_factory, engine
from app.main import app
from app.models import Project, User

USERNAME = "__smoke_test_user__"


async def run() -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r = await client.post(
            "/api/auth/register", json={"username": USERNAME, "password": "secret123"}
        )
        assert r.status_code == 201, f"register failed: {r.text}"
        token = r.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        print("[ok] register")

        r = await client.post(
            "/api/auth/login", json={"username": USERNAME, "password": "secret123"}
        )
        assert r.status_code == 200, f"login failed: {r.text}"
        print("[ok] login")

        r = await client.get("/api/auth/me", headers=headers)
        assert r.status_code == 200 and r.json()["username"] == USERNAME
        print("[ok] me")

        r = await client.post("/api/projects", json={"name": "冒烟项目"}, headers=headers)
        assert r.status_code == 201, f"create project failed: {r.text}"
        pid = r.json()["id"]
        print("[ok] create project id=", pid)

        r = await client.get("/api/projects", headers=headers)
        assert r.status_code == 200 and any(p["id"] == pid for p in r.json())
        print("[ok] list projects")

        r = await client.post(
            "/api/tasks", json={"project_id": pid, "name": "冒烟任务"}, headers=headers
        )
        assert r.status_code == 201, f"create task failed: {r.text}"
        tid = r.json()["id"]
        print("[ok] create task id=", tid)

        r = await client.get(f"/api/tasks?project_id={pid}", headers=headers)
        assert r.status_code == 200 and any(t["id"] == tid for t in r.json())
        print("[ok] list tasks")

        r = await client.post(
            "/api/labels",
            json={"project_id": pid, "name": "cat", "color": "#ff0000"},
            headers=headers,
        )
        assert r.status_code == 201, f"create label failed: {r.text}"
        print("[ok] create label")

        r = await client.get(f"/api/labels?project_id={pid}", headers=headers)
        assert r.status_code == 200 and len(r.json()) == 1
        print("[ok] list labels")

        r = await client.delete(f"/api/projects/{pid}", headers=headers)
        assert r.status_code == 204, f"delete project failed: {r.text}"
        print("[ok] delete project")

    # 清理：删除残留（项目已删，此处兜底删测试用户）
    async with async_session_factory() as session:
        await session.execute(delete(Project).where(Project.name == "冒烟项目"))
        await session.execute(delete(User).where(User.username == USERNAME))
        await session.commit()
    await engine.dispose()
    print("[ok] cleanup")


if __name__ == "__main__":
    asyncio.run(run())
    print("SMOKE TEST PASSED")
