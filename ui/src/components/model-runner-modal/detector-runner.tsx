// Copyright (C) 2020-2022 Intel Corporation
// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import './styles.scss';
import React, { useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Row, Col } from 'antd/lib/grid';
import Select from 'antd/lib/select';
import Text from 'antd/lib/typography/Text';
import InputNumber from 'antd/lib/input-number';
import Button from 'antd/lib/button';
import Switch from 'antd/lib/switch';
import Tag from 'antd/lib/tag';
import notification from 'antd/lib/notification';
import { ArrowRightOutlined, QuestionCircleOutlined } from '@ant-design/icons';

import useYoloAvailability from 'use-yolo-availability';
import CVATTooltip from 'components/common/cvat-tooltip';
import { clamp } from 'utils/math';
import {
    MLModel, ModelKind, DimensionType, Label, LabelType,
} from 'cvat-core-wrapper';

import { type Canvas } from 'cvat-canvas-wrapper';
import RegionInput, { type RegionOfInterest } from './region-of-interest-input';
import ModelSelectorDropdownContent from './model-selector-dropdown-content';
import LabelsMapperComponent, { LabelInterface, FullMapping } from './labels-mapper';

interface Props {
    busy?: boolean;
    canvasInstance?: Canvas;
    onDrawingChange?(drawing: boolean): void;
    regionRevision?: number;
    frameWidth?: number;
    frameHeight?: number;
    onRegionChange?(value: RegionOfInterest | null): void;
    onModelChange?: () => void;
    withCleanup: boolean;
    models: MLModel[];
    labels: Label[];
    dimension: DimensionType;
    runInference(model: MLModel, body: object): void;
}

type ServerMapping = Record<string, {
    name: string;
    attributes: Record<string, string>;
    sublabels?: ServerMapping;
}>;

export interface AnnotateTaskRequestBody {
    type: 'annotate_task';
    mapping: ServerMapping;
    cleanup: boolean;
    conv_mask_to_poly: boolean;
    roi?: RegionOfInterest;
    threshold?: number;
}

function convertMappingToServer(mapping: FullMapping): ServerMapping {
    return mapping.reduce<ServerMapping>((acc, [modelLabel, taskLabel, attributesMapping, subMapping]) => (
        {
            ...acc,
            [modelLabel.name]: {
                name: taskLabel.name,
                attributes: attributesMapping.reduce<Record<string, string>>((attrAcc, val) => {
                    if (val[0]?.name && val[1]?.name) {
                        attrAcc[val[0].name] = val[1].name;
                    }
                    return attrAcc;
                }, {}),
                ...(subMapping.length ? { sublabels: convertMappingToServer(subMapping) } : {}),
            },
        }
    ), {});
}

