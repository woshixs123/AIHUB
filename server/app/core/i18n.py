"""API 消息本地化（对应 docs/i18n-plan.md §4.8）。

契约不变：错误仍是 `{"detail": "..."}`，前端只展示字符串，因此后端只需要
「按请求语言挑一份译文」——不引 gettext/Babel，也不需要 .po 工作流。

语言来源优先级：

1. `X-Locale` 请求头（前端 axios / fetch 拦截器注入，值就是 `zh` / `en`）
2. `Accept-Language`（没有前端注入时的兜底，例如直接 curl）
3. 默认 `zh`

为什么优先 X-Locale：浏览器会自动给 Accept-Language 填系统语言，而本项目的语言
选择是站内偏好（`localStorage['aihub-language']`），Accept-Language 会把它覆盖掉。
X-Locale 是我们自己的头，不会被浏览器改写。
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable, Mapping
from contextvars import ContextVar
from typing import Any

from fastapi import HTTPException

from app.locales.messages import DEFAULT_LOCALE, LOCALES, MESSAGES

logger = logging.getLogger(__name__)

# 请求级语言：由 LocaleMiddleware 写入，纯 ASGI 实现，不依赖 BaseHTTPMiddleware，
# 因此不需要在子 task 之间传上下文（也就不会有 ContextVar 复制不到的坑）。
_locale: ContextVar[str] = ContextVar("aihub_locale", default=DEFAULT_LOCALE)

_TAG = re.compile(r"^[a-z]{2}")
_SUPPORTED = frozenset(LOCALES)


def normalize_locale(value: str | None) -> str | None:
    """把 `zh-CN` / `en-US,en;q=0.9` 这类标签收敛成 `zh` / `en`；不认识的返回 None。"""
    if not value:
        return None
    for part in value.split(","):
        tag = part.split(";")[0].strip().lower()
        if not tag:
            continue
        match = _TAG.match(tag)
        if match and match.group(0) in _SUPPORTED:
            return match.group(0)
    return None


def get_locale() -> str:
    return _locale.get()


def set_locale(locale: str) -> Any:
    """返回 token，供 LocaleMiddleware 在请求结束时 reset（避免污染线程复用）。"""
    return _locale.set(locale if locale in _SUPPORTED else DEFAULT_LOCALE)


def reset_locale(token: Any) -> None:
    _locale.reset(token)


def _headers_get(headers: Iterable[tuple[bytes, bytes]] | Mapping[str, str], name: str) -> str | None:
    if isinstance(headers, Mapping):
        for key, value in headers.items():
            if key.lower() == name:
                return str(value)
        return None
    wanted = name.encode("latin-1")
    for key, value in headers:
        if key.lower() == wanted:
            return value.decode("latin-1")
    return None


def resolve_locale(headers: Iterable[tuple[bytes, bytes]] | Mapping[str, str] | None) -> str:
    """从请求头解析语言。headers 支持 ASGI 的 [(bytes, bytes)] 与普通 dict。"""
    if not headers:
        return DEFAULT_LOCALE
    return (
        normalize_locale(_headers_get(headers, "x-locale"))
        or normalize_locale(_headers_get(headers, "accept-language"))
        or DEFAULT_LOCALE
    )


class LocaleMiddleware:
    """纯 ASGI 中间件：把当前请求的语言写进 ContextVar。

    只处理 http scope；websocket / lifespan 直通（本服务不提供 websocket）。
    """

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        token = set_locale(resolve_locale(scope.get("headers")))
        try:
            await self.app(scope, receive, send)
        finally:
            reset_locale(token)


def _format(template: str, params: Mapping[str, Any]) -> str:
    if not params:
        return template
    try:
        return template.format(**params)
    except (KeyError, IndexError, ValueError):
        # 占位符对不上时不要吞掉整条消息（宁可露出未替换的 {x}，也不要 500）
        logger.warning("消息占位符不匹配：%s / %s", template, sorted(params))
        return template


def translate(key: str, locale: str | None = None, **params: Any) -> str:
    """取一条译文。key 不存在时原样返回 key（便于发现漏写），并在日志里 warn。"""
    entry = MESSAGES.get(key)
    if entry is None:
        logger.warning("缺少后端消息条目：%s", key)
        return key
    loc = locale if locale in _SUPPORTED else get_locale()
    text = entry.get(loc) or entry.get(DEFAULT_LOCALE) or key
    return _format(text, params)


def api_error(
    status_code: int,
    key: str,
    *,
    headers: dict[str, str] | None = None,
    **params: Any,
) -> HTTPException:
    """构造一个按当前请求语言翻译好的 HTTPException。

    用法：`raise api_error(status.HTTP_404_NOT_FOUND, "task.not_found")`
    代替原来的 `raise HTTPException(404, "任务不存在")`。
    """
    return HTTPException(status_code, translate(key, **params), headers=headers)


def api_error_from(status_code: int, exc: BaseException, *, headers: dict[str, str] | None = None) -> HTTPException:
    """服务层异常 → HTTP 错误。

    - `LocalizedError`（本项目的业务异常）：用 key + 参数重新取当前语言译文
    - 其它异常（pydantic ValidationError、OSError、第三方库）：保留 str(exc)，
      这类文本本来就没有中文，也没什么可翻译的
    """
    if isinstance(exc, LocalizedError):
        return HTTPException(status_code, translate(exc.key, **exc.params), headers=headers)
    return HTTPException(status_code, str(exc), headers=headers)


class LocalizedError(Exception):
    """服务层异常基类：携带 key + 参数，由 API 层用 api_error() 翻译。

    `str(exc)` 仍返回**当前语言**的译文（默认 zh），这样服务层内部日志、
    既有 `str(exc)` 打日志的地方观感不变；跨语言边界时 API 层改用
    `exc.key` / `exc.params` 重新取译文。
    """

    key = "common.error"

    def __init__(self, key: str | None = None, **params: Any) -> None:
        self.key = key or type(self).key
        self.params = params
        super().__init__(translate(self.key, **self.params))


def label_of(label: Any, locale: str | None = None) -> str:
    """取双语标签（配置项 SCHEMA 的 label 改成 {zh, en} 后用）。

    兼容旧的纯字符串 label（老代码/自定义 SCHEMA 仍可直接写字符串）。
    """
    if isinstance(label, Mapping):
        loc = locale if locale in _SUPPORTED else get_locale()
        return str(label.get(loc) or label.get(DEFAULT_LOCALE) or "")
    return str(label)
