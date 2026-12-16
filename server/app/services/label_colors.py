"""标签默认颜色生成（纯 Python 移植 CVAT ``cvat/apps/engine/label_colors.py``）。

上游位置：``cvat/apps/engine/label_colors.py:1-120``。必须与 CVAT 一致地按
标签名（规范化后）查预定义色表 / blake2s 哈希取色，并在与同作用域已有颜色
冲突时做 tint/shade 或取色阶中点。色表 ``predefined_label_colors.txt``
原样拷自上游同目录。
"""

from __future__ import annotations

import itertools
import operator
import re
from hashlib import blake2s
from pathlib import Path

DEFAULT_COLORMAP_PATH = Path(__file__).with_name("predefined_label_colors.txt")
_predefined_cache: dict[str, tuple[int, int, int]] | None = None


def _parse_default_colors() -> dict[str, tuple[int, int, int]]:
    global _predefined_cache
    if _predefined_cache is not None:
        return _predefined_cache
    colors: dict[str, tuple[int, int, int]] = {}
    with DEFAULT_COLORMAP_PATH.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line[0] == "#":
                continue
            label, color = line.split(":", 1)
            colors[label] = tuple(map(int, color.split(",")))  # type: ignore[assignment]
    _predefined_cache = colors
    return colors


def _normalize_label(label: str) -> str:
    """近似 ``datumaro.util.os_util.make_file_name``：转小写、非法字符压成下划线。"""
    normalized = re.sub(r"[^a-z0-9_]+", "_", label.lower()).strip("_")
    return normalized or "label"


def _get_color_from_index(index: int) -> tuple[int, int, int]:
    def get_bit(number: int, bit_index: int) -> int:
        return (number >> bit_index) & 1

    color = [0, 0, 0]
    for j in range(7, -1, -1):
        for c in range(3):
            color[c] |= get_bit(index, c) << j
        index >>= 3
    return (color[0], color[1], color[2])


def _generate_color(
    color: tuple[int, int, int], used_colors: set[tuple[int, int, int]]
) -> tuple[int, int, int]:
    def tint_shade_color():
        for added_color in (255, 0):
            for factor in range(1, 10):
                yield tuple(
                    int(c + (added_color - c) * factor / 10) for c in color
                )

    def get_unused_color() -> tuple[int, int, int]:
        def get_avg_color(index: int) -> int:
            sorted_colors = sorted(used_colors, key=operator.itemgetter(index))
            max_dist_pair = max(
                zip(sorted_colors, sorted_colors[1:], strict=False),
                key=lambda c_pair: c_pair[1][index] - c_pair[0][index],
            )
            return (max_dist_pair[0][index] + max_dist_pair[1][index]) // 2

        return (
            get_avg_color(0),
            get_avg_color(1),
            get_avg_color(2),
        )

    for new_color in tint_shade_color():
        if new_color not in used_colors:
            return new_color  # type: ignore[return-value]

    return get_unused_color()


def rgb2hex(color: tuple[int, int, int]) -> str:
    return "#{:02x}{:02x}{:02x}".format(*color)


def hex2rgb(color: str) -> tuple[int, int, int]:
    stripped = color.lstrip("#")
    return tuple(int(stripped[i : i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


def get_label_color(label_name: str, label_colors: list[str]) -> str:
    """对齐上游 ``get_label_color(label_name, label_colors)``。"""
    predefined = _parse_default_colors()
    used_label_colors = tuple(hex2rgb(c) for c in label_colors if c)
    used_colors = set(itertools.chain(predefined.values(), used_label_colors))
    normalized_name = _normalize_label(label_name)

    color = predefined.get(normalized_name, None)
    if color is None:
        name_hash = int.from_bytes(
            blake2s(normalized_name.encode(), digest_size=3).digest(), byteorder="big"
        )
        color = _get_color_from_index(name_hash)

    if color in used_label_colors:
        color = _generate_color(color, used_colors)

    return rgb2hex(color)