function DetectorRunner(props: Props): JSX.Element {
    const {
        models, withCleanup, labels, dimension, runInference,
    } = props;
    const { t } = useTranslation();
    const available = useYoloAvailability();

    const [modelID, setModelID] = useState<string | null>(null);
    const [threshold, setThreshold] = useState<number>(0.5);
    const [distance, setDistance] = useState<number>(50);
    const [cleanup, setCleanup] = useState<boolean>(false);
    const [mapping, setMapping] = useState<FullMapping>([]);
    const [convertMasksToPolygons, setConvertMasksToPolygons] = useState<boolean>(false);
    const [detectorThreshold, setDetectorThreshold] = useState<number | null>(null);

    const model = models.find((_model): boolean => _model.id === modelID);
    const isDetector = model?.kind === ModelKind.DETECTOR;
    const isReId = model?.kind === ModelKind.REID;
    const convertMasks2PolygonVisible = isDetector &&
        [LabelType.ANY, LabelType.MASK].includes(model.returnType);

    const [roi, setROI] = useState<RegionOfInterest | null>(null);
    const [invalidROI, setInvalidROI] = useState(false);
    const updateROI = (value: RegionOfInterest | null, invalid: boolean): void => {
        setROI(value);
        setInvalidROI(invalid);
        if (value || invalid) setCleanup(false);
        props.onRegionChange?.(value);
    };
    useEffect(() => {
        if (props.regionRevision !== undefined) updateROI(null, false);
    }, [props.regionRevision]);
    // A compatible candidate can remain visible when the global output mode changes.
    const output = convertMasksToPolygons ? LabelType.POLYGON : LabelType.MASK;
    const effective = mapping.filter(([source, target]) => {
        if (target.type === LabelType.ANY || source.type === LabelType.ANY) return true;
        return (source.type === LabelType.MASK ? output : source.type) === target.type;
    });
    const skipped = mapping.filter((pair) => !effective.includes(pair)).map(([source]) => source.name);
    const buttonEnabled = model && !invalidROI && (isReId || (isDetector && effective.length));

    const taskLabels = useMemo<LabelInterface[]>(() => labels.map((label) => ({
        name: label.name,
        type: label.type,
        color: label.color,
        attributes: label.attributes.map((attr) => ({
            name: attr.name,
            input_type: attr.inputType,
            values: [...attr.values],
        })),
        sublabels: (label.structure?.sublabels || []).map((sublabel) => ({
            name: sublabel.name,
            type: sublabel.type,
            color: sublabel.color,
            attributes: sublabel.attributes.map((attr) => ({
                name: attr.name,
                input_type: attr.inputType,
                values: [...attr.values],
            })),
        })),
    })), [labels]);
    const modelLabels = useMemo<LabelInterface[]>(() => model?.labels || [], [model]);

    useEffect(() => {
        if (model && !model.labels.length && model.kind !== ModelKind.REID) {
            notification.warning({ message: t('This model does not have specified labels') });
        }
    }, [model, t]);

    return (
        <div className='cvat-run-model-content'>
            {available === false && <Text type='warning'>{t('Automatic annotation is unavailable during training')}</Text>}
            {available === 'error' && <Text type='warning'>{t('Could not check automatic annotation availability. Retrying…')}</Text>}
            {available === 'loading' && <Text>{t('Checking automatic annotation availability…')}</Text>}
            {cleanup && <Text type='warning'>{t('If the model finds nothing, existing annotations on all processed frames will still be cleared.')}</Text>}
            <Row align='middle'>
                <Col span={4}>{t('Model')}</Col>
                <Col span={20}>
                    <Select
                        dropdownRender={(menu) => <ModelSelectorDropdownContent>{menu}</ModelSelectorDropdownContent>}
                        value={model?.id}
                        placeholder={
                            dimension === DimensionType.DIMENSION_2D ? t('Select a model') : t('No models available')
                        }
                        disabled={dimension !== DimensionType.DIMENSION_2D}
                        style={{ width: '100%' }}
                        onChange={(_modelID: string): void => {
                            props.onModelChange?.();
                            setMapping([]);
                            setConvertMasksToPolygons(false);
                            setCleanup(false);
                            updateROI(null, false);
                            setModelID(_modelID);
                        }}
                    >
                        {models.map(
                            (_model: MLModel): JSX.Element => (
                                <Select.Option value={_model.id} key={_model.id}>
                                    {_model.name}
                                </Select.Option>
                            ),
                        )}
                    </Select>
                </Col>
            </Row>
            {isDetector && (
                <div>
                    <div className='cvat-detector-runner-mapping-header'>
                        <div>
                            <Text strong>{t('Setup mapping between labels and attributes')}</Text>
                        </div>
                        <div>
                            <Tag>{t('Model spec')}</Tag>
                            <ArrowRightOutlined />
                            <Tag>{t('Platform annotation spec')}</Tag>
                        </div>
                    </div>
                    <LabelsMapperComponent
                        key={modelID} // rerender when model switched
                        onUpdateMapping={(_mapping: FullMapping) => setMapping(_mapping)}
                        modelLabels={modelLabels}
                        taskLabels={taskLabels}
                    />
                </div>
            )}
            {isDetector && (
                <div className='cvat-detector-runner-threshold-wrapper'>
                    <Row align='middle' justify='start'>
                        <Col>
                            <InputNumber
                                min={0}
                                step={0.01}
                                max={1}
                                value={detectorThreshold}
                                onChange={(value: number | null) => {
                                    setDetectorThreshold(value);
                                }}
                            />
                        </Col>
                        <Col>
                            <Text>{t('Threshold')}</Text>
                            <CVATTooltip
                                title={t('Minimum confidence threshold for detections. '
                                    + 'Leave empty to use the default value specified in the model settings')}
                            >
                                <QuestionCircleOutlined className='cvat-info-circle-icon' />
                            </CVATTooltip>
                        </Col>
                    </Row>
                </div>
            )}
            {isDetector && model.returnType !== LabelType.TAG && (
                <RegionInput
                    key={String(modelID) + '-' + props.regionRevision}
                    onDrawingChange={props.onDrawingChange}
                    canvasInstance={props.canvasInstance}
                    frameWidth={props.frameWidth}
                    frameHeight={props.frameHeight}
                    onSubmit={updateROI}
                />
            )}
            {!!skipped.length && (
                <Text type='warning'>
                    {convertMasksToPolygons ? t('Disable conversion for Mask targets.') :
                        t('Enable conversion for Polygon targets.')}
                    {' '}{t('Skipped mappings: {{names}}', { names: skipped.join(', ') })}
                </Text>
            )}
            {isDetector && modelLabels.length > mapping.length && (
                <Text type='secondary'>{t('Unmapped labels: {{count}}', { count: modelLabels.length - mapping.length })}</Text>
            )}
            {convertMasks2PolygonVisible && (
                <div className='cvat-detector-runner-convert-masks-to-polygons-wrapper'>
                    <Switch
                        checked={convertMasksToPolygons}
                        onChange={setConvertMasksToPolygons}
                    />
                    <Text>{t('Convert masks to polygons')}</Text>
                </div>
            )}
            {isDetector && withCleanup && (
                <div className='cvat-detector-runner-clean-previous-annotations-wrapper'>
                    <Switch
                        disabled={!!roi || invalidROI}
                        checked={cleanup}
                        onChange={(checked: boolean): void => setCleanup(checked)}
                    />
                    <Text>{t('Clean previous annotations')}</Text>
                </div>
            )}
            {isReId ? (
                <div>
                    <Row align='middle' justify='start'>
                        <Col>
                            <Text>{t('Threshold')}</Text>
                        </Col>
                        <Col offset={1}>
                            <CVATTooltip title={t('Minimum similarity value for shapes that can be merged')}>
                                <InputNumber
                                    min={0.01}
                                    step={0.01}
                                    max={1}
                                    value={threshold}
                                    onChange={(value: number | undefined | string | null) => {
                                        if (typeof value !== 'undefined' && value !== null) {
                                            setThreshold(clamp(+value, 0.01, 1));
                                        }
                                    }}
                                />
                            </CVATTooltip>
                        </Col>
                    </Row>
                    <Row align='middle' justify='start'>
                        <Col>
                            <Text>{t('Maximum distance')}</Text>
                        </Col>
                        <Col offset={1}>
                            <CVATTooltip title={t('Maximum distance between shapes that can be merged')}>
                                <InputNumber
                                    placeholder={t('Threshold')}
                                    min={1}
                                    value={distance}
                                    onChange={(value: number | undefined | string | null) => {
                                        if (typeof value !== 'undefined' && value !== null) {
                                            setDistance(+value);
                                        }
                                    }}
                                />
                            </CVATTooltip>
                        </Col>
                    </Row>
                </div>
            ) : null}
            <Row align='middle' justify='end'>
                <Col>
                    <Button
                        className='cvat-inference-run-button'
                        disabled={!buttonEnabled || props.busy || available !== true}
                        type='primary'
                        onClick={() => {
                            if (!model) return;
                            const serverMapping = convertMappingToServer(effective);
                            if (model.kind === ModelKind.DETECTOR) {
                                const body: AnnotateTaskRequestBody = {
                                    type: 'annotate_task',
                                    mapping: serverMapping,
                                    cleanup: !roi && cleanup,
                                    ...(roi ? { roi } : {}),
                                    conv_mask_to_poly: convertMasksToPolygons,
                                    ...(detectorThreshold !== null ? { threshold: detectorThreshold } : {}),
                                };

                                runInference(model, body);
                            } else if (model.kind === ModelKind.REID) {
                                runInference(model, { threshold, max_distance: distance });
                            }
                        }}
                    >
                        {t('Annotate')}
                    </Button>
                </Col>
            </Row>
        </div>
    );
}

export default React.memo(DetectorRunner);
