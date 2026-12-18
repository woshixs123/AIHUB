"""模型权重与训练 run 目录的脱钩（第 3 批）。

历史训练完成会自动往 ``models`` 写一条记录，``weights_ref`` 直接指向训练产物
目录 ``run_<id>/train/weights/best.pt``。删除训练会删掉整个 ``run_<id>/``，
于是模型页上的卡片就变成「文件已不在」；反过来删模型也会把训练产物的权重删掉。

处理方式只有一条：把权重**复制**到 ``models_root``（源文件不动，仍归训练记录），
生成固定名字 ``run<id>_<stem><suffix>``，校验大小后更新 ``models.weights_ref``。
这样两类记录各自持有独立文件、互不影响。

入口是幂等的 CLI ``aihub models detach-weights``（默认 dry-run，``--apply`` 才执行）；
接口层另有双向 409 兜底（删训练 / 删模型时拒绝仍有共享关系的记录）。
"""

from __future__ import annotations

import logging
import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models import Model, TrainingRun

logger = logging.getLogger(__name__)

# 训练产物目录：run_<id>（见 services/training.py::run_dir）
RUN_DIR_RE = re.compile(r"^run_(?P<id>\d+)$")


# --------------------------------------------------------------------------- 路径判定
def _path_key(value: str | Path) -> str:
    """比较两个路径是否指向同一位置（Windows 不区分大小写 / 分隔符）。"""
    text = str(value)
    try:
        return os.path.normcase(os.path.normpath(os.path.abspath(text)))
    except OSError:
        return os.path.normcase(text)


def run_id_in_training_root(value: str | Path, *, root: str | Path | None = None) -> int | None:
    """``value`` 落在 ``training_root/run_<id>/`` 内时返回那个 id，否则 None。

    只认配置的训练产物根下的第一级 ``run_<id>`` 目录：别的目录里恰好有同名
    文件夹不算（避免把用户自定义路径里的 ``run_80`` 误认成训练目录）。
    """
    if not value:
        return None
    base = Path(root if root is not None else settings.training_root)
    try:
        base = base.resolve(strict=False)
        target = Path(value).resolve(strict=False)
        rel = target.relative_to(base)
    except (OSError, RuntimeError, ValueError):
        return None
    if not rel.parts:
        return None
    match = RUN_DIR_RE.match(rel.parts[0])
    if match is None:
        return None
    # 路径就是 run_<id> 目录本身而不是其中的文件，也不当作权重路径
    if len(rel.parts) < 2:
        return None
    return int(match.group("id"))


def path_in_run_dir(value: str | Path, run_id: int) -> bool:
    """``value`` 是否落在指定训练的 ``run_<id>/`` 目录内。"""
    return run_id_in_training_root(value) == run_id


# --------------------------------------------------------------------------- 脱钩计划
@dataclass
class DetachItem:
    """一条待处理 / 已处理的模型权重记录（CLI 与测试共用）。"""

    model_id: int
    name: str
    training_run_id: int | None
    source: Path
    source_exists: bool
    size: int
    target: Path
    action: str  # copy / update-path / skip-missing / skip-conflict / error
    note: str = ""
    applied: bool = False


@dataclass
class DetachSummary:
    applied: bool = False
    items: list[DetachItem] = field(default_factory=list)

    @property
    def changed(self) -> int:
        return sum(1 for item in self.items if item.applied)

    @property
    def missing(self) -> list[DetachItem]:
        return [item for item in self.items if item.action == "skip-missing"]

    def action_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for item in self.items:
            counts[item.action] = counts.get(item.action, 0) + 1
        return counts


def target_name(run_id: int, source: Path) -> str:
    """脱钩后的固定文件名：``run<id>_<stem><suffix>``。"""
    return f"run{run_id}_{source.stem}{source.suffix}"


