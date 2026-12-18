"""多标签分层抽样（把「按类别分布」抽验证集这件事做对）。

移植自 https://github.com/trent-b/iterative-stratification
（`iterstrat/ml_stratifiers.py`，BSD 3-Clause，作者 Trent J. Bradberry），
它实现的是 Sechidis / Tsoumakas / Vlahavas 2011 的迭代分层算法
（On the Stratification of Multi-Label Data, ECML PKDD 2011）。

上游依赖 numpy / scikit-learn（`check_random_state`、`np.outer`、布尔掩码）。
这里改成纯 Python：输入是「每张图出现了哪些类别」的集合列表，输出是
「每张图进 train 还是 val」的布尔列表，算法步骤逐行对应上游的
`IterativeStratification` + `MultilabelStratifiedShuffleSplit._iter_indices`，
不引入新依赖（server 的基础镜像里没有 sklearn）。

为什么需要它：等距抽帧（每 5 帧取 1 帧）在两件事上是错的——
1. 视频相邻帧几乎一样，等距抽出来的验证集和训练集高度相关，mAP 虚高；
2. 类别不平衡时，稀有类可能一帧都没进验证集，指标全是 0，看不出模型好坏。
迭代分层按「每个类别在验证集里的占比」分配样本，稀有类也能分到。
"""

from __future__ import annotations

import math
import random

__all__ = ["iterative_stratification", "multilabel_split", "val_count_for"]


def iterative_stratification(
    label_sets: list[set[int]],
    ratios: list[float],
    rng: random.Random,
) -> list[int]:
    """把样本分配到 `len(ratios)` 个折，使每个类别的分布尽量贴近 ratios。

    返回每个样本的折号（0 起）。对应上游 `IterativeStratification(labels, r, rng)`：
    `labels` 是 n×L 的布尔矩阵，这里换成「每行是一个类别 id 集合」。

    主循环：每轮挑「剩余样本最少的类别」，把还带这个类别的样本依次塞进
    「这个类别缺口最大」的折里；一个样本分完就把它从所有类别的待分配池里去掉。
    """
    fold_count = len(ratios)
    if fold_count < 2:
        raise ValueError("iterative_stratification needs at least 2 folds")

    sample_count = len(label_sets)
    folds = [0] * sample_count
    if sample_count == 0:
        return folds

    label_count = 1 + max((max(s) for s in label_sets if s), default=-1)
    per_label_total = [0] * label_count
    for labels in label_sets:
        for label in labels:
            per_label_total[label] += 1

    # 每个折的样本目标数 / 每个折每个类别的目标数（上游 c_folds / c_folds_labels）
    fold_capacity = [ratio * sample_count for ratio in ratios]
    fold_label_capacity = [
        [ratio * per_label_total[label] for label in range(label_count)]
        for ratio in ratios
    ]

    unprocessed = set(range(sample_count))
    while unprocessed:
        remaining = [0] * label_count
        for index in unprocessed:
            for label in label_sets[index]:
                remaining[label] += 1

        # 只剩「没有任何类别」的样本时，上游按当前缺口均摊（原文也这么描述）
        if sum(remaining) == 0:
            for index in sorted(unprocessed):
                best = max(fold_capacity)
                candidates = [f for f, value in enumerate(fold_capacity) if value == best]
                chosen = rng.choice(candidates)
                folds[index] = chosen
                fold_capacity[chosen] -= 1
            break

        # 挑剩余样本最少的类别，平手随机（上游同样随机打破平手）
        fewest = min(value for value in remaining if value > 0)
        label = rng.choice([idx for idx, value in enumerate(remaining) if value == fewest])

        for index in sorted(idx for idx in unprocessed if label in label_sets[idx]):
            gaps = [fold_label_capacity[f][label] for f in range(fold_count)]
            best_gap = max(gaps)
            candidates = [f for f, gap in enumerate(gaps) if gap == best_gap]
            if len(candidates) == 1:
                chosen = candidates[0]
            else:
                # 缺口还一样大时看总体缺口，再一样大才随机
                best_total = max(fold_capacity[f] for f in candidates)
                narrowed = [f for f in candidates if fold_capacity[f] == best_total]
                chosen = rng.choice(narrowed) if len(narrowed) > 1 else narrowed[0]

            folds[index] = chosen
            unprocessed.discard(index)
            for own_label in label_sets[index]:
                fold_label_capacity[chosen][own_label] -= 1
            fold_capacity[chosen] -= 1

    return folds


def multilabel_split(
    label_sets: list[set[int]],
    test_count: int,
    seed: int = 0,
) -> list[bool]:
    """返回「每个样本是否进测试集」的布尔列表。

    对应上游 `MultilabelStratifiedShuffleSplit(n_splits=1, test_size=...)`：
    先打乱样本顺序再分层，最后把折号映射回原始顺序（只取第一折）。
    `seed` 固定 → 同样的数据每次导出的划分一致，重跑训练能对比指标。
    """
    sample_count = len(label_sets)
    if sample_count == 0:
        return []
    test_count = max(1, min(test_count, sample_count - 1))
    train_count = sample_count - test_count

    rng = random.Random(seed)
    order = list(range(sample_count))
    rng.shuffle(order)

    shuffled = [label_sets[index] for index in order]
    total = train_count + test_count
    folds = iterative_stratification(shuffled, [train_count / total, test_count / total], rng)

    is_test = [False] * sample_count
    for position, index in enumerate(order):
        is_test[index] = folds[position] == 1
    _cover_classes(label_sets, is_test, order, test_count)
    return is_test


def _cover_classes(
    labels: list[set[int]], flags: list[bool], order: list[int], target: int
) -> None:
    """训练覆盖优先，其次是稀有类验证覆盖，最后尽量贴近目标张数。"""
    members: dict[int, list[int]] = {}
    for i in order:
        for label in sorted(labels[i]):
            members.setdefault(label, []).append(i)
    counts = {k: sum(flags[i] for i in ids) for k, ids in members.items()}

    def move(i: int, to_val: bool) -> None:
        flags[i] = to_val
        for k in labels[i]:
            counts[k] += 1 if to_val else -1

    def can_validate(i: int) -> bool:
        return not flags[i] and all(counts[k] + 1 < len(members[k]) for k in labels[i])

    rare_first = sorted(members, key=lambda k: len(members[k]))
    for k in rare_first:
        if counts[k] == len(members[k]):
            move(members[k][0], False)

    for k in rare_first:
        if not counts[k] and len(members[k]) > 1:
            candidates = (i for i in members[k] if can_validate(i))
            chosen = max(candidates, key=lambda i: sum(counts[j] == 0 for j in labels[i]), default=None)
            if chosen is not None:
                move(chosen, True)

    delta = sum(flags) - target
    for i in order:
        if delta == 0:
            break
        if delta > 0 and flags[i] and all(counts[k] > 1 for k in labels[i]):
            move(i, False)
            delta -= 1
        elif delta < 0 and can_validate(i):
            move(i, True)
            delta += 1


def val_count_for(sample_count: int, ratio: float) -> int:
    """验证集张数：与 sklearn `_validate_shuffle_split` 一致用 ceil，
    且至少 1 张、至少给训练集留 1 张；样本太少（<2）时返回 0。"""
    if sample_count < 2 or ratio <= 0:
        return 0
    count = math.ceil(sample_count * ratio)
    return max(1, min(count, sample_count - 1))
