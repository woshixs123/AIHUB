"""YOLO task declarations, ONNX inspection and conversion into CPU-only annotations."""

from __future__ import annotations

import ast
import math

import numpy as np

from app.services import roi as regions
from app.services.yolo_runtime import InferenceError

OUTPUTS = {"detect": "rectangle", "segment": "mask", "obb": "polygon", "classify": "tag", "pose": "skeleton"}


def output_type(task):
    if task not in OUTPUTS:
        raise InferenceError("inference.unsupported")
    return OUTPUTS[task]


def pose_metadata(path,labels):
    from app.services.skeleton import COCO
    if str(path).lower().endswith(".onnx"):
        import onnx
        meta={p.key:p.value for p in onnx.load(path,load_external_data=False).metadata_props}
        n,d=ast.literal_eval(meta["kpt_shape"])
        names=ast.literal_eval(meta.get("kpt_names","{}"))
    else:
        from ultralytics import YOLO
        net=YOLO(str(path)).model
        n,d=net.model[-1].kpt_shape
        names=getattr(net,"kpt_names",{}) or {}
    if not (0<n<=512 and d in (2,3)):
        raise InferenceError("inference.unsupported")
    result={}
    for i,label in enumerate(labels):
        points=names.get(i,names.get(str(i))) if isinstance(names,dict) else None
        if not points:
            points=COCO if n==17 and label=="person" else [f"point_{j+1}" for j in range(n)]
        if len(points)!=n or len(set(points))!=n or not all(isinstance(k,str) and 0<len(k)<=64 for k in points):
            raise InferenceError("inference.unsupported")
        result[str(i)]=points
    return result


def onnx_metadata(path):
    # Read the protobuf without opening a runtime session or allocating a GPU.
    import onnx

    graph = onnx.load(path, load_external_data=False)
    props = {p.key: p.value for p in graph.metadata_props}
    task = props.get("task")
    output_type(task)
    try:
        names = ast.literal_eval(props["names"])
        labels = [str(names[i]) for i in range(len(names))]
        size = ast.literal_eval(props["imgsz"])
        if not labels or len(size) != 2 or not all(isinstance(n, int) and n > 0 for n in size):
            raise ValueError

        def dims(value):
            return [d.dim_value for d in value.type.tensor_type.shape.dim]

        (image,) = graph.graph.input
        batch, channels, h, w = dims(image)
        if batch not in (0, 1) or channels != 3 or h not in (0, size[0]) or w not in (0, size[1]):
            raise ValueError
        outputs = [dims(v) for v in graph.graph.output]
        if [len(s) for s in outputs] != ({"classify": [2], "segment": [3, 4]}.get(task, [3])):
            raise ValueError
        if any(o[0] not in (0, 1) for o in outputs):
            raise ValueError
        masks = outputs[1][1] if task == "segment" else 0
        if task == "classify":
            if outputs[0][1] != len(labels):
                raise ValueError
        else:
            extras = masks + int(task == "obb")
            if task=="pose":
                n,d=ast.literal_eval(props["kpt_shape"])
                if not (0<n<=512 and d in (2,3)):
                    raise ValueError
                extras=n*d
            end2end = ast.literal_eval(props.get("end2end", "False")) or ast.literal_eval(
                props.get("args", "{}")
            ).get("nms")
            if (
                end2end
                and outputs[0][2] != 6 + extras
                or not end2end
                and outputs[0][1] != 4 + len(labels) + extras
            ):
                raise ValueError
    except (KeyError, TypeError, ValueError, IndexError, SyntaxError, AttributeError) as exc:
        raise InferenceError("inference.unsupported") from exc
    return task, labels, size


def check_session(predictor):
    session = getattr(predictor.model, "session", None)
    if not session or session.get_providers()[:1] != ["CUDAExecutionProvider"]:
        raise InferenceError("inference.provider")
    session.disable_fallback()


def load_detector(key, device):
    from ultralytics import YOLO

    if key.path.lower().endswith(".onnx"):
        task, labels, size = onnx_metadata(key.path)
        try:
            import onnxruntime as ort

            if "CUDAExecutionProvider" not in ort.get_available_providers():
                raise InferenceError("inference.provider")
        except (ImportError, OSError) as exc:
            raise InferenceError("inference.provider") from exc
        model = YOLO(key.path, task=task)
        model.overrides["imgsz"] = size
        model.add_callback("on_predict_start", check_session)
    else:
        model = YOLO(key.path)
        task = model.task
        output_type(task)
        labels = [str(model.names[i]) for i in range(len(model.names))]
        model.to(device)
    if key.task and (key.task != task or key.labels != tuple(labels)):
        raise InferenceError("inference.conflict")
    return model


