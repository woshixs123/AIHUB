// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React, { useState } from 'react';
import { useSelector } from 'react-redux';
import Button from 'antd/lib/button';
import Empty from 'antd/lib/empty';
import Select from 'antd/lib/select';
import Text from 'antd/lib/typography';
import { PlusCircleOutlined } from '@ant-design/icons';

import { CombinedState } from 'reducers';
import { LabelType, MLModel } from 'cvat-core-wrapper';
import { LabelOptColor } from './common';
import { useTranslation } from 'react-i18next';

interface Props {
    labelNames: string[];
    onCreate: (label: LabelOptColor) => void;
    onCancel: () => void;
}

function compareProps(prevProps: Props, nextProps: Props): boolean {
    return (
        prevProps.onCreate === nextProps.onCreate &&
        prevProps.onCancel === nextProps.onCancel &&
        prevProps.labelNames.length === nextProps.labelNames.length &&
        prevProps.labelNames.every((value: string, index: number) => nextProps.labelNames[index] === value)
    );
}

function PickFromModelComponent(props: Props): JSX.Element {
    const { t } = useTranslation();
    const { onCreate, onCancel, labelNames } = props;
    const [selectedModel, setSelectedModel] = useState<MLModel | null>(null);
    const models = useSelector((state: CombinedState) => state.models.detectors);
    const labels = selectedModel?.labels || [];

    const addLabel = (label: typeof labels[number]): void => {
        const name = label.name.trim();
        if (!name || name.length > 64 || labelNames.includes(name) || label.type === LabelType.CUBOID ||
            (label.type === LabelType.SKELETON && (!label.svg || !label.sublabels?.length))) {
            return;
        }

        onCreate({
            name,
            type: label.type || LabelType.ANY,
            ...(label.type === LabelType.SKELETON ? {
                svg: label.svg,
                sublabels: label.sublabels.map((point) => ({
                    name: point.name, type: LabelType.POINTS, attributes: [],
                })),
            } : {}),
            attributes: label.attributes.map((attr) => ({
                ...attr, id: undefined, mutable: false, default_value: attr.values[0] || '',
            })),
        });
    };

    return (
        <div className='cvat-label-constructor-pick-from-model'>
            { models.length ? (
                <>
                    <div>
                        <Text>{t('Select a model to pick labels:')}</Text>
                    </div>
                    <Select
                        onSelect={(id: string): void => {
                            setSelectedModel(models.find((_model) => _model.id === id) || null);
                        }}
                    >
                        {models.map((_model) => (
                            <Select.Option value={_model.id} key={_model.id}>{_model.name}</Select.Option>
                        ))}
                    </Select>
                    <Button
                        className='cvat-label-constructor-done-pick-labels-button'
                        type='primary'
                        style={{ width: '150px' }}
                        onClick={onCancel}
                    >
                        {t('Done')}
                    </Button>
                </>

            ) : (
                <Empty description={(
                    <>
                        <Text>{t('No deployed models found')}</Text>
                        <Button type='primary' onClick={onCancel}>{t('Cancel')}</Button>
                    </>
                )}
                />
            )}

            <div className='cvat-label-constructor-pick-from-model-list'>
                { !!selectedModel && !labels.length && (
                    <Empty description={t('Labels not found in the specified model')} />
                )}
                {labels.map((label) => (
                    <Button
                        key={label.name}
                        disabled={labelNames.includes(label.name.trim())}
                        onClick={() => addLabel(label)}
                    >
                        {label.name}
                        <PlusCircleOutlined />
                    </Button>
                ))}
            </div>
        </div>
    );
}

export default React.memo(PickFromModelComponent, compareProps);
