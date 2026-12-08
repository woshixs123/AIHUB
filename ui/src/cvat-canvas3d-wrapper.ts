// Copyright (C) 2021-2022 Intel Corporation
// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT
//
// AIHUB 仅 2D 图片，3D 画布为 stub，本 wrapper 仅透出类型占位。

import {
    Canvas3d,
    MouseInteraction,
    ViewType,
    CameraAction,
    ViewsDOM,
    CanvasMode,
} from 'cvat-canvas3d/src/typescript/canvas3d';
import { OrientationVisibility } from 'cvat-canvas3d/src/typescript/canvas3dModel';

export {
    Canvas3d, MouseInteraction, ViewType, CameraAction, CanvasMode,
};

export type { ViewsDOM, OrientationVisibility };
