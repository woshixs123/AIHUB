// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React, {
    useEffect, useState, useCallback, useRef,
} from 'react';
import i18n from 'i18n';
import { Row, Col } from 'antd/lib/grid';
import InputNumber from 'antd/lib/input-number';
import Button from 'antd/lib/button';
import Text from 'antd/lib/typography/Text';
import Icon, { QuestionCircleOutlined } from '@ant-design/icons';
import notification from 'antd/lib/notification';

import { type Canvas, convertShapesForInteractor, InteractionResult } from 'cvat-canvas-wrapper';
import CVATTooltip from 'components/common/cvat-tooltip';
import { RectangleIcon } from 'icons';
import { clamp } from 'utils/math';

export type RegionOfInterest = [number, number, number, number];

interface RegionOfInterestInput {
    xtl: number;
    ytl: number;
    width: number;
    height: number;
}

interface Props {
    canvasInstance?: Canvas;
    onDrawingChange?(drawing: boolean): void;
    frameWidth?: number;
    frameHeight?: number;
    onSubmit: (result: RegionOfInterest | null, invalid: boolean) => void;
}

function isValidRegionOfInterestInput(input: Partial<RegionOfInterestInput>): boolean {
    return Number.isInteger(input.xtl) && Number.isInteger(input.ytl) &&
        Number.isInteger(input.width) && Number.isInteger(input.height) &&
        input.width! > 0 && input.height! > 0;
}

function getRegionOfInterest(input: Partial<RegionOfInterestInput>): RegionOfInterest | null {
    return isValidRegionOfInterestInput(input) ? [
        input.xtl!,
        input.ytl!,
        input.xtl! + input.width!,
        input.ytl! + input.height!,
    ] : null;
}

function getInputFromRegionOfInterest(regionOfInterest: Readonly<RegionOfInterest>): RegionOfInterestInput {
    return {
        xtl: regionOfInterest[0],
        ytl: regionOfInterest[1],
        width: regionOfInterest[2] - regionOfInterest[0],
        height: regionOfInterest[3] - regionOfInterest[1],
    };
}

