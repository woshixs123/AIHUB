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

MAX_LENGTH = 128


def validate_password(password: str, min_length: int) -> None:
    """不符合规则时抛 ValueError（调用方转 400）。"""
    if len(password) < min_length:
        raise ValueError(f"密码至少 {min_length} 位")
    if len(password) > MAX_LENGTH:
        raise ValueError(f"密码不能超过 {MAX_LENGTH} 位")
    if password.isdigit():
        raise ValueError("密码不能全是数字")
