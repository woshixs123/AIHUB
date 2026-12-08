// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT
//
// Canvas3d stub —— AIHUB 仅 2D 图片标注，不做 3D。提供类型占位，让 cvat-ui 源码可编译。

export enum Mode {
    IDLE = 'idle',
    DRAW = 'draw',
    EDIT = 'edit',
    DRAG_CANVAS = 'drag_canvas',
    GROUP = 'group',
    MERGE = 'merge',
    SPLIT = 'split',
}

export enum ViewType {
    PERSPECTIVE = 'perspective',
    TOP = 'top',
    SIDE = 'side',
    FRONT = 'front',
}

export enum MouseInteraction {
    CLICK = 'click',
    DOUBLE_CLICK = 'dblclick',
    HOVER = 'hover',
}

export enum CameraAction {
    ZOOM_IN = 'KeyI',
    MOVE_UP = 'KeyU',
    MOVE_DOWN = 'KeyO',
    MOVE_LEFT = 'KeyJ',
    ZOOM_OUT = 'KeyK',
    MOVE_RIGHT = 'KeyL',
    TILT_UP = 'ArrowUp',
    TILT_DOWN = 'ArrowDown',
    ROTATE_RIGHT = 'ArrowRight',
    ROTATE_LEFT = 'ArrowLeft',
}

export interface OrientationVisibility {
    x: boolean;
    y: boolean;
    z: boolean;
}

export type ViewsDOM = Record<string, HTMLCanvasElement>;
export type DrawData = any;
export type Configuration = any;
export type GroupData = any;
export type SplitData = any;
export type MergeData = any;

export class Canvas3d {
    constructor() {
        // noop
    }

    html(): ViewsDOM {
        return {} as ViewsDOM;
    }

    setup(_frameData: any, _objectStates: any[]): void {
        // noop
    }

    isAbleToChangeFrame(): boolean {
        return true;
    }

    mode(): Mode {
        return Mode.IDLE;
    }

    render(): void {
        // noop
    }

    keyControls(_keys: KeyboardEvent): void {
        // noop
    }

    draw(_drawData: DrawData): void {
        // noop
    }

    cancel(): void {
        // noop
    }

    dragCanvas(_enable: boolean): void {
        // noop
    }

    activate(_clientID: number | null, _attributeID?: number): void {
        // noop
    }

    configure(_configuration: Configuration): void {
        // noop
    }

    fitCanvas(): void {
        // noop
    }

    fit(): void {
        // noop
    }

    focus(_clientID: number): void {
        // noop
    }

    group(_groupData: GroupData): void {
        // noop
    }

    merge(_mergeData: MergeData): void {
        // noop
    }

    split(_splitData: SplitData): void {
        // noop
    }

    destroy(): void {
        // noop
    }
}

export { Mode as CanvasMode };
