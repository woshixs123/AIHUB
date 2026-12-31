"""Ordered CVAT 2D label trees and Ultralytics keypoint coordinates."""

import math
import re
from xml.etree import ElementTree as ET

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.core.i18n import api_error
from app.models import AttributeSpec, Job, Label, LabeledShape, Task
from app.models.label import Skeleton

COCO = "nose left_eye right_eye left_ear right_ear left_shoulder right_shoulder left_elbow right_elbow left_wrist right_wrist left_hip right_hip left_knee right_knee left_ankle right_ankle".split()
FLIP = [0, 2, 1, 4, 3, 6, 5, 8, 7, 10, 9, 12, 11, 14, 13, 16, 15]
EDGES = [
    (1, 2),
    (1, 3),
    (2, 4),
    (3, 5),
    (4, 6),
    (5, 7),
    (6, 7),
    (6, 8),
    (8, 10),
    (7, 9),
    (9, 11),
    (6, 12),
    (7, 13),
    (12, 13),
    (12, 14),
    (14, 16),
    (13, 15),
    (15, 17),
]
XY = [
    (50, 10),
    (47, 8),
    (53, 8),
    (43, 11),
    (57, 11),
    (36, 22),
    (64, 22),
    (28, 36),
    (72, 36),
    (20, 48),
    (80, 48),
    (41, 50),
    (59, 50),
    (39, 70),
    (61, 70),
    (35, 92),
    (65, 92),
]


def require(valid):
    if not valid:
        raise api_error(400, "label.skeleton")


