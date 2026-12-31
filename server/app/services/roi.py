"""Half-open pixel regions for detector and interactor calls."""


def validate(roi, width, height):
    if (
        not isinstance(roi, (tuple, list))
        or len(roi) != 4
        or any(type(n) is not int for n in roi)
        or not width
        or not height
        or not (0 <= roi[0] < roi[2] <= width and 0 <= roi[1] < roi[3] <= height)
    ):
        raise ValueError("Invalid ROI")
    return tuple(roi)


def crop(image, roi):
    x, y, right, bottom = validate(roi, image.shape[1], image.shape[0])
    return image[y:bottom, x:right].copy()


def restore(points, roi, *, mask=False):
    start = len(points) - 4 if mask else 0
    return points[:start] + [v + roi[i % 2] for i, v in enumerate(points[start:])]
