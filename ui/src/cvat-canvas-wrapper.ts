// Copyright (C) 2020-2022 Intel Corporation
//
// SPDX-License-Identifier: MIT

import {
    Canvas,
    CanvasMode,
    RectDrawingMethod,
    CuboidDrawingMethod,
    CanvasHint as _CanvasHint,
    InteractionData as _InteractionData,
    InteractionResult as _InteractionResult,
    HighlightSeverity as _HighlightSeverity,
} from 'aihub-canvas/src/typescript/canvas';
import { setTranslator } from 'aihub-canvas/src/typescript/i18n';
import i18n from 'i18n';

// canvas 包内部文案（提示、警告、绘制引导）走这里注入的翻译函数
setTranslator((key: string, options?: Record<string, unknown>) => i18n.t(key, options));

export function convertShapesForInteractor(
    shapes: InteractionResult[],
    shapeType: 'points' | 'rectangle',
    type: 'positive' | 'negative',
): number[][] {
    const reducer = (acc: number[][], _: number, index: number, array: number[]): number[][] => {
        if (!(index % 2)) {
            // 0, 2, 4
            acc.push([array[index], array[index + 1]]);
        }
        return acc;
    };

    return shapes
        .filter((shape: InteractionResult): boolean => shape.type === type && shape.shapeType === shapeType)
        .map((shape: InteractionResult): number[] => shape.points)
        .flat()
        .reduce(reducer, []);
}

export type InteractionData = _InteractionData;
export type InteractionResult = _InteractionResult;
export type HighlightSeverity = _HighlightSeverity;
export type CanvasHint = _CanvasHint;

export {
    Canvas, CanvasMode, RectDrawingMethod, CuboidDrawingMethod,
};
