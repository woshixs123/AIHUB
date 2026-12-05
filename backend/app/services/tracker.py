"""跟踪器（对齐 CVAT 的 tracker serverless 函数）。

CVAT 把 tracker 做成一种 serverless 函数（`FunctionKind.TRACKER`），协议是：

    初始化  {image, shapes}          -> {shapes, states}
    继续跟  {image, states}          -> {shapes, states}

关键点是 `states`：跟踪器的内部状态**不放在前端**，而是由服务端签名后下发
（上游用 `TimestampSigner(salt="cvat-tracker-state:<id>")` + `TRACKER_STATE_MAX_AGE`），
前端原样回传，服务端验签后才认。这样状态既不可伪造也不会过期后还被复用。
（见 cvat/apps/lambda_manager/views.py:531 起的 tracker 分支）

AIHUB 的差异：上游 tracker 是一个外部模型（NanoTrack 等），这里用 OpenCV 自带的
MIL 跟踪器，CPU 即可跑、不需要额外权重。状态存在进程内字典里，token 用 HMAC 签名。
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time

import cv2
import numpy as np

from app.core.config import settings

STATE_MAX_AGE = 300  # 秒，对齐上游 TRACKER_STATE_MAX_AGE 的量级
MAX_TRACKERS = 256  # 进程内最多同时保留的跟踪器（超出按最早过期淘汰）


class TrackerError(Exception):
    """跟踪失败（目标跟丢、状态失效等），由调用方转成 400。"""


_LOCK = threading.Lock()
# token id -> (cv2 tracker, 上一次的框, 过期时间)
_TRACKERS: dict[str, tuple[object, tuple[float, float, float, float], float]] = {}


def _imread(path: str) -> np.ndarray | None:
    # 与 sam.py 同一套读图方式：np.fromfile 能绕开 Windows 非 ASCII 路径
    data = np.fromfile(path, dtype=np.uint8)
    return cv2.imdecode(data, cv2.IMREAD_COLOR) if data.size else None


def _sign(tid: str, issued: int) -> str:
    message = f"{tid}:{issued}".encode()
    return hmac.new(settings.jwt_secret.encode(), message, hashlib.sha256).hexdigest()[:32]


def _issue_state(tid: str) -> str:
    issued = int(time.time())
    return f"{tid}.{issued}.{_sign(tid, issued)}"


def _parse_state(state: str) -> str:
    """验签并返回 token id；过期或伪造一律按失效处理。"""
    try:
        tid, issued, signature = state.split(".")
        issued_at = int(issued)
    except (AttributeError, ValueError) as exc:
        raise TrackerError("跟踪状态格式不正确，请重新初始化跟踪") from exc

    if not hmac.compare_digest(signature, _sign(tid, issued_at)):
        raise TrackerError("跟踪状态校验失败，请重新初始化跟踪")
    if time.time() - issued_at > STATE_MAX_AGE:
        raise TrackerError("跟踪状态已过期，请重新初始化跟踪")
    return tid


def _register(tracker: object, box: tuple[float, float, float, float]) -> str:
    """登记一个跟踪器实例，返回可下发给前端的 state。"""
    tid = secrets.token_hex(8)
    now = time.time()
    with _LOCK:
        expired = [key for key, (_, _, deadline) in _TRACKERS.items() if deadline <= now]
        for key in expired:
            _TRACKERS.pop(key, None)
        while len(_TRACKERS) >= MAX_TRACKERS:
            _TRACKERS.pop(min(_TRACKERS, key=lambda k: _TRACKERS[k][2]))
        _TRACKERS[tid] = (tracker, box, now + STATE_MAX_AGE)
    return _issue_state(tid)


def _lookup(tid: str) -> tuple[object, tuple[float, float, float, float]]:
    with _LOCK:
        entry = _TRACKERS.get(tid)
        if entry is None:
            raise TrackerError("跟踪会话已不存在（后端重启或超时），请重新初始化跟踪")
        tracker, box, deadline = entry
        if deadline <= time.time():
            _TRACKERS.pop(tid, None)
            raise TrackerError("跟踪状态已过期，请重新初始化跟踪")
    return tracker, box


def _touch(tid: str, box: tuple[float, float, float, float]) -> str:
    """续期：沿用同一个 token，只刷新时间与最后一次的框。"""
    with _LOCK:
        entry = _TRACKERS.get(tid)
        if entry is None:
            raise TrackerError("跟踪会话已不存在，请重新初始化跟踪")
        tracker = entry[0]
        _TRACKERS[tid] = (tracker, box, time.time() + STATE_MAX_AGE)
    return _issue_state(tid)


def _to_box(shape: dict, width: int, height: int) -> tuple[float, float, float, float]:
    """把前端传的 {type, points} 折算成 OpenCV 需要的 (x, y, w, h)。"""
    points = shape.get("points") if isinstance(shape, dict) else None
    if not isinstance(points, list) or len(points) < 4 or len(points) % 2:
        raise TrackerError("跟踪只支持矩形框（points 必须是偶数个坐标）")

    xs = [float(value) for value in points[0::2]]
    ys = [float(value) for value in points[1::2]]
    x1, x2 = max(0.0, min(xs)), min(float(width - 1), max(xs))
    y1, y2 = max(0.0, min(ys)), min(float(height - 1), max(ys))
    if x2 - x1 < 2 or y2 - y1 < 2:
        raise TrackerError("目标框太小，无法初始化跟踪")
    return x1, y1, x2 - x1, y2 - y1


def _box_shape(box: tuple[float, float, float, float]) -> dict:
    x, y, w, h = box
    return {"type": "rectangle", "points": [x, y, x + w, y + h]}


def init_tracking(image_path: str, shapes: list[dict]) -> tuple[list[dict], list[str]]:
    """初始化跟踪：给定首帧的框，为每个目标建一个跟踪器。"""
    if not shapes:
        raise TrackerError("没有要跟踪的目标")

    image = _imread(image_path)
    if image is None:
        raise TrackerError("读取当前帧图片失败")
    height, width = image.shape[:2]

    boxes = [_to_box(shape, width, height) for shape in shapes]
    created: list[tuple[object, tuple[float, float, float, float]]] = []
    for box in boxes:
        tracker = cv2.TrackerMIL_create()
        try:
            # OpenCV 5 的 init() 返回 None（4.x 里返回 bool），失败只会抛 cv2.error，
            # 所以这里不能判断返回值，只能靠异常
            tracker.init(image, tuple(int(round(value)) for value in box))
        except cv2.error as exc:
            raise TrackerError(f"跟踪器初始化失败：{exc}") from exc
        created.append((tracker, box))

    states = [_register(tracker, box) for tracker, box in created]
    return [_box_shape(box) for box in boxes], states


def track(image_path: str, states: list[str]) -> tuple[list[dict], list[str]]:
    """逐帧跟踪：每个 state 对应一个目标，返回等长的框与新 state。"""
    if not states:
        raise TrackerError("没有正在跟踪的目标")

    image = _imread(image_path)
    if image is None:
        raise TrackerError("读取当前帧图片失败")

    shapes: list[dict] = []
    renewed: list[str] = []
    for index, state in enumerate(states):
        tid = _parse_state(state)
        tracker, last_box = _lookup(tid)
        try:
            ok, raw = tracker.update(image)
        except cv2.error as exc:
            raise TrackerError(f"第 {index + 1} 个目标跟踪失败：{exc}") from exc
        if not ok:
            raise TrackerError(f"第 {index + 1} 个目标跟丢了，请重新框选后初始化")
        box = (float(raw[0]), float(raw[1]), float(raw[2]), float(raw[3]))
        shapes.append(_box_shape(box))
        renewed.append(_touch(tid, box))
    return shapes, renewed


def forget_all() -> None:
    with _LOCK:
        _TRACKERS.clear()