function RegionOfInterestInputComponent(props: Props): JSX.Element {
    const {
        frameWidth, frameHeight, canvasInstance, onSubmit,
    } = props;

    const frameSizeRef = useRef<{ width: number; height: number }>({
        width: frameWidth ?? Infinity,
        height: frameHeight ?? Infinity,
    });

    const [drawing, setDrawing] = useState(false);
    const [input, setInput] = useState<Partial<RegionOfInterestInput>>({});

    const updateInputComponent = useCallback((updated: Partial<RegionOfInterestInput>): void => {
        const { width: frameWidthValue, height: frameHeightValue } = frameSizeRef.current!;
        const region = getRegionOfInterest(updated);
        const valid = region && region[0] >= 0 && region[1] >= 0 &&
            region[2] <= frameWidthValue && region[3] <= frameHeightValue;
        const empty = Object.values(updated).every((value) => value === undefined);
        setInput(empty ? {} : updated);
        onSubmit(valid ? region : null, !valid && !empty);
    }, [onSubmit]);

    const updateInput = useCallback((updated: Readonly<RegionOfInterest> | null): void => {
        // accepts ready-to-use and valid RegionOfInterest
        if (updated) {
            setInput(getInputFromRegionOfInterest(updated));
            onSubmit([...updated], false);
        } else {
            setInput({});
            onSubmit(null, false);
        }
    }, [onSubmit]);

    const startDrawing = useCallback((): void => {
        if (!canvasInstance) {
            return;
        }

        canvasInstance.cancel();
        props.onDrawingChange?.(true);
        setDrawing(true);
        notification.info({
            message: i18n.t('Region of interest'),
            description: i18n.t('Click opposite corners to draw a box.'),
            duration: 3,
        });
        canvasInstance.interact({
            enabled: true,
            command: 'draw_box',
            settings: {
                crosshair: true,
            },
        });
    }, [canvasInstance]);

    useEffect(() => {
        if ((frameWidth ?? Infinity) !== frameSizeRef.current.width || (frameHeight ?? Infinity) !== frameSizeRef.current.height) {
            frameSizeRef.current = { width: frameWidth ?? Infinity, height: frameHeight ?? Infinity };
            if (drawing) canvasInstance?.cancel();
            updateInput(null);
        }
    }, [frameWidth, frameHeight]);

    useEffect(() => {
        if (!canvasInstance || !drawing) {
            return undefined;
        }

        const listener = (event: Event): void => {
            event.stopImmediatePropagation();
            const { shapes } = (event as CustomEvent<{ shapes: InteractionResult[] }>).detail;
            const box = convertShapesForInteractor(shapes || [], 'rectangle', 'positive');
            if (box.length >= 2) {
                const { width, height } = frameSizeRef.current!;
                const [[drawnXtl, drawnYtl], [drawnXbr, drawnYbr]] = box;
                const clamped = [
                    clamp(Math.floor(Math.min(drawnXtl, drawnXbr)), 0, width),
                    clamp(Math.floor(Math.min(drawnYtl, drawnYbr)), 0, height),
                    clamp(Math.ceil(Math.max(drawnXtl, drawnXbr)), 0, width),
                    clamp(Math.ceil(Math.max(drawnYtl, drawnYbr)), 0, height),
                ] as const;

                const drawnInput = getInputFromRegionOfInterest(clamped);
                if (!isValidRegionOfInterestInput(drawnInput)) {
                    notification.error({
                        message: i18n.t('Region of interest must have positive width and height'),
                    });
                } else {
                    updateInput(clamped);
                }
            }

            canvasInstance.cancel();
        };

        const cancelListener = (): void => {
            setDrawing(false);
            props.onDrawingChange?.(false);
        };

        canvasInstance.html().addEventListener('canvas.interacted', listener, true);
        canvasInstance.html().addEventListener('canvas.canceled', cancelListener);

        return () => {
            canvasInstance.html().removeEventListener('canvas.interacted', listener, true);
            canvasInstance.html().removeEventListener('canvas.canceled', cancelListener);
            if (canvasInstance.mode() === 'interact') canvasInstance.cancel();
        };
    }, [canvasInstance, drawing]);

    const { width, height } = frameSizeRef.current!;
    const isXtlInvalid = Object.keys(input).length > 0 && (
        !Number.isInteger(input.xtl) || input.xtl! < 0 || input.xtl! >= width
    );

    const isYtlInvalid = Object.keys(input).length > 0 && (
        !Number.isInteger(input.ytl) || input.ytl! < 0 || input.ytl! >= height
    );

    const isWidthInvalid = Object.keys(input).length > 0 && (
        !Number.isInteger(input.width) || input.width! <= 0 ||
        (Number.isInteger(input.xtl) && input.xtl! + input.width! > width)
    );

    const isHeightInvalid = Object.keys(input).length > 0 && (
        !Number.isInteger(input.height) || input.height! <= 0 ||
        (Number.isInteger(input.ytl) && input.ytl! + input.height! > height)
    );

    const allIsValid = Object.keys(input).length > 0 &&
        !isXtlInvalid && !isYtlInvalid && !isWidthInvalid && !isHeightInvalid;
    const defaultClassList = allIsValid ? 'cvat-correct-region-of-interest-value' : '';

    return (
        <div className='cvat-automatic-annotation-region-of-interest-container'>
            <div>
                <Text>{i18n.t('Region of interest')}</Text>
                <CVATTooltip title={i18n.t('Defines area of the image where the model will be applied')}>
                    <QuestionCircleOutlined className='cvat-info-circle-icon' />
                </CVATTooltip>
            </div>
            <Row align='middle' gutter={[8, 8]}>
                <Col>
                    <InputNumber
                        name='xtl'
                        placeholder='x'
                        precision={0}
                        value={input.xtl ?? null}
                        className={isXtlInvalid ? 'cvat-errored-region-of-interest-value' : defaultClassList}
                        onChange={(value: number | null) => updateInputComponent({
                            ...input, xtl: value ?? undefined,
                        })}
                    />
                </Col>
                <Col>
                    <InputNumber
                        name='ytl'
                        placeholder='y'
                        precision={0}
                        value={input.ytl ?? null}
                        className={isYtlInvalid ? 'cvat-errored-region-of-interest-value' : defaultClassList}
                        onChange={(value: number | null) => updateInputComponent({
                            ...input, ytl: value ?? undefined,
                        })}
                    />
                </Col>
                <Col>
                    <InputNumber
                        name='width'
                        placeholder={i18n.t('Width')}
                        precision={0}
                        value={input.width ?? null}
                        className={isWidthInvalid ? 'cvat-errored-region-of-interest-value' : defaultClassList}
                        onChange={(value: number | null) => updateInputComponent({
                            ...input, width: value ?? undefined,
                        })}
                    />
                </Col>
                <Col>
                    <InputNumber
                        name='height'
                        placeholder={i18n.t('Height')}
                        precision={0}
                        value={input.height ?? null}
                        className={isHeightInvalid ? 'cvat-errored-region-of-interest-value' : defaultClassList}
                        onChange={(value: number | null) => updateInputComponent({
                            ...input, height: value ?? undefined,
                        })}
                    />
                </Col>
                {canvasInstance && (
                    <Col>
                        <CVATTooltip title={i18n.t('Draw a region of interest')}>
                            <Button icon={<Icon component={RectangleIcon} />} onClick={startDrawing} />
                        </CVATTooltip>
                    </Col>
                )}
                <Col>
                    <Button type='link' onClick={() => updateInput(null)}>{i18n.t('Clear')}</Button>
                </Col>
            </Row>
        </div>
    );
}

export default React.memo(RegionOfInterestInputComponent);
