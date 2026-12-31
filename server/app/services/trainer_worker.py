"""训练子进程：调用 Ultralytics 训练 YOLO，并把进度写进 state.json。

为什么独立进程而不是进程内线程：
  - Ultralytics 训练会占用全部显存/CPU，还会改全局日志配置，放进程里不会拖垮 API；
  - 训练崩溃/被杀不会带走 Web 服务；
  - 进度用 state.json 传递，API 侧随时读文件即可，不需要 Redis 或消息队列。

调用方：app/services/training.py 以 `python -m app.services.trainer_worker --config ...`
启动。每次 epoch 结束原子写一次 state.json，父进程轮询同步到数据库。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import traceback
from datetime import UTC, datetime
from pathlib import Path

from app.core.i18n import translate

# 训练子进程没有请求上下文，语言由父进程通过 config["locale"] 传进来
_LOCALE = "zh"


def _tr(key: str, **params) -> str:
    return translate(key, locale=_LOCALE, **params)


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _write_state(path: Path, payload: dict) -> None:
    """原子写：先写临时文件再 replace，避免父进程读到半个 JSON。"""
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def _metric(metrics: dict, *keys: str) -> float | None:
    for key in keys:
        value = metrics.get(key)
        if isinstance(value, (int, float)):
            return round(float(value), 4)
    return None


def _is_oom(exc: BaseException) -> bool:
    """判断异常是不是显存不足。

    两种表现都要认：
      1. ``torch.cuda.OutOfMemoryError``（RuntimeError 的子类）；
      2. ultralytics 在 dataloader / 验证阶段抛普通 RuntimeError，消息里带
         ``CUDA out of memory`` 或 ``CUDA error: out of memory``。

    只按文案兜底、不 import torch：本函数在 except 分支里跑，训练已经失败，
    这时再 import 一遍 torch 没有任何意义（而且镜像可能没装训练依赖）。
    """
    if type(exc).__name__ == "OutOfMemoryError":
        return True
    return "out of memory" in str(exc).lower()


def _pick_device(config: dict) -> str:
    """只允许 CUDA 设备号，不提供 CPU 兜底（见 app/services/gpu.py）。

    ultralytics 的 `device=None` 会自己挑，没卡时静默落回 CPU —— 那是本项目
    明确不要的路径。历史 run 的 config.json 里可能写着 "" / "cpu" / "-1"，
    一律覆盖成 "0"；显式的 "0" 或 "0,1" 这种 CUDA 写法保留。
    """
    raw = str(config.get("device") or "").strip()
    if raw and raw.lower() not in ("cpu", "-1", "none"):
        return raw
    return "0"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    parser.add_argument("--token")
    args = parser.parse_args()

    config = json.loads(Path(args.config).read_text(encoding="utf-8"))
    global _LOCALE
    _LOCALE = str(config.get("locale") or "zh")
    run_dir = Path(config["run_dir"])
    run_dir.mkdir(parents=True, exist_ok=True)
    if config.get("queue_version"):
        from app.services.training_slot import enter
        if args.token != config["token"] or not enter(config):
            return 2
    state_path = run_dir / "state.json"
    log_path = run_dir / "train.log"
    epochs = int(config.get("epochs") or 50)

    state = {
        "status": "running",
        "epoch": 0,
        "epochs": epochs,
        "progress": 0.0,
        "metrics": {},
        "message": _tr("training.running"),
        "weights": "",
        "pid": os.getpid(),
        "token": config.get("token"),
        "updated_at": _now(),
    }
    _write_state(state_path, state)

    # 所有 ultralytics 输出都进日志文件，前端通过日志接口查看
    last_beat = 0.0
    from app.services.training_log import TrainingOutput
    log_file = TrainingOutput(log_path)
    original = sys.stdout, sys.stderr
    sys.stdout = log_file
    sys.stderr = log_file

    try:
        from ultralytics import YOLO

        from app.services.training_metrics import COLUMNS

        def scores(raw):
            return {k: _metric(raw, *aliases) for k, aliases in COLUMNS.items() if any(a in raw for a in aliases)}

        print(f"[aihub] {_now()} 开始训练 base={config.get('base_model')} data={config.get('data')}")
        model = YOLO(config.get("base_model") or "yolo11n.pt")
        batch_state = {"seen": 0, "epoch_start": 0, "per_epoch": 0, "epoch": 0}

        def on_fit_epoch_end(trainer) -> None:
            # Ultralytics validates best.pt with a synthetic epoch after training.
            # Count only epochs that actually started, including the patience window.
            if trainer.epoch != batch_state["epoch"]:
                return
            metrics = dict(getattr(trainer, "metrics", {}) or {})
            done = int(trainer.epoch) + 1
            losses = {}
            tloss = getattr(trainer, "tloss", None)
            if tloss is not None:
                try:
                    for key, value in trainer.label_loss_items(tloss, prefix="train").items():
                        losses[key] = round(float(value), 4)
                    losses.update(scores(losses))
                except Exception:  # noqa: BLE001 只是日志增强，失败不影响训练
                    pass
            state.update(
                {
                    "status": "running",
                    "epoch": done,
                    "epochs": int(getattr(trainer, "epochs", epochs)),
                    "progress": round(min(1.0, done / max(1, getattr(trainer, "epochs", epochs))), 4),
                    "metrics": {
                        **scores(metrics),
                        **losses,
                    },
                    "message": _tr(
                        "training.epoch_of",
                        epoch=done,
                        total=getattr(trainer, "epochs", epochs),
                    ),
                    "updated_at": _now(),
                }
            )
            _write_state(state_path, state)

        def on_train_epoch_start(trainer) -> None:
            batch_state["epoch"] = trainer.epoch
            batch_state["epoch_start"] = batch_state["seen"]
            try:
                batch_state["per_epoch"] = len(trainer.train_loader)
            except Exception:  # noqa: BLE001 拿不到就用纯心跳
                batch_state["per_epoch"] = 0

        def on_train_batch_end(trainer) -> None:
            """心跳 + 轮内进度。

            每轮结束才写一次 state.json 的话，几十轮的任务会在页面上一直显示 0%，
            看着像卡死。这里按 batch 限流写（5 秒一次），progress 只增不减。
            """
            nonlocal last_beat
            batch_state["seen"] += 1
            now = time.time()
            if now - last_beat < 5:
                return
            last_beat = now
            total = int(getattr(trainer, "epochs", epochs)) or epochs
            epoch = int(getattr(trainer, "epoch", 0))
            frac = 0.0
            per = batch_state["per_epoch"]
            if per:
                frac = min(1.0, (batch_state["seen"] - batch_state["epoch_start"]) / per)
            current = max(float(state.get("progress") or 0), (epoch + frac) / total)
            state["progress"] = round(min(1.0, current), 4)
            state["epoch"] = max(int(state.get("epoch") or 0), epoch)
            state["message"] = _tr("training.epoch_current", epoch=epoch + 1, total=total)
            state["updated_at"] = _now()
            _write_state(state_path, state)

        model.add_callback("on_train_epoch_start", on_train_epoch_start)
        model.add_callback("on_fit_epoch_end", on_fit_epoch_end)
        model.add_callback("on_train_batch_end", on_train_batch_end)

        # 前端传来的高级参数（优化器 / 学习率 / 增强）。白名单在接口层已经卡过，
        # 这里再剔一遍「会改运行目录/轮数」的键作兜底：训练产物路径必须由父进程定。
        extra_args = dict(config.get("train_args") or {})
        for reserved in (
            "data", "epochs", "imgsz", "batch", "device", "project", "name",
            "exist_ok", "seed", "workers", "plots", "verbose",
        ):
            extra_args.pop(reserved, None)

        if extra_args.get("cache") not in (True, False):
            extra_args["cache"] = False
        if config.get("task") == "pose":
            import yaml
            if not yaml.safe_load(Path(config["data"]).read_text("utf8")).get("flip_idx"):
                extra_args.update(fliplr=0.0, flipud=0.0)
        results = model.train(
            data=config["data"],
            epochs=epochs,
            imgsz=int(config.get("imgsz") or 640),
            batch=int(config.get("batch") or 8),
            device=_pick_device(config),
            project=str(run_dir),
            name="train",
            exist_ok=True,
            seed=int(config.get("seed") or 0),
            # 0 是合法值（主进程加载，不 spawn worker），不能用 `or` 兜底：
            # Windows 上每轮重建 dataloader 进程要十几秒，小数据集反而更慢。
            workers=int(config.get("workers", 4)),
            plots=True,
            verbose=True,
            **extra_args,
        )

        save_dir = Path(getattr(results, "save_dir", run_dir / "train"))
        best = save_dir / "weights" / "best.pt"
        metrics = {}
        try:
            raw = results.results_dict or {}
            # 前端的指标列读的是 mAP50 / mAP50-95 两个短名，其余原样保留备查
            metrics = {
                **state.get("metrics", {}),
                **scores(raw),
                **{k: round(float(v), 4) for k, v in raw.items() if isinstance(v, (int, float))},
            }
        except Exception:  # noqa: BLE001
            metrics = state.get("metrics", {})

        state.update(
            {
                "status": "finished",
                "progress": 1.0,
                "metrics": metrics or state.get("metrics", {}),
                "message": _tr("training.completed"),
                "weights": str(best) if best.exists() else "",
                "updated_at": _now(),
            }
        )
        print(f"[aihub] {_now()} 训练完成 weights={best}")
        log_file.flush()
        _write_state(state_path, state)
        return 0
    except Exception as exc:  # noqa: BLE001 任何异常都要落成 failed 状态
        traceback.print_exc()
        # 显存不足单独给一条可读文案：原始堆栈是「CUDA error: out of memory」，
        # 用户看不懂该改什么；batch / imgsz 是他唯一能动的两个旋钮。
        message = _tr("training.oom") if _is_oom(exc) else _tr("training.failed", error=exc)
        state.update(
            {
                "status": "failed",
                "message": message,
                "updated_at": _now(),
            }
        )
        _write_state(state_path, state)
        return 1
    finally:
        sys.stdout, sys.stderr = original
        log_file.close()


if __name__ == "__main__":
    raise SystemExit(main())
