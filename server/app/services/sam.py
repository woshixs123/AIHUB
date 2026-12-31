"""SAM2 交互式分割：CVAT interactor 契约的本地实现。

为什么不用 Nuclio 那套「服务端只编码、浏览器解码」：

- 本项目的后端就是存储的主人，前端请求里带着 `task + frame` 就够了，
  不必像 CVAT 那样把图片 base64 传上来（那一步动辄 5MB 以上）；
- SAM2 的图像特征是 image_embed + 两级 high_res_feats（约 16MB），
  不是 CVAT 那个给 SAM1 导出的 4MB 单张量，硬塞 decoder.onnx 是喂不进去的。

于是把编码和解码都放在服务端，只把「框/点 → mask RLE」这个结果回给前端：
编码每个 (task, frame) 只做一次并缓存，之后每次点击只跑解码器。
实测（RTX 4060 级显卡 + sam2.1_t）：编码约 26ms，解码约 9ms。

返回的 RLE 是 CVAT 的 mask 格式：`[...counts, left, top, right, bottom]`，
counts 是裁剪到包围盒之后、行优先的游程长度，前端的
`getContoursFromStateSync` 正是按这个顺序读的。
"""

from __future__ import annotations

import mmap
import os
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any

import numpy as np

from app.core.config import settings
from app.core.i18n import LocalizedError


def weights_key(weights: str) -> str:
    return os.path.normcase(os.path.abspath(weights))