def template(names):
    coco = names == COCO
    coords = (
        XY
        if coco
        else [
            (10 + 80 * (i % 8) / 7, 10 + 80 * (i // 8) / max(1, (len(names) - 1) // 8))
            for i in range(len(names))
        ]
    )
    svg = ET.Element("svg")
    for i, (name, (x, y)) in enumerate(zip(names, coords, strict=True), 1):
        ET.SubElement(
            svg,
            "circle",
            {
                "data-type": "element node",
                "data-element-id": str(i),
                "data-node-id": str(i),
                "cx": str(x),
                "cy": str(y),
                "r": "1.5",
                "data-label-name": name,
            },
        )
    for a, b in EDGES if coco else []:
        ET.SubElement(
            svg,
            "line",
            {
                "data-type": "edge",
                "data-node-from": str(a),
                "data-node-to": str(b),
                "x1": str(XY[a - 1][0]),
                "y1": str(XY[a - 1][1]),
                "x2": str(XY[b - 1][0]),
                "y2": str(XY[b - 1][1]),
            },
        )
    return "".join(ET.tostring(el, encoding="unicode") for el in svg)


def safe_svg(raw, labels, by_name=False):
    require(isinstance(raw, str) and len(raw) <= 200000 and "<!" not in raw and "<?" not in raw)
    try:
        root = ET.fromstring(f"<svg>{raw}</svg>")
    except ET.ParseError as exc:
        raise api_error(400, "label.skeleton") from exc
    names = {x.name: x for x in labels}
    ids = {str(x.id): x for x in labels}
    seen, nodes, edges = set(), set(), []
    result = []
    for el in root:
        kind = el.tag.split("}")[-1]
        require(kind in ("circle", "line") and not len(el))
        clean = ET.Element(kind)
        for key in ("cx", "cy", "r") if kind == "circle" else ("x1", "x2", "y1", "y2"):
            val = el.get(key, "1.5" if key == "r" else "0")
            require(
                re.fullmatch(r"-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?", val) and abs(float(val)) <= 1e5
            )
            clean.set(key, val)
        if kind == "circle":
            node = el.get("data-node-id", el.get("data-element-id", ""))
            ref = names.get(el.get("data-label-name")) or ids.get(el.get("data-label-id"))
            require(node.isdecimal() and node not in nodes and ref and ref.id not in seen)
            seen.add(ref.id)
            nodes.add(node)
            clean.attrib.update(
                {"data-type": "element node", "data-node-id": node, "data-element-id": node}
            )
            clean.set(
                "data-label-name" if by_name else "data-label-id",
                ref.name if by_name else str(ref.id),
            )
        else:
            a, b = el.get("data-node-from", ""), el.get("data-node-to", "")
            edges.append((a, b))
            clean.attrib.update({"data-type": "edge", "data-node-from": a, "data-node-to": b})
        result.append(ET.tostring(clean, encoding="unicode", short_empty_elements=False))
    require(
        len(seen) == len(labels) > 0 and all(a in nodes and b in nodes and a != b for a, b in edges)
    )
    return "".join(result)


async def hydrate(db, labels):
    parents = {x.id: x for x in labels if x.type == "skeleton"}
    if not parents:
        return
    children = {
        x.id: x
        for x in await db.scalars(
            select(Label)
            .where(Label.parent_id.in_(parents))
            .options(selectinload(Label.attributes))
        )
    }
    for spec in await db.scalars(select(Skeleton).where(Skeleton.label_id.in_(parents))):
        root = parents[spec.label_id]
        require(all(i in children and children[i].parent_id == root.id for i in spec.point_ids))
        root.sublabels = [children[i] for i in spec.point_ids]
        root.svg = spec.svg
        root.flip_idx = spec.flip_idx
    require(all(getattr(root, "sublabels", None) for root in parents.values()))


async def define(db, root, payload):
    from app.services.labels import _validate_color, normalize_attribute_values

    points = payload.get("sublabels") or []
    require(0 < len(points) <= 512 and all(isinstance(x, dict) for x in points))
    names = [str(x.get("name") or "").strip() for x in points]
    require(len(set(names)) == len(names) and all(0 < len(n) <= 64 for n in names))
    flip = payload.get("flip_idx", FLIP if names == COCO else None)
    if flip is not None:
        require(
            isinstance(flip, list)
            and all(type(i) is int for i in flip)
            and sorted(flip) == list(range(len(names)))
            and all(flip[j] == i for i, j in enumerate(flip))
        )
    old = await db.get(Skeleton, root.id)
    existing = {}
    if old:
        await hydrate(db, [root])
        existing = {x.name: x for x in root.sublabels}
        if list(existing) != names or old.flip_idx != flip:
            require(
                not await db.scalar(
                    select(LabeledShape.id).where(LabeledShape.label_id == root.id).limit(1)
                )
            )
        for name, child in existing.items():
            if name not in names:
                await db.delete(child)
    children = []
    for item, name in zip(points, names, strict=True):
        require(item.get("type", "points") == "points" and not item.get("sublabels"))
        child = existing.get(name)
        if not child:
            child = Label(
                project_id=root.project_id,
                task_id=root.task_id,
                type="points",
                parent_id=root.id,
                name=name,
                attributes=[],
            )
            for attr in item.get("attributes") or []:
                require(
                    attr.get("name")
                    and attr.get("input_type") in ("text", "select", "number", "radio", "checkbox")
                )
                child.attributes.append(
                    AttributeSpec(
                        name=attr["name"],
                        input_type=attr["input_type"],
                        mutable=attr.get("mutable", True),
                        default_value=attr.get("default_value") or "",
                        values=normalize_attribute_values(attr.get("values")),
                    )
                )
            db.add(child)
        child.color = _validate_color(item.get("color")) or root.color
        children.append(child)
    await db.flush()
    spec = old or Skeleton(label_id=root.id)
    spec.point_ids = [x.id for x in children]
    spec.svg = safe_svg(payload.get("svg") or template(names), children)
    spec.flip_idx = flip
    db.add(spec)
    await db.flush()
    root.svg, root.sublabels, root.flip_idx = spec.svg, children, flip


def grouped(shapes):
    children = {}
    for s in shapes:
        if s.parent_id is not None:
            children.setdefault(s.parent_id, []).append(s)
    for s in shapes:
        if s.parent_id is None:
            s.keypoints = sorted(children.get(s.id, []), key=lambda x: x.id)
            yield s


async def set_elements(db, row, items):
    from app.api.v1.annotations import _apply_shape_update, _new_shape

    if row.type != "skeleton":
        require(not items)
        return
    spec = await db.get(Skeleton, row.label_id)
    job = await db.get(Job, row.job_id)
    task = await db.get(Task, job.task_id)
    label = await db.get(Label, row.label_id)
    require(
        spec
        and label
        and (label.task_id == task.id or (task.project_id and label.project_id == task.project_id))
        and job.start_frame <= row.frame <= job.stop_frame
    )
    old = {
        x.label_id: x
        for x in await db.scalars(select(LabeledShape).where(LabeledShape.parent_id == row.id))
    }
    if items is None and old:
        items = [{"label_id": x.label_id, "points": x.points} for x in old.values()]
    require(isinstance(items, list) and all(isinstance(x, dict) for x in items))
    lookup = {x.get("label_id"): x for x in items}
    require(len(lookup) == len(items) == len(spec.point_ids) and set(lookup) == set(spec.point_ids))
    row.keypoints = []
    for lid in spec.point_ids:
        item = lookup[lid]
        pts = item.get("points")
        require(
            item.get("type", "points") == "points"
            and item.get("frame", row.frame) == row.frame
            and not item.get("elements")
            and isinstance(pts, list)
            and len(pts) == 2
            and all(type(v) in (float, int) and math.isfinite(v) for v in pts)
        )
        data = {
            **item,
            "frame": row.frame,
            "type": "points",
            "source": item.get("source", row.source),
        }
        child = old.get(lid)
        if child:
            require(item.get("id") in (None, child.id))
            await _apply_shape_update(child, data)
        else:
            child = _new_shape(row.job_id, data)
            child.parent_id = row.id
            db.add(child)
        row.keypoints.append(child)
    await db.flush()


async def pose_schema(db, labels):
    from app.services.yolo import DatasetError

    if not labels:
        raise DatasetError("dataset.pose", name="Skeleton")
    await hydrate(db, labels)
    names = [x.name for x in labels[0].sublabels]
    flip = labels[0].flip_idx
    meta = {"kpt_shape": [len(names), 3], "kpt_names": {}, "aihub_skeletons": {}}
    for i, label in enumerate(labels):
        if names != [x.name for x in label.sublabels] or label.flip_idx != flip:
            raise DatasetError("dataset.pose", name=label.name)
        meta["kpt_names"][i] = names
        meta["aihub_skeletons"][i] = {
            "svg": safe_svg(label.svg, label.sublabels, True),
            "sublabels": [dict(name=x.name, type="points", color=x.color) for x in label.sublabels],
        }
    if flip:
        meta["flip_idx"] = flip
    return {"yaml": meta, "ids": {label.id: [x.id for x in label.sublabels] for label in labels}}


def pose_line(shape, cls, w, h, pose, row):
    from app.services.yolo import DatasetError

    error = DatasetError("dataset.pose", name=f"{row['task_id']}/{row['frame']}/{shape.id}")
    points = {x.label_id: x for x in shape.keypoints}
    values = []
    visible = []
    if set(points) - set(pose["ids"][shape.label_id]):
        raise error
    for lid in pose["ids"][shape.label_id]:
        point = points.get(lid)
        if point is None or point.outside:
            values.extend([0, 0, 0])
            continue
        if len(point.points) != 2:
            raise error
        x, y = point.points
        if not (0 <= x <= w and 0 <= y <= h):
            raise error
        visible.append((x / w, y / h))
        values.extend([x / w, y / h, 1 if point.occluded else 2])
    if not visible:
        raise error
    xs, ys = zip(*visible, strict=True)
    left, r, t, b = min(xs), max(xs), min(ys), max(ys)
    if r <= left or b <= t:
        raise error
    return " ".join(
        f"{v:.9g}" for v in [cls, (left + r) / 2, (t + b) / 2, r - left, b - t, *values]
    )
