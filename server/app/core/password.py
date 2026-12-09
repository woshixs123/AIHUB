"""密码强度校验（运行时取值）。

CVAT 用 ``AUTH_PASSWORD_VALIDATORS``（settings/base.py:473）挂了五个校验器：
UserAttributeSimilarity / MinimumLength(8) / CommonPassword / NumericPassword /
MaximumLength。AIHUB 目前只把其中两条做成可配置 + 运行时执行：

- MinimumLength：长度由管理后台的 ``password_min_length`` 决定
- NumericPassword：拒绝纯数字

UserAttributeSimilarity 与 CommonPassword 需要词表/相似度算法，留到 P1 再做，
避免这里出现半套实现让人误以为全都有。
"""

from __future__ import annotations

from app.core.i18n import LocalizedError

MAX_LENGTH = 128


def validate_password(password: str, min_length: int) -> None:
    """不符合规则时抛 LocalizedError（调用方转 400）。

    改造前抛 ValueError；现在统一成业务异常，接口层用 api_error_from 按请求语言翻译。
    """
    if len(password) < min_length:
        raise LocalizedError("password.too_short", min_length=min_length)
    if len(password) > MAX_LENGTH:
        raise LocalizedError("password.too_long", max_length=MAX_LENGTH)
    if password.isdigit():
        raise LocalizedError("password.all_digits")
