// Copyright (C) 2020-2022 Intel Corporation
// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import i18n from 'i18n';
import React from 'react';
import { Row, Col } from 'antd/lib/grid';
import Button from 'antd/lib/button';
import InputNumber from 'antd/lib/input-number';
import Radio, { RadioChangeEvent } from 'antd/lib/radio';
import Switch from 'antd/lib/switch';
import Text from 'antd/lib/typography/Text';
import { RectDrawingMethod, CuboidDrawingMethod } from 'cvat-canvas-wrapper';

import { ShapeType, Label, DimensionType } from 'cvat-core-wrapper';
import { clamp } from 'utils/math';
import LabelSelector from 'components/label-selector/label-selector';
import CVATTooltip from 'components/common/cvat-tooltip';
import { useTranslation } from 'react-i18next';

const shapeTypeLabels: Record<string, string> = {
    [ShapeType.RECTANGLE]: i18n.t('rectangle'),
    [ShapeType.POLYGON]: i18n.t('polygon'),
    [ShapeType.POLYLINE]: i18n.t('polyline'),
    [ShapeType.POINTS]: i18n.t('points'),
    [ShapeType.ELLIPSE]: i18n.t('ellipse'),
    [ShapeType.CUBOID]: i18n.t('cuboid'),
    [ShapeType.SKELETON]: i18n.t('skeleton'),
    [ShapeType.MASK]: i18n.t('mask'),
};

interface Props {
    shapeType: ShapeType;
    labels: any[];
    minimumPoints: number;
    rectDrawingMethod?: RectDrawingMethod;
    cuboidDrawingMethod?: CuboidDrawingMethod;
    numberOfPoints?: number;
    selectedLabelID: number | null;
    repeatShapeShortcut: string;
    simplifyPoly?: boolean;
    onChangeLabel(value: Label | null): void;
    onChangePoints(value: number | undefined): void;
    onChangeRectDrawingMethod(event: RadioChangeEvent): void;
    onChangeCuboidDrawingMethod(event: RadioChangeEvent): void;
    onChangeSimplifyPoly?(value: boolean): void;
    onDrawTrack(): void;
    onDrawShape(): void;
    jobInstance: any;
}

