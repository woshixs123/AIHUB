"""One metric priority for live worker, completed runs and historical CSVs."""

COLUMNS = {
    key: tuple(f"metrics/{key}({head})" for head in ("P", "M", "B"))
    for key in ("mAP50", "mAP50-95", "precision", "recall")
}
COLUMNS.update(
    {
        "box_mAP50": ("metrics/mAP50(B)",),
        "box_mAP50-95": ("metrics/mAP50-95(B)",),
        "top1": ("metrics/accuracy_top1",),
        "top5": ("metrics/accuracy_top5",),
        "cls_loss": ("train/cls_loss", "train/loss"),
        **{f"{key}_loss": (f"train/{key}_loss",) for key in ("box", "dfl", "seg", "pose", "kobj")},
    }
)
