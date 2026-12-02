"""创建超级管理员账号（部署必需，首个账号为 superuser）。

用法：
  uv run python scripts/create_admin.py [username] [password]
默认：admin / admin123456（生产请务必修改）
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select

from app.core.security import hash_password
from app.db.base import async_session_factory, engine
from app.models import User


async def create_admin(username: str, password: str) -> None:
    async with async_session_factory() as session:
        exists = await session.scalar(select(User).where(User.username == username))
        if exists is not None:
            print(f"用户 {username} 已存在，跳过")
            return
        session.add(
            User(
                username=username,
                password_hash=hash_password(password),
                role="superuser",
                is_active=True,
            )
        )
        await session.commit()
        print(f"已创建超级管理员 {username}")
    await engine.dispose()


if __name__ == "__main__":
    name = sys.argv[1] if len(sys.argv) > 1 else "admin"
    pwd = sys.argv[2] if len(sys.argv) > 2 else "admin123456"
    asyncio.run(create_admin(name, pwd))
