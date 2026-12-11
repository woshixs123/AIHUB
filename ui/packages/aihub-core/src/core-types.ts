// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import {
    LabelType, ModelKind, RQStatus, ShapeType,
} from './enums';

export interface ModelAttribute {
    name: string;
    values: string[];
    input_type: 'select' | 'number' | 'checkbox' | 'radio' | 'text';
}

export interface ModelParams {
    canvas: {
        minPosVertices?: number;
        minNegVertices?: number;
        startWithBox?: boolean;
        startWithBoxOptional?: boolean;
    };
}

export interface MLModelTip {
    message: string;
    gif: string;
}

export interface MLModelLabel {
    name: string;
    type: LabelType;
    attributes: ModelAttribute[];
    sublabels?: MLModelLabel[];
    svg?: string,
}

export interface SerializedModel {
    id?: string | number;
    name?: string;
    labels_v2?: MLModelLabel[];
    supported_shape_types?: ShapeType[];
    version?: number;
    description?: string;
    kind?: ModelKind;
    type?: string;
    owner?: any;
    provider?: string;
    url?: string;
    help_message?: string;
    animated_gif?: string;
    min_pos_points?: number;
    min_neg_points?: number;
    startswith_box?: boolean;
    startswith_box_optional?: boolean;
    // AIHUB 扩展：是否系统自带模型（后端 source='builtin'），模型页据此隐藏「删除」入口
    is_system?: boolean;
    // AIHUB 扩展：型号标签（yolo11n-seg / sam2.1_t），空则界面退回显示 provider
    family?: string;
    created_date?: string;
    updated_date?: string;
}

export interface UpdateStatusData {
    status: RQStatus;
    progress: number;
    message: string;
}

export type PaginatedResource<T> = T[] & {
    count: number;
    next?: string;
};
