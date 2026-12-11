"""验证集划分：多标签迭代分层（services/stratify.py）。

对齐上游 https://github.com/trent-b/iterative-stratification
（`IterativeStratification` + `MultilabelStratifiedShuffleSplit._iter_indices`）。
这里只锁行为，不锁具体下标（平手是随机打破的，换实现顺序不该失败）：

- 张数精确：ceil(n × ratio)，至少 1 张、给训练集留 1 张
- 每个类别都按占比进验证集：稀有类不能一帧都分不到
- 每张图只出现一次，不会既在 train 又在 val
- 固定 seed → 结果可重复
"""

from __future__ import annotations

import math

from app.services import stratify


def _per_class_counts(label_sets: list[set[int]], flags: list[bool], is_test: bool) -> dict[int, int]:
    counts: dict[int, int] = {}
    for labels, flag in zip(label_sets, flags, strict=True):
        if flag != is_test:
            continue
        for label in labels:
            counts[label] = counts.get(label, 0) + 1
    return counts


def test_val_count_rules():
    # 与 sklearn 的 _validate_shuffle_split 一致：ceil，且两边都至少 1 张
    assert stratify.val_count_for(100, 0.2) == 20
    assert stratify.val_count_for(101, 0.2) == 21  # ceil(20.2)
    assert stratify.val_count_for(3, 0.2) == 1
    assert stratify.val_count_for(2, 0.9) == 1  # 留一张给训练集
    assert stratify.val_count_for(1, 0.2) == 0
    assert stratify.val_count_for(100, 0) == 0
    assert stratify.val_count_for(0, 0.2) == 0


def test_split_size_is_exact_and_disjoint():
    label_sets = [{0}, {0, 1}, {1}] * 20
    flags = stratify.multilabel_split(label_sets, test_count=12)
    assert len(flags) == len(label_sets)
    assert sum(flags) == 12  # 不多不少


def test_each_class_keeps_its_share():
    # 三类各占 1/3，50 张图 → 验证集 10 张，每类应在 3~4 张上下
    label_sets = [{0}] * 17 + [{1}] * 17 + [{2}] * 16
    flags = stratify.multilabel_split(label_sets, test_count=10)
    counts = _per_class_counts(label_sets, flags, is_test=True)
    for label in (0, 1, 2):
        assert counts[label] == 3 or counts[label] == 4


def test_rare_class_is_never_dropped():
    # 稀有类只出现在 6 张图里，验证集 10/60 也必须分到它
    label_sets = [{0, 9} for _ in range(6)] + [{0} for _ in range(54)]
    flags = stratify.multilabel_split(label_sets, test_count=10)
    counts = _per_class_counts(label_sets, flags, is_test=True)
    assert counts.get(9, 0) >= 1
    assert counts[0] == 10


def test_samples_without_labels_are_distributed_too():
    # 全空样本走「只剩空标签」分支，仍然要被分配，不能留在折外
    label_sets = [set() for _ in range(5)] + [{0} for _ in range(15)]
    flags = stratify.multilabel_split(label_sets, test_count=4)
    assert sum(flags) == 4
    assert _per_class_counts(label_sets, flags, is_test=True)[0] >= 1


def test_seed_is_reproducible():
    label_sets = [{index % 3} for index in range(40)]
    first = stratify.multilabel_split(label_sets, test_count=8, seed=0)
    second = stratify.multilabel_split(label_sets, test_count=8, seed=0)
    other = stratify.multilabel_split(label_sets, test_count=8, seed=1)
    assert first == second
    assert first != other


def test_single_fold_rejected():
    try:
        stratify.iterative_stratification([{0}], [1.0], __import__("random").Random(0))
    except ValueError as exc:
        assert "2 folds" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("should have raised")


def test_empty_input():
    assert stratify.multilabel_split([], test_count=0) == []


def test_ratio_never_exceeds_sample_count():
    label_sets = [{0} for _ in range(3)]
    flags = stratify.multilabel_split(label_sets, test_count=99)
    assert len(flags) == 3
    assert math.ceil(len(label_sets) * 0.9) >= sum(flags)
    assert sum(flags) == 2