function DrawShapePopoverComponent(props: Props): JSX.Element {
    const { t } = useTranslation();
    const {
        labels,
        shapeType,
        minimumPoints,
        selectedLabelID,
        numberOfPoints,
        rectDrawingMethod,
        cuboidDrawingMethod,
        repeatShapeShortcut,
        simplifyPoly,
        onDrawTrack,
        onDrawShape,
        onChangeLabel,
        onChangePoints,
        onChangeRectDrawingMethod,
        onChangeCuboidDrawingMethod,
        onChangeSimplifyPoly,
        jobInstance,
    } = props;

    const is2D = jobInstance.dimension === DimensionType.DIMENSION_2D;
    const simplifyDisabled = typeof numberOfPoints !== 'undefined';
    const simplifyTooltip = simplifyDisabled ?
        t('Simplification is unavailable when a predefined number of points is set') :
        t('Automatically start polygon/polyline simplification after shape is drawn');

    return (
        <div className='cvat-draw-shape-popover-content'>
            <Row justify='start'>
                <Col>
                    <Text className='cvat-text-color' strong>{t('Draw new {{shapeType}}', { shapeType: shapeTypeLabels[shapeType] || shapeType })}</Text>
                </Col>
            </Row>
            <Row justify='start'>
                <Col>
                    <Text className='cvat-text-color'>{t('Label')}</Text>
                </Col>
            </Row>
            <Row justify='center'>
                <Col span={24}>
                    <LabelSelector
                        style={{ width: '100%' }}
                        labels={labels}
                        value={selectedLabelID}
                        onChange={onChangeLabel}
                    />
                </Col>
            </Row>
            {is2D && shapeType === ShapeType.RECTANGLE && (
                <>
                    <Row>
                        <Col>
                            <Text className='cvat-text-color'>{t(' Drawing method ')}</Text>
                        </Col>
                    </Row>
                    <Row justify='space-around'>
                        <Col>
                            <Radio.Group
                                style={{ display: 'flex' }}
                                value={rectDrawingMethod}
                                onChange={onChangeRectDrawingMethod}
                            >
                                <Radio value={RectDrawingMethod.CLASSIC} style={{ width: 'auto' }}>
                                    {t('2 Points')}
                                </Radio>
                                <Radio value={RectDrawingMethod.EXTREME_POINTS} style={{ width: 'auto' }}>
                                    {t('4 Points')}
                                </Radio>
                            </Radio.Group>
                        </Col>
                    </Row>
                </>
            )}
            {is2D && shapeType === ShapeType.CUBOID && (
                <>
                    <Row>
                        <Col>
                            <Text className='cvat-text-color'>{t(' Drawing method ')}</Text>
                        </Col>
                    </Row>
                    <Row justify='space-around'>
                        <Col>
                            <Radio.Group
                                style={{ display: 'flex' }}
                                value={cuboidDrawingMethod}
                                onChange={onChangeCuboidDrawingMethod}
                            >
                                <Radio value={CuboidDrawingMethod.CLASSIC} style={{ width: 'auto' }}>
                                    {t('From rectangle')}
                                </Radio>
                                <Radio value={CuboidDrawingMethod.CORNER_POINTS} style={{ width: 'auto' }}>
                                    {t('By 4 Points')}
                                </Radio>
                            </Radio.Group>
                        </Col>
                    </Row>
                </>
            )}
            {is2D && [ShapeType.POLYGON, ShapeType.POLYLINE, ShapeType.POINTS].includes(shapeType) ? (
                <>
                    <Row justify='space-around' align='middle'>
                        <Col span={14}>
                            <Text className='cvat-text-color'>{t(' Number of points: ')}</Text>
                        </Col>
                        <Col span={10}>
                            <InputNumber
                                onChange={(value: number | undefined | string | null) => {
                                    if (typeof value === 'undefined' || value === null) {
                                        onChangePoints(undefined);
                                    } else {
                                        const clampedValue = Math.floor(
                                            clamp(+value, minimumPoints, Number.MAX_SAFE_INTEGER),
                                        );
                                        onChangePoints(clampedValue);
                                    }
                                }}
                                className='cvat-draw-shape-popover-points-selector'
                                min={minimumPoints}
                                value={numberOfPoints}
                                step={1}
                            />
                        </Col>
                    </Row>
                    {[ShapeType.POLYGON, ShapeType.POLYLINE].includes(shapeType) && (
                        <CVATTooltip title={simplifyTooltip}>
                            <Row justify='space-around' align='middle'>
                                <Col span={14}>
                                    <Text className='cvat-text-color'>{t(' Simplify ')}</Text>
                                </Col>
                                <Col span={10}>
                                    <Switch
                                        checked={simplifyPoly}
                                        disabled={simplifyDisabled}
                                        onChange={onChangeSimplifyPoly}
                                        className='cvat-draw-shape-popover-simplify-checkbox'
                                    />
                                </Col>
                            </Row>
                        </CVATTooltip>
                    )}
                </>
            ) : null}
            <Row justify='space-around'>
                <Col span={24}>
                    <CVATTooltip title={t('Press {{repeatShapeShortcut}} to draw again', { repeatShapeShortcut })}>
                        <Button className={`cvat-draw-${shapeType}-shape-button`} onClick={onDrawShape}>{t('Shape')}</Button>
                    </CVATTooltip>
                    {shapeType !== ShapeType.MASK && (
                        <CVATTooltip title={t('Press {{repeatShapeShortcut}} to draw again', { repeatShapeShortcut })}>
                            <Button
                                className={`cvat-draw-${shapeType}-track-button`}
                                onClick={onDrawTrack}
                            >
                                {t('Track')}
                            </Button>
                        </CVATTooltip>
                    )}
                </Col>
            </Row>
        </div>
    );
}

export default React.memo(DrawShapePopoverComponent);
