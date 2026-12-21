"""磁盘回收：训练导出目录、孤儿训练目录、未被引用的图片。

三条清理线共用一个入口，定时任务（``services/cache_cleanup.py``）与命令行
（``aihub prune``）都调 ``run_reclaim``，不存在「定时一套、命令行另一套」的分叉：

1. **训练终态**：训练结束（成功 / 失败 / 取消，含看门狗把 pid 消失的 running 判死）
   后删掉该次训练的导出目录 ``yolo_<source>_<id>_<ts>/`` 与对应 ``datasets`` 行。
   由 ``services/training.py`` 在终态提交之后调用 ``cleanup_run_export``。
2. **孤儿兜底**：``datasets_root`` 下命名吻合导出规则、DB 里找不到归属（或归属的训练
   已终态）且超过 TTL 的目录；``runs_root`` 下 ``run_<id>/`` 但 ``training_runs`` 里
   没有该 id、且超过 TTL 的目录。
3. **图片 GC**：``data_root/images/<xx>/<sha256>.<ext>`` 在 ``assets`` 表里没有任何
   sha256 引用时删除（宽限期内不动）。

顺序固定为「导出目录 → run 孤儿 → 图片 GC」：导出目录里的 ``images/`` 是图片的
**硬链接**，不先删掉这些目录项，图片的 link count 永远降不到 0，删了也不释放空间。

安全约束（每一条删除都要过）：
- 目标 resolve 后必须仍在对应根目录之内，且不等于根目录本身；
- 目标是符号链接一律拒绝（不跟随、不删除）；
- 每一条失败只记 warning：清理是「顺手做的事」，不能改变训练记录的终态，
  也不能让训练接口报错。
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import stat
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models import Asset, Dataset, Job, Project, Task, TrainingRun
from app.services.workers import lock, maintenance, offload

logger = logging.getLogger(__name__)

# 图片文件名即内容哈希：<64 位小写 hex>.<ext>，其余一律不碰
IMAGE_NAME_RE = re.compile(r"^(?P<sha>[0-9a-f]{64})\.(?P<ext>[0-9a-z]+)$")
# 数据集导出目录：yolo_<source>_<id>_<UTC 时间戳>（见 services/yolo.py::export_dataset）
EXPORT_DIR_RE = re.compile(r"^yolo_(?:project|task|job)_\d+_\d{8}T\d{6}(?:\d{6})?Z$")
# 训练产物目录：run_<id>（见 services/training.py::run_dir）
RUN_DIR_RE = re.compile(r"^run_(?P<id>\d+)$")

# 训练尚未结束的状态：这两种状态的导出目录正在被训练子进程读取/写 cache
ACTIVE_STATUSES = ("queued", "running")

# 一次 IN 查询的 sha 个数。assets 量级是「局域网图片数」，500 足够小也不会太碎。
_SHA_BATCH = 500


# --------------------------------------------------------------------------- 结果
@dataclass
class PruneItem:
    """一条待删记录（dry-run 里就是「将要删」）。"""

    path: Path
    size: int = 0
    note: str = ""
    deleted: bool = False


@dataclass
class DatasetPruneItem:
    """一条孤儿 datasets 行（来源项目/任务已不存在）及其导出目录。

    ``size`` 沿用回收账本的「实际可释放」口径（硬链接可能让删除目录本身释放不多）；
    ``actual_size`` / ``files`` 是目录里文件的总大小与个数，供人工确认报表展示。
    """

    dataset_id: int
    name: str
    source_type: str
    source_id: int
    path: Path | None
    size: int = 0
    actual_size: int = 0
    files: int = 0
    note: str = ""
    deleted: bool = False


@dataclass
class PruneSummary:
    """一轮回收的完整结果，供 CLI 打印与日志使用。"""

    applied: bool = False
    export_dirs: list[PruneItem] = field(default_factory=list)
    run_dirs: list[PruneItem] = field(default_factory=list)
    datasets: list[DatasetPruneItem] = field(default_factory=list)
    images: list[PruneItem] = field(default_factory=list)
    error: str = ""

    def section(self, label: str, items: list[PruneItem]) -> str:
        size = sum(i.size for i in items)
        return f"{label}：{len(items)} 个，{_human(size)}"

    @property
    def total_count(self) -> int:
        return (
            len(self.export_dirs)
            + len(self.run_dirs)
            + len(self.datasets)
            + len(self.images)
        )

    @property
    def total_bytes(self) -> int:
        return sum(
            i.size
            for i in (*self.export_dirs, *self.run_dirs, *self.datasets, *self.images)
        )

    def brief(self) -> str:
        """一行摘要，写进 task_state / 日志。"""
        return (
            f"导出目录 {len(self.export_dirs)} 个、run 目录 {len(self.run_dirs)} 个、"
            f"孤儿数据集 {len(self.datasets)} 条、图片 {len(self.images)} 个，"
            f"释放 {_human(self.total_bytes)}"
        )


def _human(size: int) -> str:
    value = float(max(0, size))
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{value:.1f} GB"


# --------------------------------------------------------------------------- 路径安全
def resolve_inside(path: Path, root: Path) -> Path | None:
    """把 ``path`` 解析成可安全删除的绝对路径；不安全返回 None。

    拒绝的三种情况：解析失败、解析后跑到 ``root`` 之外（含 equal，因为「删根目录
    本身」不属于回收）、目标本身是符号链接。最后一条是有意的保守：即使链接指向
    ``root`` 内的真实文件，删链接与删数据的意图也不一样。
    """
    try:
        base = Path(root).resolve(strict=False)
        target = Path(path).resolve(strict=False)
    except (OSError, RuntimeError):
        return None
    if target == base or not target.is_relative_to(base):
        return None
    try:
        if Path(path).is_symlink() or Path(root).is_symlink():
            return None
    except OSError:
        return None
    return target


def _roots() -> tuple[Path, Path, Path]:
    return (
        Path(settings.datasets_root),
        Path(settings.training_root),
        Path(settings.data_root) / "images",
    )


# --------------------------------------------------------------------------- 字节账本
class ByteLedger:
    """按 inode 记账：同一份字节被多个待删目录项占着时，只有降到 0 才算释放。

    导出目录里的图片是硬链接，``du`` 与「删目录」都容易算错：删掉 8 个硬链接
    一个字节都不会释放。这里用 (st_dev, st_ino) 累计「已经计划删掉几个名字」，
    ``st_nlink - 已删名字 - 1（自己这个）<= 0`` 才把体积记进释放量。
    """

    def __init__(self) -> None:
        self._pending: dict[tuple[int, int], int] = {}

    def add(self, st: os.stat_result) -> int:
        key = (st.st_dev, st.st_ino)
        seen = self._pending.get(key, 0)
        self._pending[key] = seen + 1
        return st.st_size if st.st_nlink - seen - 1 <= 0 else 0


# --------------------------------------------------------------------------- 文件操作
def _lstat(path: Path) -> os.stat_result | None:
    try:
        return path.lstat()
    except OSError:
        return None


def _walk_files(root: Path) -> list[tuple[Path, os.stat_result]]:
    """列出目录下所有普通文件（不跟随符号链接，链接本身单独算一项）。"""
    found: list[tuple[Path, os.stat_result]] = []
    for dirpath, dirnames, filenames in os.walk(root, topdown=True, followlinks=False):
        # 不进入符号链接目录：os.walk 默认不跟随，但会把链接目录列进 dirnames
        dirnames[:] = [d for d in dirnames if not Path(dirpath, d).is_symlink()]
        for name in filenames:
            full = Path(dirpath) / name
            st = _lstat(full)
            if st is not None:
                found.append((full, st))
    return found


def estimate_tree(path: Path, ledger: ByteLedger) -> int:
    """估算删掉 ``path`` 能释放多少字节（按 ``ledger`` 的硬链接账本算）。"""
    total = 0
    for _file, st in _walk_files(path):
        if stat.S_ISLNK(st.st_mode):
            continue
        total += ledger.add(st)
    # 目录自身的 inode 与元数据开销不计（几乎可忽略，且各平台不一致）
    return total


def remove_tree(path: Path) -> tuple[int, int]:
    """删除目录树，返回 (文件数, 实际释放字节数)。

    实际释放量按**删除当时的** link count 判定：同一轮里导出目录先删，图片的
    nlink 已经降下来，此时 ``nlink <= 1`` 的才是真正会释放的字节。
    """
    files = 0
    freed = 0
    for dirpath, dirnames, filenames in os.walk(path, topdown=False, followlinks=False):
        for name in filenames:
            full = Path(dirpath) / name
            st = _lstat(full)
            try:
                full.unlink()
            except OSError as exc:
                logger.warning("删除文件失败，已跳过：%s（%s）", full, exc)
                continue
            files += 1
            if st is not None and not stat.S_ISLNK(st.st_mode) and st.st_nlink <= 1:
                freed += st.st_size
        for name in dirnames:
            try:
                (Path(dirpath) / name).rmdir()
            except OSError as exc:
                logger.debug("删除空目录失败（可能非空）：%s（%s）", name, exc)
    try:
        path.rmdir()
    except OSError as exc:
        logger.warning("删除目录失败，已跳过：%s（%s）", path, exc)
    return files, freed


def remove_dir(path: Path, root: Path) -> tuple[int, int] | None:
    """带安全校验地删目录；拒绝时返回 None（调用方只记 warning）。"""
    target = resolve_inside(path, root)
    if target is None:
        logger.warning("拒绝删除越界或符号链接目录：%s（根 %s）", path, root)
        return None
    if not target.exists():
        return 0, 0  # 幂等：已经没了
    result=remove_tree(target)
    return None if target.exists() else result


def remove_file(path: Path, root: Path) -> int | None:
    """带安全校验地删单个文件；拒绝返回 None，删成功返回释放字节。"""
    target = resolve_inside(path, root)
    if target is None:
        logger.warning("拒绝删除越界或符号链接文件：%s（根 %s）", path, root)
        return None
    st = _lstat(target)
    try:
        target.unlink()
    except FileNotFoundError:
        return 0
    except OSError as exc:
        logger.warning("删除文件失败，已跳过：%s（%s）", target, exc)
        return None
    if st is None or stat.S_ISLNK(st.st_mode) or st.st_nlink > 1:
        return 0
    return st.st_size


# --------------------------------------------------------------------------- 训练终态
def _run_pid(run: TrainingRun) -> int | None:
    config = run.config or {}
    pid = config.get("pid")
    return int(pid) if pid else None


def _process_alive(pid: int) -> bool:
    """训练子进程是否还活着。

    复用 ``services/training.py::_pid_alive``（psutil 优先，Windows 上不碰
    tasklist 的文本编码）——延迟导入避免与 training 形成循环依赖。
    """
    from app.services import training

    return training._pid_alive(pid)  # noqa: SLF001 - 同一包内的既有实现


def _wait_exit(pid: int, timeout: float) -> bool:
    """在线程里等子进程退出（不阻塞事件循环）。返回是否已退出。"""
    deadline = time.monotonic() + max(0.0, timeout)
    while time.monotonic() < deadline:
        if not _process_alive(pid):
            return True
        time.sleep(0.2)
    return not _process_alive(pid)


async def _await_child_exit(run: TrainingRun, wait_seconds: float) -> bool:
    """确认训练子进程已退出；不能确认时返回 False（调用方跳过删除）。"""
    pid = _run_pid(run)
    if pid is None:
        return True
    if not await asyncio.to_thread(_process_alive,pid):
        return True
    if wait_seconds <= 0:
        return False
    return await asyncio.to_thread(_wait_exit, pid, wait_seconds)


def _copy_manifest(export_dir: Path, run_id: int) -> None:
    """把导出目录的 manifest.json 拷进 run_<id>/ 留痕（体积只有几十 KB）。

    失败只记 warning：留痕是附加价值，不能因为它失败就放弃清理。
    """
    source = export_dir / "manifest.json"
    if not source.is_file():
        return
    target_dir = Path(settings.training_root) / f"run_{run_id}"
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target_dir / "manifest.json")
    except OSError as exc:
        logger.warning("拷贝数据集 manifest 失败（不影响清理）：%s（%s）", source, exc)


@dataclass
class CleanupStats:
    freed_bytes: int = 0


async def cleanup_run_export(
    db: AsyncSession, run: TrainingRun, *, wait_seconds: float = 3.0, commit: bool = True,
    stats: CleanupStats | None = None,
) -> None:
    """训练进入终态后回收该次训练的导出目录与 datasets 行。

    可在任意调用点重复执行（幂等）：目录已不存在不算错误，``dataset_id`` 为空
    直接返回。**不抛异常**——调用方已经在终态提交之后，这里失败只应留下一条
    warning，交给孤儿兜底下一轮再扫。

    ``wait_seconds``：子进程还活着时最多等多久（取消场景刚发完信号，
    ultralytics 可能正在写 ``labels/*.cache``，此刻删目录会让它报错）。
    """
    try:
        if not await lock(db,f"export-run:{run.id}"):
            return
        dataset: Dataset | None = await db.get(Dataset, run.dataset_id) if run.dataset_id else None
        if dataset is not None and await db.scalar(
            select(TrainingRun.id)
            .where(TrainingRun.dataset_id == dataset.id, TrainingRun.id != run.id)
            .limit(1)
        ):
            return  # 其他训练仍引用这份导出，留给最后一条训练清理。
        export_dir = (dataset.export_dir if dataset is not None else "") or ""

        if export_dir and not await _await_child_exit(run, wait_seconds):
            logger.warning(
                "训练 %s 的子进程尚未退出，本轮不清理导出目录 %s（留给孤儿兜底）",
                run.id,
                export_dir,
            )
            return

        if export_dir:
            path = Path(export_dir)
            if await offload(maintenance,path.exists):
                if not await offload(maintenance,resolve_inside,path,Path(settings.datasets_root)):
                    return
                await offload(maintenance,_copy_manifest,path,run.id)
                try:
                    removed = await offload(maintenance,remove_dir,path, Path(settings.datasets_root))
                except OSError:
                    # 尚未改动数据库，保留关联以便删除训练时重试。
                    logger.warning("无法清理训练 %s 的导出目录 %s", run.id, path, exc_info=True)
                    return
                if removed is None:
                    return  # 越界/删除失败：保留 datasets 行，下一轮再试
                if stats is not None:
                    stats.freed_bytes += removed[1]
        if dataset is not None:
            run.dataset_id = None
            await db.delete(dataset)
            if commit:
                await db.commit()
    except Exception:  # noqa: BLE001 - 清理不能影响训练记录的终态
        if not commit:
            raise
        logger.warning("清理训练 %s 的导出目录失败，已跳过", getattr(run, "id", "?"), exc_info=True)
        try:
            await db.rollback()
            # 回滚会把 ORM 属性标记为过期，异步调用方无法通过普通属性访问隐式加载。
            await db.refresh(run)
        except Exception:  # noqa: BLE001
            pass


# --------------------------------------------------------------------------- 数据集联动清理
async def cleanup_datasets_for_sources(
    db: AsyncSession, source_type: str, source_ids: Sequence[int]
) -> int:
    """删除项目/任务时联动清理其 datasets 行与导出目录（方案 A）。

    **顺序固定**：先用 ``remove_dir`` 做安全校验（越界、符号链接一律拒绝）并删目录，
    成功后再删 datasets 行——反过来会让「行没了、目录还在」变成孤儿。目录不安全或
    删除失败时保留数据集行（交给人工 / prune 兜底），不当作成功。
    若数据集仍被任一 ``training_runs.dataset_id`` 引用，跳过并记 warning：训练记录
    仍在用它，删掉会让训练页的下载与回看失效。

    不提交事务：调用方（delete_project / delete_task）随后在同一次 commit 里提交。
    """
    ids = [int(value) for value in source_ids]
    if not ids:
        return 0
    datasets = list(
        await db.scalars(
            select(Dataset)
            .where(Dataset.source_type == source_type, Dataset.source_id.in_(ids))
            .order_by(Dataset.id)
        )
    )
    root = Path(settings.datasets_root)
    removed_rows = 0
    for dataset in datasets:
        referenced_by = await db.scalar(
            select(TrainingRun.id).where(TrainingRun.dataset_id == dataset.id).limit(1)
        )
        if referenced_by is not None:
            logger.warning(
                "数据集 %s 仍被训练 %s 引用，跳过清理（保留数据集行与导出目录）",
                dataset.id,
                referenced_by,
            )
            continue
        export_dir = (dataset.export_dir or "").strip()
        if export_dir:
            removed = await offload(maintenance,remove_dir,Path(export_dir), root)
            if removed is None:
                logger.warning(
                    "数据集 %s 的导出目录越界、为符号链接或删除失败，保留数据集行：%s",
                    dataset.id,
                    export_dir,
                )
                continue
            logger.info("删除数据集 %s 的导出目录（%d 个文件）", dataset.id, removed[0])
        await db.delete(dataset)
        removed_rows += 1
    return removed_rows


# --------------------------------------------------------------------------- 孤儿扫描
@dataclass
class _DbState:
    """一次会话里取到的三类引用集合，用来判断「这个目录 / 这张图还有没有人要」。"""

    export_dirs: set[str] = field(default_factory=set)  # 所有 datasets.export_dir
    training_export_dirs: set[str] = field(default_factory=set)  # 被训练引用的导出目录
    active_export_dirs: set[str] = field(default_factory=set)  # 训练还在跑的那几个
    run_ids: set[int] = field(default_factory=set)
    # 孤儿数据集判定：来源项目/任务是否还在、已被哪些训练引用
    project_ids: set[int] = field(default_factory=set)
    job_ids: set[int] = field(default_factory=set)
    task_ids: set[int] = field(default_factory=set)
    dataset_rows: list[tuple[int, str, str, int, str]] = field(default_factory=list)
    referenced_dataset_ids: set[int] = field(default_factory=set)


def _key(path: str | Path) -> str:
    """目录比较用的规范键。

    DB 里存的是「导出当时写下的绝对路径」，磁盘上拿到的是 ``resolve`` 过的路径。
    两侧必须用同一套规范化，否则在 macOS（``/tmp`` → ``/private/tmp``）或带符号
    链接的部署里会「同一个目录两种写法」，最坏情况是把正在训练用的导出目录当成
    孤儿删掉。这里统一 resolve 成字符串再比。
    """
    try:
        return str(Path(path).resolve(strict=False))
    except (OSError, RuntimeError):
        return str(path)


async def _load_db_state(db: AsyncSession) -> _DbState:
    state = _DbState()
    state.project_ids = {int(v) for v in (await db.scalars(select(Project.id))).all()}
    state.job_ids=set(await db.scalars(select(Job.id)))
    state.task_ids = {int(v) for v in (await db.scalars(select(Task.id))).all()}
    rows = await db.execute(
        select(
            Dataset.id,
            Dataset.name,
            Dataset.source_type,
            Dataset.source_id,
            Dataset.export_dir,
        )
    )
    dataset_dirs: dict[int, str] = {}
    for dataset_id, name, source_type, source_id, export_dir in rows.all():
        state.dataset_rows.append(
            (int(dataset_id), name, source_type, int(source_id), export_dir or "")
        )
        if export_dir:
            key = await offload(maintenance,_key,export_dir)
            dataset_dirs[int(dataset_id)] = key
            state.export_dirs.add(key)
    runs = await db.execute(
        select(TrainingRun.id, TrainingRun.dataset_id, TrainingRun.status)
    )
    for run_id, dataset_id, status in runs.all():
        state.run_ids.add(int(run_id))
        if dataset_id is not None:
            state.referenced_dataset_ids.add(int(dataset_id))
        if dataset_id in dataset_dirs:
            state.training_export_dirs.add(dataset_dirs[dataset_id])
            if status in ACTIVE_STATUSES:
                state.active_export_dirs.add(dataset_dirs[dataset_id])
    return state


def _older_than(path: Path, ttl: timedelta) -> bool:
    st = _lstat(path)
    if st is None:
        return False
    return datetime.now(UTC) - datetime.fromtimestamp(st.st_mtime, UTC) >= ttl


def _sweep_export_dirs(
    state: _DbState, ttl: timedelta, summary: PruneSummary, ledger: ByteLedger | None
) -> None:
    """扫 datasets_root：只动「命名吻合 + 归属训练已终态或无归属 + 超过 TTL」的目录。

    刻意跳过两类：``*_export_dirs`` 里没有的目录（POST /datasets 导出的数据集库
    实体 ``<slug>/`` 也在其中）与训练还在 queued/running 的目录。
    """
    root = Path(settings.datasets_root)
    if not root.is_dir():
        return
    for entry in sorted(root.iterdir()):
        if entry.is_symlink() or not entry.is_dir():
            continue
        if not EXPORT_DIR_RE.match(entry.name):
            continue
        target = resolve_inside(entry, root)
        if target is None:
            continue
        key = _key(target)
        if key in state.active_export_dirs:
            continue
        linked = key in state.training_export_dirs
        if not linked and key in state.export_dirs:
            continue  # 数据集库实体：不是训练产物，绝不删
        if not _older_than(target, ttl):
            continue
        size = estimate_tree(target, ledger) if ledger is not None else 0
        item = PruneItem(path=target, size=size, note="训练已终态" if linked else "无数据集行")
        if summary.applied:
            files, freed = remove_tree(target)
            item.deleted = True
            item.size = freed
            item.note += f"，{files} 个文件"
            logger.info("清理导出目录 %s（%d 个文件，释放 %s）", target, files, _human(freed))
        summary.export_dirs.append(item)


def _sweep_run_dirs(
    state: _DbState, ttl: timedelta, summary: PruneSummary, ledger: ByteLedger | None
) -> None:
    """扫 runs_root：``run_<id>/`` 但 training_runs 里没有该 id 的才是孤儿。"""
    root = Path(settings.training_root)
    if not root.is_dir():
        return
    for entry in sorted(root.iterdir()):
        if entry.is_symlink() or not entry.is_dir():
            continue
        match = RUN_DIR_RE.match(entry.name)
        if match is None:
            continue
        target = resolve_inside(entry, root)
        if target is None:
            continue
        if int(match.group("id")) in state.run_ids:
            continue
        if not _older_than(target, ttl):
            continue
        size = estimate_tree(target, ledger) if ledger is not None else 0
        item = PruneItem(path=target, size=size, note="training_runs 无对应记录")
        if summary.applied:
            files, freed = remove_tree(target)
            item.deleted = True
            item.size = freed
            item.note += f"，{files} 个文件"
            logger.info("清理孤儿 run 目录 %s（%d 个文件，释放 %s）", target, files, _human(freed))
        summary.run_dirs.append(item)


def _tree_stats(path: Path) -> tuple[int, int]:
    """目录下普通文件的 (个数, 总字节)（不跟随符号链接，按目录项统计不去重硬链接）。"""
    files = 0
    total = 0
    for _file, st in _walk_files(path):
        if stat.S_ISLNK(st.st_mode):
            continue
        files += 1
        total += st.st_size
    return files, total


def _sweep_orphan_datasets(
    state: _DbState, summary: PruneSummary, ledger: ByteLedger | None
) -> list[int]:
    """扫孤儿 datasets 行：来源项目/任务已不存在、且不被任何训练引用。

    dry-run 只列出（不删目录、不改库）；apply 时先经 ``remove_dir`` 安全校验删导出
    目录，再返回待删的行 id（由调用方在同轮里删库）。越界 / 符号链接的目录直接拒绝
    并保留行（与 delete_project 联动清理同一口径），不进汇总避免污染「将删除」清单。
    """
    root = Path(settings.datasets_root)
    ids_to_delete: list[int] = []
    for ds_id, name, source_type, source_id, export_dir in state.dataset_rows:
        if source_type == "project":
            alive = source_id in state.project_ids
        elif source_type == "job":
            alive=source_id in state.job_ids
        elif source_type == "task":
            alive = source_id in state.task_ids
        else:
            alive = True
        if alive:
            continue
        if ds_id in state.referenced_dataset_ids:
            logger.warning(
                "数据集 %s 的来源 %s/%s 已不存在，但仍被训练记录引用，跳过清理",
                ds_id,
                source_type,
                source_id,
            )
            continue

        item = DatasetPruneItem(
            dataset_id=ds_id,
            name=name,
            source_type=source_type,
            source_id=source_id,
            path=Path(export_dir) if export_dir else None,
            note="来源项目已不存在" if source_type == "project" else "来源任务已不存在",
        )
        if export_dir:
            path = Path(export_dir)
            target = resolve_inside(path, root)
            if target is None:
                logger.warning(
                    "孤儿数据集 %s 的导出目录越界或为符号链接，跳过清理：%s",
                    ds_id,
                    export_dir,
                )
                continue
            if summary.applied:
                actual_files, actual_bytes = (
                    _tree_stats(target) if target.exists() else (0, 0)
                )
                removed = remove_dir(path, root)
                if removed is None:
                    logger.warning("孤儿数据集 %s 的导出目录拒绝删除：%s", ds_id, export_dir)
                    continue
                item.size = removed[1]
                item.actual_size = actual_bytes
                item.files = actual_files
                item.note += f"，{removed[0]} 个文件"
                item.deleted = True
                ids_to_delete.append(ds_id)
            else:
                if target.exists():
                    item.files, item.actual_size = _tree_stats(target)
                    item.size = estimate_tree(target, ledger) if ledger is not None else 0
                else:
                    item.note += "，导出目录不存在"
            summary.datasets.append(item)
        else:
            if summary.applied:
                item.deleted = True
                ids_to_delete.append(ds_id)
            else:
                item.note += "，无导出目录"
            summary.datasets.append(item)
    return ids_to_delete


async def _delete_dataset_rows(db: AsyncSession, ids: list[int]) -> int:
    if not ids:
        return 0
    result = await db.execute(delete(Dataset).where(Dataset.id.in_(ids)))
    await db.commit()
    return int(result.rowcount or 0)


# --------------------------------------------------------------------------- 图片 GC
async def _collect_referenced(db: AsyncSession, shas: list[str]) -> set[str]:
    """异步版：分块查询，返回仍被引用的 sha 集合。"""
    referenced: set[str] = set()
    for start in range(0, len(shas), _SHA_BATCH):
        batch = shas[start : start + _SHA_BATCH]
        rows = await db.execute(
            select(Asset.sha256).where(Asset.sha256.in_(batch)).distinct()
        )
        referenced.update(str(v) for v in rows.scalars().all())
    return referenced


def _image_candidates(grace: timedelta) -> list[tuple[Path, os.stat_result, str]]:
    """列出可回收候选：文件名合法、且 mtime 已过宽限期。"""
    images_root = Path(settings.data_root) / "images"
    found: list[tuple[Path, os.stat_result, str]] = []
    if not images_root.is_dir():
        return found
    now = datetime.now(UTC)
    for shard in sorted(images_root.iterdir()):
        if shard.is_symlink() or not shard.is_dir():
            continue
        for entry in sorted(shard.iterdir()):
            if entry.is_symlink() or not entry.is_file():
                continue
            match = IMAGE_NAME_RE.match(entry.name)
            if match is None:
                continue  # 非法命名一律不碰
            st = _lstat(entry)
            if st is None:
                continue
            if now - datetime.fromtimestamp(st.st_mtime, UTC) < grace:
                continue
            found.append((entry, st, match.group("sha")))
    return found


def _apply_image_gc(
    candidates: list[tuple[Path, os.stat_result, str]],
    referenced: set[str],
    summary: PruneSummary,
    ledger: ByteLedger | None,
) -> None:
    """删除无引用且非硬链接未清零的图片，并清空空分片目录。"""
    images_root = Path(settings.data_root) / "images"
    touched: set[Path] = set()
    for path, st, sha in candidates:
        if sha in referenced:
            continue
        current = _lstat(path)
        if not current or (current.st_ino,current.st_mtime_ns,current.st_dev)!=(st.st_ino,st.st_mtime_ns,st.st_dev):
            continue
        target = resolve_inside(path, images_root)
        if target is None:
            continue
        size = ledger.add(st) if ledger is not None else st.st_size
        item = PruneItem(path=target, size=size)
        if summary.applied:
            freed = remove_file(target, images_root)
            if freed is None:
                continue
            item.deleted = True
            item.size = freed
        touched.add(target.parent)
        summary.images.append(item)

    if not summary.applied:
        return
    for shard in sorted(touched):
        try:
            shard.rmdir()  # 只在空目录时成功；非空留给下一轮
        except OSError:
            pass


# --------------------------------------------------------------------------- 总入口
async def run_reclaim(
    *, apply: bool = False, session: AsyncSession | None = None
) -> PruneSummary:
    """执行一轮回收：导出目录 → run 孤儿 → 图片 GC。

    ``apply=False`` 是 dry-run：只统计、不删任何东西。DB 查询失败时直接抛出，
    调用方（CLI / 定时任务）自行决定如何报告——宁可不删，也不要半轮。

    ``session`` 只为测试注入：正式路径不传，内部自己开会话，避免把 API 请求的
    事务生命周期拖进长文件操作里。
    """
    summary = PruneSummary(applied=apply)
    ttl = timedelta(hours=max(0, int(settings.storage_orphan_ttl_hours)))
    grace = timedelta(seconds=max(0, int(settings.storage_gc_grace_seconds)))

    async def _collect(db: AsyncSession) -> tuple[_DbState, list[tuple[Path, os.stat_result, str]], set[str]]:
        state = await _load_db_state(db)
        candidates = await offload(maintenance,_image_candidates,grace)
        referenced: set[str] = set()
        if candidates:
            try:
                referenced = await _collect_referenced(db, [c[2] for c in candidates])
            except Exception as exc:  # noqa: BLE001 - DB 不可用就整轮不删图片
                logger.warning("查询 assets 引用失败，本轮不删任何图片：%s", exc)
                summary.error = f"assets 查询失败：{exc}"
                candidates = []
        return state, candidates, referenced

    if session is not None:
        state, candidates, referenced = await _collect(session)
    else:
        from app.db.base import async_session_factory

        async with async_session_factory() as db:
            state, candidates, referenced = await _collect(db)

    # 文件系统操作放线程里：目录可能是几万个文件的导出集。
    # dry-run 的字节账本跨四个阶段共享，才能反映「先删导出目录、图片的 nlink
    # 才会降下来」这件事；apply 模式按真实 unlink 时的 nlink 统计，不需要账本。
    ledger = None if apply else ByteLedger()
    orphan_ids = await asyncio.to_thread(_sweep_orphan_datasets, state, summary, ledger)
    if apply and orphan_ids:
        if session is not None:
            await _delete_dataset_rows(session, orphan_ids)
        else:
            from app.db.base import async_session_factory

            async with async_session_factory() as db:
                await _delete_dataset_rows(db, orphan_ids)
    await asyncio.to_thread(_sweep_export_dirs, state, ttl, summary, ledger)
    await asyncio.to_thread(_sweep_run_dirs, state, ttl, summary, ledger)
    if candidates:
        async def finish_images(db):
            if apply:
                if not await lock(db,"image-writers"):
                    summary.error="Image ingestion in progress"
                    return
                referenced.update(await _collect_referenced(db,[c[2] for c in candidates]))
            await offload(maintenance,_apply_image_gc,candidates,referenced,summary,ledger)

        if session is not None:
            await finish_images(session)
        else:
            async with async_session_factory() as db:
                await finish_images(db)
    return summary
