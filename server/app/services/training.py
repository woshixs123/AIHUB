"""训练闭环服务：准备数据集 → 起训练子进程 → 同步进度 → 注册模型。"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.i18n import LocalizedError, get_locale, translate
from app.models import Dataset, Model, Project, TrainingRun, User
from app.services import task_state, yolo

BACKEND_DIR = Path(__file__).resolve().parents[2]

# 取消后仍落在 status="failed"（对外只有 4 种状态），用 message 区分。
# 前端不再按这句中文文案判断，改为读 API 的 cancelled 字段（见 api/v1/trainings.py）。
# 稳定的英文常量：只用于服务端判断（api/v1/trainings.py 的 cancelled 字段），不参与展示
CANCELLED_MESSAGE = "Cancelled"

# 预设权重：局域网首次训练需要联网下载；离线环境把 .pt 放到 models_root 下再传路径。
# label 存 key，接口层按请求语言 translate（模块常量在导入时求值，不能直接放译文）
PRESET_MODELS = [
    {"name": "yolo11n.pt", "label_key": "training.model_yolo11n_label"},
    {"name": "yolo11s.pt", "label_key": "training.model_yolo11s_label"},
    {"name": "yolo11m.pt", "label_key": "training.model_yolo11m_label"},
]


class TrainingError(LocalizedError):
    """训练相关的业务错误，接口层转 400。"""


@dataclass
class TrainParams:
    base_model: str = "yolo11n.pt"
    epochs: int = 50
    imgsz: int = 640
    batch: int = 8
    device: str = ""
    name: str = ""


def run_dir(run_id: int) -> Path:
    return Path(settings.training_root) / f"run_{run_id}"


def _write_state(path: Path, payload: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


async def _prepare_dataset(
    db: AsyncSession, project: Project, run: TrainingRun
) -> tuple[Path, list[str], int, int]:
    """导出带图片的 YOLO 数据集，返回 (目录, 类别, 帧数, 标注框数)。"""
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    result = await yolo.export_dataset(
        db,
        source_type="project",
        source_id=project.id,
        save_images=True,
        filename=f"train_p{project.id}_{stamp}.zip",
    )
    dataset = Dataset(
        name=result.name,
        source_type="project",
        source_id=project.id,
        export_dir=str(result.export_dir),
        classes=result.classes,
        image_count=result.image_count,
        status="finished",
        message=translate(
            "dataset.preview_frames",
            frames=result.image_count,
            shapes=result.shape_count,
        ),
        split=result.split,
    )
    db.add(dataset)
    await db.flush()
    run.dataset_id = dataset.id
    return result.export_dir, result.classes, result.image_count, result.shape_count


def _spawn(config_path: Path) -> int:
    flags = 0
    if os.name == "nt":
        flags = subprocess.CREATE_NEW_PROCESS_GROUP  # 允许单独发 Ctrl-Break / taskkill /T
    process = subprocess.Popen(  # noqa: S603 参数列表固定，无 shell
        [sys.executable, "-m", "app.services.trainer_worker", "--config", str(config_path)],
        cwd=str(BACKEND_DIR),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=flags,
    )
    return process.pid


async def create_run(
    db: AsyncSession,
    *,
    project: Project,
    user: User,
    params: TrainParams,
) -> TrainingRun:
    # 强制 CUDA：本项目不做 CPU 兜底（见 app/services/gpu.py）。
    # 放在最前面，是因为建 run → 导出数据集都是重活，没卡时不该白做一遍。
    from app.services.gpu import GpuUnavailable, require_cuda

    try:
        require_cuda()
    except GpuUnavailable as exc:
        raise TrainingError(exc.key, **exc.params) from exc

    active = await db.scalar(
        select(TrainingRun).where(
            TrainingRun.project_id == project.id,
            TrainingRun.status.in_(("queued", "running")),
        )
    )
    if active is not None:
        raise TrainingError("training.active_exists", id=active.id)

    if params.epochs < 1 or params.epochs > 1000:
        raise TrainingError("training.epochs_range")
    if params.imgsz < 64 or params.imgsz > 2048 or params.imgsz % 32 != 0:
        raise TrainingError("training.imgsz_rule")

    run = TrainingRun(
        name=params.name.strip() or f"{project.name}-train",
        base_model=params.base_model,
        model_type="yolo",
        config={
            "epochs": params.epochs,
            "imgsz": params.imgsz,
            "batch": params.batch,
            # 不走 params.device：平台只允许 GPU，这里落库也固定成 0 便于审计
            "device": "0",
        },
        status="queued",
        progress=0,
        owner_id=user.id,
    )
    # project_id 列在 initial schema 里已有，走 ORM 属性
    run.project_id = project.id  # type: ignore[attr-defined]
    db.add(run)
    await db.flush()

    export_dir, classes, image_count, shape_count = await _prepare_dataset(db, project, run)
    if image_count == 0:
        raise TrainingError("training.no_frames")
    if not classes:
        raise TrainingError("training.no_labels")
    if shape_count == 0:
        raise TrainingError("training.no_annotations")

    directory = run_dir(run.id)
    directory.mkdir(parents=True, exist_ok=True)
    run.output_dir = str(directory / "train")
    config = {
        "data": str(export_dir / "data.yaml"),
        "base_model": params.base_model,
        "epochs": params.epochs,
        "imgsz": params.imgsz,
        "batch": params.batch,
        # 强制 GPU（见 app/services/gpu.py）：历史 run 的 config.json 里可能是 "" 或
        # "cpu"，子进程那边也会再兜一次，这里写死避免新 run 再产生 CPU 记录。
        "device": "0",
        "run_dir": str(directory),
        "seed": 0,
        # Windows 上每轮都要重建 dataloader 进程，小数据集用 0（主进程加载）反而快；
        # 数据量大时才值得开多 worker 预取。
        "workers": 0 if image_count < 500 else 4,
        # 子进程写 state.json 的 message 用哪种语言（它没有请求上下文，只能由父进程告诉它）
        "locale": get_locale(),
    }
    config_path = directory / "config.json"
    config_path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    _write_state(
        directory / "state.json",
        {
            "status": "queued",
            "epoch": 0,
            "epochs": params.epochs,
            "progress": 0.0,
            "metrics": {},
            "message": translate("training.queued"),
            "weights": "",
            "updated_at": datetime.now(UTC).isoformat(),
        },
    )

    run.status = "running"
    run.started_at = datetime.now(UTC)
    run.message = translate("training.starting")
    pid = _spawn(config_path)
    run.config = {**run.config, "pid": pid, "classes": classes, "frames": image_count}
    db.add(run)
    await db.commit()
    await db.refresh(run)
    return run


def read_state(run: TrainingRun) -> dict:
    path = run_dir(run.id) / "state.json"
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


async def sync_run(db: AsyncSession, run: TrainingRun) -> TrainingRun:
    """把 state.json 同步到数据库；结束时注册模型。

    已 finished 的直接跳过；failed 的仍会再读一次 state.json——因为看门狗可能在
    子进程写完成状态的前一刻把它误判成「进程已退出」，留一条自我纠正的路。
    """
    if run.status == "finished":
        return run
    state = read_state(run)
    if not state:
        return run
    if run.status == "failed" and state.get("status") != "finished":
        return run

    run.progress = float(state.get("progress") or 0)
    run.metrics = {
        **(state.get("metrics") or {}),
        "epoch": state.get("epoch"),
        "epochs": state.get("epochs"),
    }
    run.message = str(state.get("message") or "")
    status = state.get("status")
    if status == "finished":
        run.status = "finished"
        run.ended_at = datetime.now(UTC)
        run.progress = 1.0
        weights = state.get("weights") or ""
        if weights and Path(weights).is_file():
            run.weights_ref = weights
            exists = await db.scalar(
                select(Model).where(Model.training_run_id == run.id)
            )
            if exists is None:
                db.add(
                    Model(
                        name=run.name,
                        model_type="yolo",
                        source="training",
                        training_run_id=run.id,
                        status="ready",
                        metrics=run.metrics,
                        labels=(run.config or {}).get("classes") or [],
                        weights_ref=weights,
                        owner_id=run.owner_id,
                    )
                )
    elif status == "failed":
        run.status = "failed"
        run.ended_at = datetime.now(UTC)
    await db.commit()
    return run


async def cancel_run(db: AsyncSession, run: TrainingRun) -> TrainingRun:
    if run.status not in ("queued", "running"):
        return run
    state = read_state(run)
    pid = (state or {}).get("pid") or (run.config or {}).get("pid")
    if pid:
        if os.name == "nt":
            subprocess.run(  # noqa: S603
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        else:
            try:
                os.kill(int(pid), 15)
            except OSError:
                pass
    run.status = "failed"
    run.message = CANCELLED_MESSAGE
    run.ended_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(run)
    return run


async def watch_loop() -> None:
    """后台同步循环：每 3 秒把活跃训练的状态刷进数据库。

    API 进程重启后，原本 running 但子进程已消失的任务会被标记为失败，
    避免页面上永远转圈。
    """
    from app.db.base import async_session_factory

    while True:
        try:
            await asyncio.sleep(3)
            async with async_session_factory() as session:
                runs = list(
                    await session.scalars(
                        select(TrainingRun).where(TrainingRun.status.in_(("queued", "running")))
                    )
                )
                for run in runs:
                    await sync_run(session, run)
                    if run.status in ("finished", "failed"):
                        continue
                    state = read_state(run)
                    pid = (state or {}).get("pid") or (run.config or {}).get("pid")
                    # 只有「状态还在跑」且「state.json 已经 20 秒没刷新」才判定进程死了。
                    # 训练收尾时会先写 finished 再退出，这个宽限期专门避开那个竞态。
                    if pid and state.get("status") in ("queued", "running") and _state_stale(state):
                        if not _pid_alive(int(pid)):
                            run.status = "failed"
                            run.message = translate("training.process_gone")
                            run.ended_at = datetime.now(UTC)
                            await session.commit()
            task_state.mark("training_watch")
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 守护循环不能因单次异常退出
            task_state.mark("training_watch", ok=False, detail=str(exc))
            await asyncio.sleep(3)


def _state_stale(state: dict, seconds: int = 20) -> bool:
    """state.json 里的 updated_at 是否已经超过 seconds 秒没更新。"""
    stamp = state.get("updated_at")
    if not stamp:
        return True
    try:
        updated = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return True
    if updated.tzinfo is None:
        updated = updated.replace(tzinfo=UTC)
    return (datetime.now(UTC) - updated).total_seconds() > seconds


def _pid_alive(pid: int) -> bool:
    """判断进程是否还活着。

    Windows 的 tasklist 输出是本机 ANSI 编码（中文系统为 GBK），而 venv 里开了
    PYTHONUTF8 后 subprocess 按 UTF-8 解码会直接抛 UnicodeDecodeError，
    stdout 变成 None——于是活着的训练进程被判成「已退出」。
    这里优先用 psutil（走系统调用，不碰文本解码），退回时才按字节比较。
    """
    try:
        import psutil  # ultralytics 的依赖，训练环境一定有

        return psutil.pid_exists(pid)
    except ImportError:
        pass
    if os.name == "nt":
        result = subprocess.run(  # noqa: S603, S607
            ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
            capture_output=True,
            check=False,
        )
        return str(pid).encode() in (result.stdout or b"")
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False