def _map_features(value, transform):
    if isinstance(value, dict):
        return {k: _map_features(v, transform) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return type(value)(_map_features(v, transform) for v in value)
    return transform(value)


def _cpu_feature(tensor):
    # Windows 的普通堆可能长时间保留已释放的 4–8 MiB 分配。
    # 匿名映射没有磁盘文件，最后一个 Tensor 释放后由系统直接回收。
    source = tensor.detach()
    if os.name != "nt" or not source.numel():
        return source.cpu()
    import torch

    if not (source.is_contiguous() or (
        source.ndim == 4 and source.is_contiguous(memory_format=torch.channels_last)
    )):
        return source.cpu()
    buffer = mmap.mmap(-1, source.numel() * source.element_size())
    flat = torch.frombuffer(buffer, dtype=source.dtype)
    # 保留通道布局，避免回传后解码器切换计算路径。
    return flat.as_strided(source.shape, source.stride()).copy_(source)


@dataclass
class _Frame:
    features: Any
    shape: tuple[int, int]
    size: int
    last_used_at: float


class _FrameCache:
    """所有引擎共享一个进程预算。锁只保护 CPU 条目及计数。"""

    def __init__(self):
        self.frames: OrderedDict[tuple, _Frame] = OrderedDict()
        self.size = 0
        self.lock = threading.Lock()

    def _remove(self, key):
        self.size -= self.frames.pop(key).size

    def get(self, key):
        with self.lock:
            entry = self.frames.get(key)
            if entry is None:
                return None
            now = time.monotonic()
            if now - entry.last_used_at >= settings.sam_cache_ttl_seconds:
                self._remove(key)
                return None
            entry.last_used_at = now
            self.frames.move_to_end(key)
            return entry

    def put(self, key, features, shape):
        limit = settings.sam_cache_max_mib * 1024**2
        count = settings.sam_max_cached_frames
        if not limit or not count:
            return
        size = 0

        def measure(tensor):
            nonlocal size
            size += tensor.numel() * tensor.element_size()

        _map_features(features, measure)
        if size > limit:
            return
        # 复制期间不占缓存锁，避免其他引擎及后台清理等待 CUDA。
        cpu = _map_features(features, _cpu_feature)
        with self.lock:
            if key in self.frames:
                self._remove(key)
            while len(self.frames) >= count or self.size + size > limit:
                self._remove(next(iter(self.frames)))
            self.frames[key] = _Frame(cpu, shape, size, time.monotonic())
            self.size += size

    def expire(self):
        with self.lock:
            cutoff = time.monotonic() - settings.sam_cache_ttl_seconds
            removed = 0
            while self.frames:
                key = next(iter(self.frames))
                if self.frames[key].last_used_at > cutoff:
                    break
                self._remove(key)
                removed += 1
            return removed

    def forget(self, weights):
        with self.lock:
            for key in list(self.frames):
                if key[0] == weights:
                    self._remove(key)


_CACHE = _FrameCache()


def expire_frames() -> int:
    return _CACHE.expire()


class SamError(LocalizedError):
    """交互式分割的业务错误，接口层转 400。"""


@dataclass
class SegmentResult:
    rle: list[int]
    score: float
    width: int
    height: int


def _imread(path: str) -> np.ndarray | None:
    """读成 BGR；用 imdecode 绕开 Windows 上的中文路径问题。"""
    import cv2

    data = np.fromfile(path, dtype=np.uint8)
    if data.size == 0:
        return None
    return cv2.imdecode(data, cv2.IMREAD_COLOR)


def _encode_rle(mask: np.ndarray) -> list[int]:
    """行优先游程编码，和 cvat-core 的 rle2Mask 对得上（从 0 开始交替）。"""
    flat = mask.astype(np.int8).ravel()
    if flat.size == 0:
        return [0]
    # 每一段等值像素的起点 + 两端，相邻起点差就是游程长度
    changes = np.flatnonzero(np.diff(flat) != 0) + 1
    bounds = np.concatenate(([0], changes, [flat.size]))
    counts = np.diff(bounds).tolist()
    return ([0] + counts) if flat[0] else counts


def mask_to_cvat_rle(mask: np.ndarray) -> list[int]:
    """二值 mask → [counts..., left, top, right, bottom]；空 mask 给 [0,0,0,0,0]。"""
    rows = np.flatnonzero(mask.any(axis=1))
    if rows.size == 0:
        return [0, 0, 0, 0, 0]
    cols = np.flatnonzero(mask.any(axis=0))
    top, bottom = int(rows[0]), int(rows[-1])
    left, right = int(cols[0]), int(cols[-1])
    crop = mask[top : bottom + 1, left : right + 1]
    return _encode_rle(crop) + [left, top, right, bottom]


class _Engine:
    """一个权重文件对应一个引擎；模型常驻，帧特征 LRU。"""

    def __init__(self, weights: str) -> None:
        import torch
        from ultralytics import SAM

        from app.services.gpu import GpuUnavailable, require_cuda

        self.weights = weights
        self.torch = torch
        self.model = SAM(weights)
        # 强制 CUDA：本项目不做 CPU 兜底（见 app/services/gpu.py 的说明）。
        # 拿不到卡就抛 SamError，接口层转 400，而不是悄悄退回 CPU 让用户等 7 秒。
        try:
            self.device = require_cuda()
        except GpuUnavailable as exc:
            raise SamError(exc.key, **exc.params) from exc
        self.model.to(self.device)
        self.lock = threading.Lock()
        self.predictor = self._build_predictor()

    def _build_predictor(self):
        """用一张 64x64 的空图走一次 predict，把 predictor 建起来（约 0.2s）。"""
        dummy = np.zeros((64, 64, 3), dtype=np.uint8)
        with self.torch.inference_mode():
            self.model.predict(dummy, points=[[8, 8]], labels=[1], verbose=False)
        if self.model.predictor is None:  # 老版本可能不缓存 predictor
            raise SamError("sam.no_predictor")
        return self.model.predictor

    def _threshold(self) -> float:
        return float(getattr(self.model.model, "mask_threshold", 0.0))

    def segment(
        self,
        image_path: str,
        key: Any,
        *,
        points: np.ndarray | None,
        labels: np.ndarray | None,
        roi=None,
    ) -> SegmentResult:
        from app.services import roi as regions

        cache_key = (self.weights, key, roi)
        entry = _CACHE.get(cache_key)
        if entry is None:
            image = _imread(image_path)
            if image is None:
                raise SamError("sam.frame_unreadable")
            if roi is not None:
                image = regions.crop(image, roi)

        with self.lock, self.torch.inference_mode():
            try:
                if entry is None:
                    entry = _CACHE.get(cache_key)
                if entry is None:
                    self.predictor.set_image(image)
                    features = self.predictor.features
                    if features is None:
                        raise SamError("sam.encode_failed")
                    shape = tuple(map(int, image.shape[:2]))
                else:
                    features = _map_features(entry.features, lambda t: t.to(self.device))
                    shape = entry.shape
                binary, score = self._decode(features, shape, points, labels)
                if entry is None:
                    _CACHE.put(cache_key, features, shape)
                del features
            finally:
                self.predictor.reset_image()
                # setup_source 持有原始 ndarray，reset_image 只释放 im 和 features。
                self.predictor.dataset = None

        rle = mask_to_cvat_rle(binary) if binary is not None else [0, 0, 0, 0, 0]
        if roi is not None and rle != [0, 0, 0, 0, 0]:
            rle = regions.restore(rle, roi, mask=True)
        return SegmentResult(rle, score, shape[1], shape[0])

    def _decode(self, features, shape, points, labels):
        height, width = shape
        dst = tuple(int(v) for v in self.predictor.imgsz)  # (1024, 1024)

        if points is not None:
            # 框和点一律走点提示（框的两个角点是 label 2/3，和 SAM 约定一致），
            # 这样框 + 点可以共存；ultralytics 的 bboxes + points 组合会按维
            # 拼接失败，所以这里不让它去拼。
            points = points.copy()
            points[..., 0] = np.clip(points[..., 0], 0, width - 1)
            points[..., 1] = np.clip(points[..., 1], 0, height - 1)

        prompts = self.predictor._prepare_prompts(
            dst, (height, width), None, points, labels, None
        )
        masks, scores = self.predictor._inference_features(
            features, *prompts, multimask_output=False
        )

        if masks is None or len(masks) == 0:
            return None, 0.0

        # 低分辨率 logits（256x256）按 letterbox 比例还原到原图
        from ultralytics.utils import ops

        gain = min(dst[0] / height, dst[1] / width)
        ratio = (
            round(height * gain) * masks.shape[-2] / dst[0] / height,
            round(width * gain) * masks.shape[-1] / dst[1] / width,
        )
        scaled = ops.scale_masks(
            masks[None].float(), (height, width), (ratio, (0, 0)), padding=False
        )
        binary = (scaled[0, 0] > self._threshold()).cpu().numpy()
        score = float(scores[0]) if len(scores) else 0.0
        return binary, score


_ENGINES: dict[str, _Engine] = {}
_ENGINES_LOCK = threading.Lock()
_LOAD_LOCKS: dict[str, threading.Lock] = {}


def engine_for(weights: str) -> _Engine:
    path = weights_key(weights)
    with _ENGINES_LOCK:
        load_lock = _LOAD_LOCKS.setdefault(path, threading.Lock())
    with load_lock:
        with _ENGINES_LOCK:
            engine = _ENGINES.get(path)
        if engine is None:
            engine = _Engine(path)
            with _ENGINES_LOCK:
                if _LOAD_LOCKS.get(path) is load_lock:
                    _ENGINES[path] = engine
        return engine


def _as_array(values: Any, dtype=np.float32) -> np.ndarray | None:
    if not values:
        return None
    array = np.asarray(values, dtype=dtype)
    return array if array.size else None


def segment(
    weights: str,
    image_path: str,
    cache_key: Any,
    *,
    roi=None,
    obj_bbox: list | None = None,
    pos_points: list | None = None,
    neg_points: list | None = None,
) -> SegmentResult:
    """对外入口：把前端那份 {obj_bbox, pos_points, neg_points} 转成 SAM 提示。

    obj_bbox 是前端画框的两个角点 [[x1,y1],[x2,y2]]，顺序不定，这里归一化成
    两个对角点并把标签设成 2/3；正样本点 label=1、负样本 label=0（与 SAM 约定一致）。
    """
    coords: list[list[float]] = []
    label_values: list[float] = []

    boxes = _as_array(obj_bbox)
    if boxes is not None:
        flat = boxes.reshape(-1, 2)
        if len(flat) >= 2:
            xs, ys = flat[:, 0], flat[:, 1]
            coords.append([float(xs.min()), float(ys.min())])
            coords.append([float(xs.max()), float(ys.max())])
            label_values.extend([2.0, 3.0])

    pos = _as_array(pos_points)
    if pos is not None:
        flat = pos.reshape(-1, 2)
        coords.extend(flat.tolist())
        label_values.extend([1.0] * len(flat))

    neg = _as_array(neg_points)
    if neg is not None:
        flat = neg.reshape(-1, 2)
        coords.extend(flat.tolist())
        label_values.extend([0.0] * len(flat))

    if not coords:
        raise SamError("sam.no_prompt")

    points = np.asarray(coords, dtype=np.float32)[None]  # (1, K, 2)
    labels = np.asarray(label_values, dtype=np.float32)[None]  # (1, K)
    if roi is not None:
        roi = tuple(roi)
        points -= roi[:2]
        limits = np.subtract(roi[2:], roi[:2])
        if (not np.isfinite(points).all() or (points < 0).any() or (points > limits).any()
                or ((points >= limits) & (labels[..., None] < 2)).any()):
            raise SamError("sam.roi_prompt")
    return engine_for(weights).segment(
        image_path, cache_key, points=points, labels=labels, **({"roi": roi} if roi else {})
    )


def forget(weights: str) -> None:
    """模型被删掉时把常驻引擎和缓存一起扔掉。"""
    path = weights_key(weights)
    with _ENGINES_LOCK:
        _LOAD_LOCKS.pop(path, None)
        _ENGINES.pop(path, None)
    _CACHE.forget(path)
