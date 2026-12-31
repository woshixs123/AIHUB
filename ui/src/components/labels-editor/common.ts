// Copyright (C) 2021-2022 Intel Corporation
// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import {
    SerializedLabel, SerializedAttribute, getCore, LabelType,
} from 'cvat-core-wrapper';
import i18n from 'i18n';

export interface SkeletonConfiguration {
    type: 'skeleton';
    svg: string;
    sublabels: SerializedLabel[];
    flip_idx?: number[];
}

export type LabelOptColor = SerializedLabel;

const core = getCore();
let id = 0;

function validateParsedAttribute(attr: SerializedAttribute): void {
    if (typeof attr !== 'object' || attr === null) {
        throw new Error(i18n.t('Attribute must be a JSON object'));
    }

    if (typeof attr.name !== 'string') {
        throw new Error(i18n.t('Attribute name must be a string'));
    }

    if (attr.name.trim().length === 0) {
        throw new Error(i18n.t('Attribute name must not be empty'));
    }

    if (typeof attr.id !== 'undefined' && !Number.isInteger(attr.id)) {
        throw new Error(i18n.t('Attribute: "{{attr_name}}": id must be an integer or undefined', { attr_name: attr.name }));
    }

    if (!['checkbox', 'number', 'text', 'radio', 'select'].includes((attr.input_type ?? '').toLowerCase())) {
        throw new Error(i18n.t('Attribute: "{{attr_name}}": unknown input type: {{attr_input_type}}', { attr_name: attr.name, attr_input_type: attr.input_type }));
    }

    if (typeof attr.mutable !== 'boolean') {
        throw new Error(i18n.t('Attribute: "{{attr_name}}": mutable property must be a boolean', { attr_name: attr.name }));
    }

    if (!Array.isArray(attr.values) || !attr.values.length) {
        throw new Error(i18n.t('Attribute: "{{attr_name}}": attribute values must be a non-empty array', { attr_name: attr.name }));
    }

    for (const value of attr.values) {
        if (typeof value !== 'string') {
            throw new Error(i18n.t('Attribute: "{{attr_name}}": each attribute value must be a string', { attr_name: attr.name }));
        }
    }

    const attrValues = attr.values.map((value: string) => value.trim());
    if (attr.name.trim().length > 64) throw new Error(i18n.t('Enter a name of 1 to 64 characters'));
    if (attr.input_type.toLowerCase() === 'number') {
        const [min, max, step] = attrValues.map(Number);
        if (attrValues.length !== 3 || !attrValues.every((v) => v && Number.isFinite(Number(v))) ||
            min >= max || step <= 0 || step > max - min) {
            throw new Error(i18n.t('Invalid numeric range for {{name}}', { name: attr.name }));
        }
    } else if (new Set(attrValues).size !== attrValues.length) {
        throw new Error(i18n.t('Attribute: "{{attr_name}}": attribute values must be unique', { attr_name: attr.name }));
    }

    if (attr.default_value) {
        if (!core.utils.validateAttributeValue(attr.default_value, new core.classes.Attribute(attr))) {
            throw new Error(
                i18n.t('Attribute: "{{attr_name}}": invalid default value "{{attr_default_value}}"', { attr_name: attr.name, attr_default_value: attr.default_value }),
            );
        }
    }
}

export function validateParsedLabel(label: SerializedLabel): void {
    if (typeof label !== 'object' || label === null) {
        throw new Error(i18n.t('Label must be a JSON object'));
    }

    if (typeof label.name !== 'string') {
        throw new Error(i18n.t('Label name must be a string'));
    }

    if (label.type === LabelType.SKELETON) {
        if (!label.sublabels?.length || !label.svg) throw new Error(i18n.t('Invalid skeleton'));
        label.sublabels.forEach((pt) => {
            if (pt.type !== LabelType.POINTS) throw new Error(i18n.t('Invalid skeleton'));
            validateParsedLabel(pt);
        });
        if (label.flip_idx && (label.flip_idx.length !== label.sublabels.length ||
            label.flip_idx.some((j, i) => !Number.isInteger(j) || label.flip_idx[j] !== i))) {
            throw new Error(i18n.t('Invalid skeleton'));
        }
    }
    if (label.name.trim().length > 64) throw new Error(i18n.t('Enter a name of 1 to 64 characters'));
    if (label.name.trim().length === 0) {
        throw new Error(i18n.t('Label name must not be empty'));
    }

    if (typeof label.id !== 'undefined' && !Number.isInteger(label.id)) {
        throw new Error(i18n.t('Label "{{label_name}}": id must be an integer or undefined', { label_name: label.name }));
    }

    if (label.color && typeof label.color !== 'string') {
        throw new Error(i18n.t('Label "{{label_name}}": color must be a string', { label_name: label.name }));
    }

    if (label.color && !label.color.match(/^#[0-9a-fA-F]{6}$|^$/)) {
        throw new Error(i18n.t('Label "{{label_name}}": color value is invalid', { label_name: label.name }));
    }

    if (!Array.isArray(label.attributes)) {
        throw new Error(i18n.t('Label "{{label_name}}": attributes must be an array', { label_name: label.name }));
    }

    for (const attr of label.attributes) {
        validateParsedAttribute(attr);
    }

    const attrNames = label.attributes.map((attr: SerializedAttribute) => attr.name.trim());
    if (new Set(attrNames).size !== attrNames.length) {
        throw new Error(i18n.t('Label "{{label_name}}": attributes names must be unique', { label_name: label.name }));
    }

    if (label.type === LabelType.CUBOID || !Object.values(LabelType).includes(label.type)) {
        throw new Error(i18n.t('Label "{{label_name}}": unknown label type "{{label_type}}"', { label_name: label.name, label_type: label.type }));
    }
}

export function idGenerator(): number {
    return --id;
}

export function equalArrayHead(arr1: string[], arr2: string[]): boolean {
    for (let i = 0; i < arr1.length; i++) {
        if (arr1[i] !== arr2[i]) {
            return false;
        }
    }

    return true;
}

export function toSVGCoord(svg: SVGSVGElement, coord: number[], raiseError = false): number[] {
    const result = [];
    const ctm = svg.getScreenCTM();

    if (!ctm) {
        if (raiseError) throw new Error(i18n.t('Screen CTM is null'));
        return coord;
    }

    const inversed = ctm.inverse();
    if (!inversed) {
        if (raiseError) throw new Error(i18n.t('Inversed screen CTM is null'));
        return coord;
    }

    for (let i = 0; i < coord.length; i += 2) {
        let point = svg.createSVGPoint();
        point.x = coord[i];
        point.y = coord[i + 1];
        point = point.matrixTransform(inversed);
        result.push(point.x, point.y);
    }

    return result;
}

export function fromSVGCoord(svg: SVGSVGElement, coord: number[], raiseError = false): number[] {
    const result = [];
    const ctm = svg.getScreenCTM();
    if (!ctm) {
        if (raiseError) throw new Error(i18n.t('Inversed screen CTM is null'));
        return coord;
    }

    for (let i = 0; i < coord.length; i += 2) {
        let point = svg.createSVGPoint();
        point.x = coord[i];
        point.y = coord[i + 1];
        point = point.matrixTransform(ctm);
        result.push(point.x, point.y);
    }

    return result;
}
