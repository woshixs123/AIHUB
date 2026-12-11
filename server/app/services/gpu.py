"""GPU 硬性要求：推理与训练只在 CUDA 上跑，不提供 CPU 兜底。

为什么不保留 fallback：CPU 路径不是「慢一点」，是量级差异——SAM2 单帧编码
7s 而不是 0.1s，YOLO 训练慢十几倍。表现出来是页面卡住、进度不动，而不是报错，
排查成本远高于直接失败。所以这里把「必须有卡」做成一道硬检查，调用方拿到
GpuUnavailable 后转成本模块自己的业务异常（SamError / InferenceError /
TrainingError），接口层再统一转 400，用户能看到明确原因。

对应上游：CVAT 的 serverless 模型靠 Nuclio 的 `CUDA_VISIBLE_DEVICES` 决定跑在
哪，部署时可以选 CPU/GPU 两套函数；本项目没有多实例调度，"这台机器有没有卡"
就是唯一变量，于是退化成一道检查。
"""

from __future__ import annotations

from functools import lru_cache

from app.core.i18n import LocalizedError


class GpuUnavailable(LocalizedError):
    """拿不到 CUDA 设备。调用方负责转成自己的业务异常类型。"""


def require_cuda() -> str:
    """返回 "cuda:0"；没有可用 GPU 时抛 GpuUnavailable。"""
    try:
        import torch
    except ImportError as exc:  # 没装训练依赖
        raise GpuUnavailable("gpu.torch_missing", error=exc) from exc

    if not torch.cuda.is_available():
        raise GpuUnavailable("gpu.cuda_unavailable")
    return "cuda:0"


@lru_cache(maxsize=1)
def is_cuda_available() -> bool:
    """只查询不抛异常，给「显示 GPU 名字」这类场景用。

    **必须缓存**：这里会 `import torch`，Windows 冷启动要几十秒（DLL 加载 + CUDA
    context 初始化）。缓存之后进程内只探一次，第二次起是常数时间。
    接口层还必须把它丢进线程池——否则第一次调用会把整个事件循环卡死，
    nginx 60s 超时后回 504（训练页「加载训练列表失败」就是这么来的）。
    """
    try:
        import torch
    except ImportError:
        return False
    return bool(torch.cuda.is_available())


@lru_cache(maxsize=1)
def cuda_name() -> str:
    """当前 GPU 名称；不可用时返回空串（不抛异常）。缓存原因同 is_cuda_available。"""
    if not is_cuda_available():
        return ""

    import torch

    return torch.cuda.get_device_name(0)


def device_hint() -> dict:
    """一次性拿「有没有卡 + 卡名」，避免调用方各查一遍（每次都碰 torch）。"""
    available = is_cuda_available()
    return {"cuda": available, "device_name": cuda_name() if available else ""}

