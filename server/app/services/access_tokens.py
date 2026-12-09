"""个人访问令牌（PAT）的存储与校验。

上游：``cvat/apps/access_tokens/``（基于 ``djangorestframework-api-key`` 的
``AccessToken`` 模型 + ``AccessTokenAuthentication``）。

与上游的对应关系与本项目的取舍：

- 令牌形态：上游用 ``rest_framework_api_key`` 的 ``{prefix}.{key}``，本项目固定
  ``aihub_pat_`` + 40 位十六进制。前缀是**协议标识**，让 deps 一眼分出「这是一条 PAT」
  还是 JWT，不必先解 JWT 再退化尝试。
- 只存哈希：库里存 sha256 十六进制（``hashed_key``），明文只在创建响应里出现一次。
  上游同样只存 ``hashed_key``。
- 常量时间比较：先按哈希查行（索引），再用 ``hmac.compare_digest`` 复核一次。
  按哈希查找本身已经避免了「按明文比较」，复核是为了让比较过程与内容无关。
- 前缀展示：``prefix`` 列存 ``aihub_pat_`` + 前 8 个字符，供界面区分令牌
  （上游把 ``prefix`` 放在 admin 的 search_fields 里，用途相同）。
- ``read_only`` 默认 True（上游 ``read_only = models.BooleanField(default=True)``）。
- ``last_used_date`` 有写入节流，间隔由 ``settings.access_token_last_use_interval_seconds``
  决定（上游默认 2 小时，本项目 1 分钟）。
- 过期即失效：``expiry_date`` 为空表示永不过期（同上游）。
- 上游的「长期不用自动作废」（ACCESS_TOKEN_STALE_PERIOD，默认半年）本项目**不实现**：
  没有定时任务来清理，做了只会留下误导性的字段语义。
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models import AccessToken

# 协议前缀：deps 靠它区分 PAT 与 JWT（JWT 是三段 base64url，永远不会以此开头）
PAT_PREFIX = "aihub_pat_"
# 明文里的随机部分长度（hex 字符数）。20 字节 = 160 bit，足够
_PAT_RANDOM_BYTES = 20
# 展示用前缀长度：PAT_PREFIX + 前 8 个十六进制字符
_DISPLAY_PREFIX_LEN = len(PAT_PREFIX) + 8


def looks_like_pat(raw: str) -> bool:
    """是否为 PAT 形态（不查库，纯格式判断）。"""
    return raw.startswith(PAT_PREFIX)


def hash_token(raw: str) -> str:
    """PAT 的存储形态：sha256 十六进制。

    不加盐、不做慢哈希：令牌本身是 160 bit 的随机串（不是低熵口令），
    慢哈希在这里只增加每次请求的开销，不增加安全性。
    """
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def generate_token() -> tuple[str, str, str]:
    """生成新令牌，返回 ``(明文, 展示前缀, 哈希)``。明文只应出现在创建响应里。"""
    raw = f"{PAT_PREFIX}{secrets.token_hex(_PAT_RANDOM_BYTES)}"
    return raw, raw[:_DISPLAY_PREFIX_LEN], hash_token(raw)


def is_expired(token: AccessToken, now: datetime | None = None) -> bool:
    """是否已过期。``expiry_date`` 为空表示永不过期。"""
    if token.expiry_date is None:
        return False
    return token.expiry_date <= (now or datetime.now(UTC))


async def find_by_raw(db: AsyncSession, raw: str) -> AccessToken | None:
    """按明文找出令牌行。

    两段式：先用哈希走索引查（避免逐行比较），再用 ``compare_digest`` 复核，
    保证「内容比较」这一步是常量时间的。
    """
    digest = hash_token(raw)
    token = await db.scalar(
        select(AccessToken)
        .where(AccessToken.hashed_key == digest)
        .execution_options(populate_existing=True)
    )
    if token is None:
        return None
    if not hmac.compare_digest(token.hashed_key, digest):
        return None
    return token


async def touch(db: AsyncSession, token: AccessToken) -> None:
    """按节流间隔更新 ``last_used_date``。

    返回前会 commit：这是鉴权路径上的独立小写入，不该被业务事务的回滚牵连；
    上游 ``AccessToken.update_last_use()`` 同样是立刻落库。
    """
    now = datetime.now(UTC)
    interval = settings.access_token_last_use_interval_seconds
    if token.last_used_date is not None:
        if now < token.last_used_date + timedelta(seconds=interval):
            return
    # 条件更新：只有 last_used_date 还是读到的那个值时才写，
    # 并发请求不会互相覆盖（上游 update_last_use 用同样的 CAS 写法）
    await db.execute(
        AccessToken.__table__.update()
        .where(AccessToken.id == token.id, AccessToken.last_used_date == token.last_used_date)
        .values(last_used_date=now)
    )
    await db.commit()
    token.last_used_date = now


async def count_usable(db: AsyncSession, owner_id: int) -> int:
    """该用户当前「可用」的令牌数（未过期），用于上限判断。"""
    now = datetime.now(UTC)
    total = await db.scalar(
        select(func.count())
        .select_from(AccessToken)
        .where(
            AccessToken.owner_id == owner_id,
            (AccessToken.expiry_date.is_(None)) | (AccessToken.expiry_date > now),
        )
    )
    return int(total or 0)


def usable_stmt():
    """列表查询的过滤条件：隐藏已过期令牌（对齐上游 ``get_usable_keys()``）。"""
    now = datetime.now(UTC)
    return (AccessToken.expiry_date.is_(None)) | (AccessToken.expiry_date > now)