def original_mask(mask, shape):
    import cv2

    data = mask.cpu().numpy() if hasattr(mask, "cpu") else np.asarray(mask)
    if data.ndim != 2 or not np.isfinite(data).all():
        raise InferenceError("inference.unsupported")
    height, width = shape
    if data.shape != tuple(shape):
        h, w = data.shape
        gain = min(w / width, h / height)
        rh, rw = round(height * gain), round(width * gain)
        top, left = (h - rh) // 2, (w - rw) // 2
        data = cv2.resize(
            data[top : top + rh, left : left + rw].astype(np.uint8),
            (width, height),
            interpolation=cv2.INTER_NEAREST,
        )
    return data.astype(bool)


def coordinates(raw, shape, kind):
    points = np.array(raw, dtype=float).reshape(-1, 2)
    if not np.isfinite(points).all():
        raise InferenceError("inference.unsupported")
    points = np.clip(points, 0, shape[::-1])
    if kind == "detect":
        if len(points) != 2:
            raise InferenceError("inference.unsupported")
        if not np.all(points[1] > points[0]):
            return []
    else:
        if kind == "obb":
            if len(points) != 4:
                raise InferenceError("inference.unsupported")
            x, y = (points - points.mean(axis=0)).T
            points = points[np.argsort(np.arctan2(y, x))]
            if len(set(map(tuple, points))) != 4:
                return []
        x, y = points.T
        if len(points) < 3 or abs(x @ np.roll(y, 1) - y @ np.roll(x, 1)) < 1e-6:
            return []
    return points.ravel().tolist()


def predict_frame(model, device, image_path, conf, conv_mask_to_poly=False, roi=None):
    task = model.task
    kind = output_type(task)
    if roi is not None:
        from app.services.sam import _imread

        if task == "classify":
            raise InferenceError("inference.roi_conflict")
        image = _imread(image_path)
        if image is None:
            raise InferenceError("lambda.image_missing")
        image_path = regions.crop(image, roi)
    results = model.predict(
        image_path, conf=conf, device=device, verbose=False, retina_masks=task == "segment"
    )
    if len(results) != 1:
        raise InferenceError("inference.unsupported")
    result = results[0]
    out = []

    def emit(cls, score, shape, points=None):
        score = float(score)
        index = int(cls)
        if not math.isfinite(score) or not 0 <= score <= 1 or not 0 <= index < len(result.names):
            raise InferenceError("inference.unsupported")
        if score >= conf and (points or shape == "tag"):
            if roi is not None:
                points = regions.restore(points, roi, mask=shape == "mask")
            out.append(
                dict(
                    type=shape,
                    label_name=str(result.names[index]),
                    confidence=score,
                    points=points,
                    rotation=0,
                )
            )

    if task == "classify":
        if result.probs is None:
            raise InferenceError("inference.unsupported")
        emit(result.probs.top1, result.probs.top1conf, kind)
        return out
    boxes = result.obb if task == "obb" else result.boxes
    if boxes is None:
        raise InferenceError("inference.unsupported")
    if task=="pose":
        if not len(boxes):
            return []
        if result.keypoints is None or len(result.keypoints)!=len(boxes):
            raise InferenceError("inference.unsupported")
        for box,points in zip(boxes,result.keypoints.data.tolist(),strict=True):
            elements=[]
            for coords in points:
                if len(coords) not in (2,3) or not all(math.isfinite(v) for v in coords):
                    raise InferenceError("inference.unsupported")
                x,y=coords[:2]
                quality=coords[2] if len(coords)==3 else 1.0
                outside=quality<conf or not (0<=x<=result.orig_shape[1] and 0<=y<=result.orig_shape[0])
                elements.append(dict(points=[0,0] if outside else regions.restore([x,y],roi) if roi else [x,y],
                                     outside=outside,occluded=not outside and quality<0.5,score=quality))
            if not any(not pt["outside"] for pt in elements):
                continue
            score=float(box.conf.item())
            if conf<=score<=1:
                out.append(dict(type="skeleton",label_name=str(result.names[int(box.cls.item())]),
                    confidence=score,points=[],elements=elements,rotation=0))
        return out
    if task == "segment":
        from app.services.sam import mask_to_cvat_rle

        if not len(boxes) and result.masks is None:
            return []
        if result.masks is None or len(result.masks) != len(boxes):
            raise InferenceError("inference.unsupported")
        masks = result.masks.xy if conv_mask_to_poly else result.masks.data
        for box, mask in zip(boxes, masks, strict=True):
            if conv_mask_to_poly:
                emit(
                    box.cls.item(),
                    box.conf.item(),
                    "polygon",
                    coordinates(mask, result.orig_shape, task),
                )
            else:
                data = original_mask(mask, result.orig_shape)
                if data.any():
                    emit(box.cls.item(), box.conf.item(), kind, mask_to_cvat_rle(data))
    else:
        coords = boxes.xyxyxyxy if task == "obb" else boxes.xyxy
        for points, cls, score in zip(
            coords.tolist(), boxes.cls.tolist(), boxes.conf.tolist(), strict=True
        ):
            emit(cls, score, kind, coordinates(points, result.orig_shape, task))
    return out
