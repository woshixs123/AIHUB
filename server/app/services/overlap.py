"""Merge overlapping job annotations for dataset export, leaving job data intact."""

from collections import defaultdict
from math import inf

from app.models import LabeledShape


def _assignment(costs: list[list[float]]):
    """Minimum cost one-to-one matching, rectangular Hungarian algorithm."""
    n, m = len(costs), len(costs[0])
    if n > m:
        for j, i in _assignment([list(column) for column in zip(*costs, strict=True)]):
            yield i, j
        return
    u, v = [0.0] * (n + 1), [0.0] * (m + 1)
    owner, previous = [0] * (m + 1), [0] * (m + 1)
    for row in range(1, n + 1):
        owner[0] = row
        j = 0
        slack, used = [inf] * (m + 1), [False] * (m + 1)
        while owner[j]:
            used[j] = True
            i = owner[j]
            delta, candidate = inf, 0
            for k in range(1, m + 1):
                if used[k]:
                    continue
                cost = costs[i - 1][k - 1] - u[i] - v[k]
                if cost < slack[k]:
                    slack[k], previous[k] = cost, j
                if slack[k] < delta:
                    delta, candidate = slack[k], k
            for k in range(m + 1):
                if used[k]:
                    u[owner[k]] += delta
                    v[k] -= delta
                else:
                    slack[k] -= delta
            j = candidate
        while j:
            owner[j] = owner[previous[j]]
            j = previous[j]
    for j in range(1, m + 1):
        if owner[j]:
            yield owner[j] - 1, j - 1


def _polygon_iou(a, b) -> float:
    """Integrate horizontal strips between vertex and intersection heights.

    Within each strip the ordering of edges is constant and widths are linear,
    so a single midpoint gives the exact area for simple polygons.
    """
    if min(len(a), len(b)) < 6 or len(a) % 2 or len(b) % 2:
        return 0.0
    heights = set()
    edges = []
    for side, points in enumerate((a, b)):
        vertices = list(zip(points[::2], points[1::2], strict=True))
        for (x, y), (xx, yy) in zip(vertices, vertices[1:] + vertices[:1], strict=True):
            heights.add(y)
            if y == yy:
                continue
            slope = (xx - x) / (yy - y)
            edges.append((min(y, yy), max(y, yy), slope, x - y * slope, side))
    # Boundary crossings of the same polygon indicate an invalid outline.
    for i, (lo, hi, slope, offset, side) in enumerate(edges):
        for low, high, other, base, which in edges[:i]:
            if slope != other:
                cross = (base - offset) / (slope - other)
                if max(lo, low) + 1e-9 < cross < min(hi, high) - 1e-9:
                    if side == which:
                        return 0.0
                    heights.add(cross)
    levels = sorted(heights)
    areas = [0.0] * 4
    for lower, upper in zip(levels[:-1], levels[1:], strict=True):
        y = (lower + upper) / 2
        hits = sorted((m * y + c, side) for lo, hi, m, c, side in edges if lo < y < hi)
        mask = last = 0
        for x, side in hits:
            areas[mask] += (x - last) * (upper - lower)
            mask ^= 1 << side
            last = x
    union = sum(areas[1:])
    return areas[3] / union if union else 0.0


def _similarity(old: LabeledShape, new: LabeledShape) -> float:
    a, b = old.points, new.points
    if old.type=="skeleton":
        def signature(shape):
            return sorted((pt.label_id,pt.points,pt.outside,pt.occluded) for pt in shape.keypoints)
        return float(signature(old)==signature(new))
    if a == b:
        return 1.0
    if old.type == "polygon":
        return _polygon_iou(a, b)
    if old.type != "rectangle" or len(a) != 4 or len(b) != 4:
        return 0.0
    w = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    h = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    union = sum((p[2] - p[0]) * (p[3] - p[1]) for p in (a, b)) - w * h
    return w * h / union if union > 0 else 0.0


def merge(previous: list[LabeledShape], incoming: list[LabeledShape]) -> list[LabeledShape]:
    """Apply the CVAT 2D shape cost threshold only across jobs on the same frame."""
    if not previous or not incoming:
        return previous + incoming
    groups = defaultdict(list)
    for shape in previous:
        groups[shape.label_id, shape.type, shape.rotation].append(shape)
    candidates = defaultdict(list)
    for i, shape in enumerate(incoming):
        candidates[shape.label_id, shape.type, shape.rotation].append(i)
    matched = set()
    for key, indices in candidates.items():
        if old := groups.get(key):
            costs = [[1 - _similarity(s, incoming[i]) for s in old] for i in indices]
            for row, column in _assignment(costs):
                if costs[row][column] <= 0.25:
                    matched.add(indices[row])
    return previous + [shape for i, shape in enumerate(incoming) if i not in matched]