async def detach_weights(db: AsyncSession, *, apply: bool = False) -> DetachSummary:
    """把落在 run_<id>/ 内的模型权重复制到 models_root 并更新 weights_ref。

    ``apply=False`` 只出计划、不改库也不写磁盘。``apply=True`` 逐条执行：
    源文件缺失 → skip-missing（不改库，在汇总里列出）；
    目标已存在且大小一致 → 只更新路径；
    目标已存在但大小不同 → skip-conflict（不覆盖别人的文件）；
    否则复制到临时名 → ``os.replace`` → 校验大小 → UPDATE → commit。
    源文件始终不动。
    """
    summary = DetachSummary(applied=apply)
    root = Path(settings.models_root)
    if apply:
        root.mkdir(parents=True, exist_ok=True)

    models = list(
        await db.scalars(
            select(Model).where(Model.weights_ref != "").order_by(Model.id)
        )
    )
    for model in models:
        run_id = run_id_in_training_root(model.weights_ref)
        if run_id is None:
            continue
        source = Path(model.weights_ref)
        target = root / target_name(run_id, source)
        source_exists = source.is_file()
        size = source.stat().st_size if source_exists else 0
        item = DetachItem(
            model_id=model.id,
            name=model.name,
            training_run_id=model.training_run_id,
            source=source,
            source_exists=source_exists,
            size=size,
            target=target,
            action="",
        )
        summary.items.append(item)

        if not source_exists:
            item.action = "skip-missing"
            logger.warning("模型 %s 的权重源文件不存在，跳过脱钩：%s", model.id, source)
            continue

        if target.exists():
            try:
                target_size = target.stat().st_size
            except OSError:
                target_size = -1
            if target_size == size:
                item.action = "update-path"
                if apply:
                    model.weights_ref = str(target)
                    await db.commit()
                    item.applied = True
                continue
            item.action = "skip-conflict"
            item.note = f"目标已存在且大小不同（目标 {target_size} 字节，源 {size} 字节）"
            logger.warning("模型 %s 的脱钩目标已存在且大小不同：%s", model.id, target)
            continue

        item.action = "copy"
        if not apply:
            continue

        temp = root / f".{target.name}.{os.getpid()}.tmp"
        try:
            shutil.copyfile(source, temp)
            os.replace(temp, target)
            actual = target.stat().st_size
            if actual != size:
                try:
                    target.unlink(missing_ok=True)
                except OSError:
                    pass
                raise OSError(f"校验失败：目标大小 {actual} 与源 {size} 不一致")
            model.weights_ref = str(target)
            await db.commit()
            item.applied = True
        except Exception as exc:  # noqa: BLE001 - 单条失败不能拖垮整轮，记下原因继续
            item.action = "error"
            item.note = f"{type(exc).__name__}: {exc}"
            logger.warning("模型 %s 的权重脱钩失败：%s", model.id, exc)
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass
            await db.rollback()
    return summary


# --------------------------------------------------------------------------- 引用检查
async def models_in_run_dir(db: AsyncSession, run_id: int) -> list[Model]:
    """weights_ref 落在该训练 run_<id>/ 目录内的模型。删训练前用它做 409 兜底。"""
    rows = list(
        await db.scalars(
            select(Model).where(Model.weights_ref != "").order_by(Model.id)
        )
    )
    from asyncio import to_thread
    paths=[model.weights_ref for model in rows]
    flags=await to_thread(lambda:[path_in_run_dir(path,run_id) for path in paths])
    return [model for model,hit in zip(rows,flags,strict=True) if hit]


async def referencing_training_run(db: AsyncSession, weights_ref: str) -> int | None:
    """``training_runs.weights_ref`` 引用同一路径的训练 id（不限状态）；没有返回 None。"""
    if not weights_ref:
        return None
    target = _path_key(weights_ref)
    rows = await db.execute(
        select(TrainingRun.id, TrainingRun.weights_ref).where(TrainingRun.weights_ref != "")
    )
    for run_id, ref in rows.all():
        if _path_key(ref) == target:
            return int(run_id)
    return None
